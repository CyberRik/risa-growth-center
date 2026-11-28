"""Analytics for the Growth Center. Every number the dashboard, copilot and slides quote comes from here.

Time semantics (CONTRACT §2): ``as_of`` = 'YYYY-MM-DD' = end of that day in Asia/Kolkata, i.e. every
record with timestamp <= 'YYYY-MM-DDT23:59:59+05:30' (or date <= as_of) is visible, nothing later is.
Default as_of = event.history_end. Versioned tables use the latest version with effective_at <= as_of.

People metrics count DISTINCT person_id (not events, not registrations):
  identified_external_people  external people with first_seen_at <= as_of
  registered_external         external people with >=1 registration registered_at <= as_of
  unique_external_visitors    external people with a check-in result='admitted' AND
                              verification='verified' AND occurred_at <= as_of (walk-ins included)
Registration status: latest registration_history version per registration_id (effective_at <= as_of),
counted over registrations of external people (in the source data 1 registration = 1 person).
active_registrations = confirmed + interested + waitlisted.
Spend = SUM(marketing_spend_inr), activity_date <= as_of (negative rows are vendor credits, netted).
Anonymous daily counts (impressions, clicks, reported_reach, landing_page_sessions,
registration_starts) are EVENTS, never people.

Attribution: 'registration' (default) = the campaign_id of the person's earliest registration as of;
'first_touch' = people.first_campaign_id. Visitors without either -> 'unattributed' (walk-in/event
access). identified per campaign always uses first_touch (the only person-level acquisition source).
Ratios return None when the denominator is 0 (never 0, never inf).

All functions are pure (read-only) and take a sqlite3 connection from app.db.get_conn().
"""
from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import pandas as pd

# ---------------------------------------------------------------------------------------------
# Constants (all assumptions are named here and echoed in payloads)
# ---------------------------------------------------------------------------------------------
ASSUMED_SHOW_UP = 0.70          # used before any verified visitor exists as of the date
PACE_WINDOW_DAYS = 14           # base projection / marginal-cost window
PACE_LOW_HIGH_WINDOWS = (7, 28)
TREND_WINDOW_DAYS = 7
RESPONSE_ALPHA = 0.7            # diminishing returns: regs ~ spend^alpha (doubling spend -> 1.62x regs)
MAX_SCALE_VS_BASELINE = 2.5     # a campaign cannot absorb more than 2.5x its run-rate budget
UNATTRIBUTED = "unattributed"
UNATTRIBUTED_LABEL = "unattributed (walk-in/event access)"

# Verdict thresholds (ratios are campaign / portfolio). Returned in every recommendation.
THRESHOLDS = {
    "window_days": PACE_WINDOW_DAYS,
    "scale_max_cost_ratio": 0.80,       # marginal cost per expected visitor <= 0.8x portfolio ...
    "scale_min_quality_ratio": 0.95,    # ... and quality (show-up / active rate) >= 0.95x portfolio
    "stop_min_cost_ratio": 2.00,        # marginal cost >= 2x portfolio and quality < 1.0x -> stop
    "stop_max_quality_ratio": 1.00,
    "stop_min_spend_no_regs_inr": 5000, # or >= INR 5,000 spent in the window with 0 new registrations
    "fix_min_cost_ratio": 1.25,         # cost 1.25-2x portfolio -> fix
    "fix_max_quality_ratio": 0.85,      # quality < 0.85x portfolio -> fix
    "fix_max_stage_ratio": 0.75,        # any funnel stage < 0.75x portfolio rate -> fix
    "min_registrations_for_verdict": 10,
}

TIMESERIES_METRICS = ("impressions", "clicks", "reported_reach", "landing_page_sessions",
                      "registration_starts", "spend", "identified", "registrations", "visitors", "confirmed")
DAILY_COLS = ("impressions", "clicks", "reported_reach", "landing_page_sessions", "registration_starts")
STATUSES = ("interested", "confirmed", "cancelled", "waitlisted")
ACTIVE_STATUSES = ("interested", "confirmed", "waitlisted")


# ---------------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------------
def _py(v: Any) -> Any:
    """numpy/pandas scalars -> plain Python (JSON-safe); NaN/inf -> None."""
    if v is None:
        return None
    if hasattr(v, "item") and not isinstance(v, (list, dict, str)):
        try:
            v = v.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v


def _clean(o: Any) -> Any:
    """Recursively make a payload JSON-safe (numpy -> python, NaN/inf -> None)."""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if o is pd.NaT:
        return None
    return _py(o)


def ratio(num: Any, den: Any, ndigits: int = 4) -> float | None:
    """num/den rounded, or None when den is 0/None."""
    num, den = _py(num), _py(den)
    if num is None or den is None or den == 0:
        return None
    return round(num / den, ndigits)


def _inr(num: Any, den: Any) -> float | None:
    return ratio(num, den, 2)


def _pct(num: Any, den: Any) -> float | None:
    r = ratio(num, den, 6)
    return None if r is None else round(r * 100, 1)


def _event(conn) -> dict:
    r = conn.execute("SELECT * FROM event LIMIT 1").fetchone()
    if r is None:
        raise LookupError("no event row loaded; run the ETL")
    e = dict(r)
    e["fictional"] = bool(e.get("fictional"))
    return e


def resolve_as_of(conn, as_of: str | None) -> str:
    """Validate/normalise as_of ('YYYY-MM-DD'; longer ISO strings are cut to the date)."""
    if as_of is None or str(as_of).strip() == "":
        return _event(conn)["history_end"]
    s = str(as_of).strip()[:10]
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError as e:
        raise ValueError(f"as_of must be YYYY-MM-DD, got {as_of!r}") from e


def bound(as_of: str) -> str:
    """Inclusive upper bound for ISO '+05:30' timestamps."""
    return f"{as_of}T23:59:59+05:30"


def _d(s: str) -> date:
    return date.fromisoformat(s[:10])


def _df(conn, sql: str, params: tuple = ()) -> pd.DataFrame:
    cur = conn.execute(sql, params)
    cols = [c[0] for c in cur.description]
    return pd.DataFrame([tuple(r) for r in cur.fetchall()], columns=cols)


# ---------------------------------------------------------------------------------------------
# Snapshot: every as-of-filtered frame, loaded once per call
# ---------------------------------------------------------------------------------------------
@dataclass
class Snapshot:
    as_of: str
    event: dict
    campaigns: pd.DataFrame
    daily: pd.DataFrame          # campaign_daily rows with activity_date <= as_of
    people: pd.DataFrame         # ALL people (type lookup); filter with first_seen_at for identified
    identified: pd.DataFrame     # external people first_seen_at <= as_of
    regs: pd.DataFrame           # registrations of external people registered_at <= as_of (+status)
    person_reg: pd.DataFrame     # one row per registered external person: earliest registration
    visits: pd.DataFrame         # verified admitted external check-in events <= as_of
    visitors: pd.DataFrame       # one row per visitor person (first verified admission) + attribution
    extra: dict = field(default_factory=dict)

    @property
    def as_of_date(self) -> date:
        return _d(self.as_of)

    @property
    def event_start(self) -> date:
        return _d(self.event["event_starts_at"])

    @property
    def event_end(self) -> date:
        return _d(self.event["event_ends_at"])

    @property
    def phase(self) -> str:
        a = self.as_of_date
        if a < self.event_start:
            return "pre_event"
        if a <= self.event_end:
            return "event"
        return "post_event"

    @property
    def ref_date(self) -> date:
        """End of the acquisition window used for pace/trend/marginal cost: as_of, but never after
        the day before the event (registrations stop when the event starts)."""
        return min(self.as_of_date, self.event_start - timedelta(days=1))


def snapshot(conn: sqlite3.Connection, as_of: str | None = None) -> Snapshot:
    """Load all as-of-filtered frames (one query per table)."""
    a = resolve_as_of(conn, as_of)
    b = bound(a)
    ev = _event(conn)
    campaigns = _df(conn, "SELECT * FROM campaigns ORDER BY campaign_id")
    daily = _df(conn, "SELECT activity_id, activity_date, campaign_id, impressions, clicks, reported_reach, "
                      "landing_page_sessions, registration_starts, marketing_spend_inr, platform "
                      "FROM campaign_daily WHERE activity_date <= ?", (a,))
    for c in (*DAILY_COLS, "marketing_spend_inr"):
        daily[c] = pd.to_numeric(daily[c], errors="coerce").fillna(0).astype("int64")
    people = _df(conn, "SELECT person_id, person_type, first_seen_at, first_touch_source, first_campaign_id "
                       "FROM people")
    ext = people[people["person_type"] == "external"]
    identified = ext[ext["first_seen_at"].notna() & (ext["first_seen_at"] <= b)].copy()
    ext_ids = set(ext["person_id"])

    regs = _df(conn, "SELECT registration_id, person_id, campaign_id, registered_at FROM registrations "
                     "WHERE registered_at <= ?", (b,))
    regs = regs[regs["person_id"].isin(ext_ids)].copy()
    hist = _df(conn, "SELECT registration_id, status, effective_at, history_id FROM registration_history "
                     "WHERE effective_at <= ?", (b,))
    if len(hist):
        hist = hist.sort_values(["registration_id", "effective_at", "history_id"])
        latest = hist.drop_duplicates("registration_id", keep="last").set_index("registration_id")
        regs["status"] = regs["registration_id"].map(latest["status"])
        regs["status_at"] = regs["registration_id"].map(latest["effective_at"])
    else:
        regs["status"] = None
        regs["status_at"] = None
    regs["status"] = regs["status"].fillna("unknown")
    regs["reg_date"] = regs["registered_at"].str[:10]
    person_reg = (regs.sort_values(["registered_at", "registration_id"])
                  .drop_duplicates("person_id", keep="first")[["person_id", "campaign_id", "registered_at", "reg_date"]]
                  .copy())
    person_reg["campaign_id"] = person_reg["campaign_id"].fillna(UNATTRIBUTED)

    visits = _df(conn, "SELECT event_id, person_id, registration_id, campaign_id, occurred_at, source "
                       "FROM checkins WHERE result='admitted' AND verification='verified' AND occurred_at <= ?", (b,))
    visits = visits[visits["person_id"].isin(ext_ids)].copy()
    visitors = (visits.sort_values(["occurred_at", "event_id"]).drop_duplicates("person_id", keep="first")
                [["person_id", "occurred_at"]].copy())
    visitors["visit_date"] = visitors["occurred_at"].str[:10]
    reg_map = person_reg.set_index("person_id")["campaign_id"]
    ft_map = people.set_index("person_id")["first_campaign_id"]
    visitors["camp_registration"] = visitors["person_id"].map(reg_map).fillna(UNATTRIBUTED)
    visitors["camp_first_touch"] = visitors["person_id"].map(ft_map).fillna(UNATTRIBUTED)
    visitors["registered"] = visitors["person_id"].isin(set(person_reg["person_id"]))

    return Snapshot(a, ev, campaigns, daily, people, identified, regs, person_reg, visits, visitors)


def _targets_from(conn, as_of: str) -> dict:
    r = conn.execute("SELECT rowid AS id, * FROM targets WHERE effective_at <= ? "
                     "ORDER BY effective_at DESC, rowid DESC LIMIT 1", (bound(as_of),)).fetchone()
    if r is None:
        return {"version": None, "effective_at": None, "identified_external_people_goal": None,
                "registration_goal": None, "unique_external_visitors_goal": None, "marketing_budget_inr": None,
                "note": "no target version in effect on this date"}
    t = dict(r)
    t["version"] = t.pop("target_version")
    return t


def targets_at(conn: sqlite3.Connection, as_of: str | None = None) -> dict:
    """Targets in effect: the latest `targets` row with effective_at <= end of as_of (IST)."""
    a = resolve_as_of(conn, as_of)
    t = _targets_from(conn, a)
    t["as_of"] = a
    return t


# ---------------------------------------------------------------------------------------------
# Core aggregates
# ---------------------------------------------------------------------------------------------
def _status_counts(regs: pd.DataFrame) -> dict:
    vc = regs["status"].value_counts()
    out = {s: int(vc.get(s, 0)) for s in STATUSES}
    for s, n in vc.items():
        if s not in out:
            out[s] = int(n)  # e.g. 'unknown' = registration without any history version yet
    return out


def _new_regs_between(snap: Snapshot, start: date, end: date, campaign_id: str | None = None) -> int:
    """Distinct external people whose FIRST registration date is in (start, end]."""
    pr = snap.person_reg
    if campaign_id:
        pr = pr[pr["campaign_id"] == campaign_id]
    return int(((pr["reg_date"] > start.isoformat()) & (pr["reg_date"] <= end.isoformat())).sum())


def _spend_between(snap: Snapshot, start: date, end: date, campaign_id: str | None = None) -> int:
    d = snap.daily
    if campaign_id:
        d = d[d["campaign_id"] == campaign_id]
    m = (d["activity_date"] > start.isoformat()) & (d["activity_date"] <= end.isoformat())
    return int(d.loc[m, "marketing_spend_inr"].sum())


def _pace(snap: Snapshot, days: int, campaign_id: str | None = None) -> float:
    end = snap.ref_date
    return _new_regs_between(snap, end - timedelta(days=days), end, campaign_id) / days


def _totals(snap: Snapshot) -> dict:
    regs = snap.regs
    sc = _status_counts(regs)
    reg_visitors = int(snap.visitors["registered"].sum())
    d = snap.daily
    return {
        "identified_external_people": int(len(snap.identified)),
        "registered_external": int(snap.person_reg["person_id"].nunique()),
        "registrations": int(len(regs)),
        "active_registrations": int(sum(sc.get(s, 0) for s in ACTIVE_STATUSES)),
        "status_counts": sc,
        "unique_external_visitors": int(len(snap.visitors)),
        "registered_visitors": reg_visitors,
        "walk_in_visitors": int(len(snap.visitors)) - reg_visitors,
        "spend_inr": int(d["marketing_spend_inr"].sum()),
        **{c: int(d[c].sum()) for c in DAILY_COLS},
    }


def _projection(snap: Snapshot, tot: dict) -> dict:
    """Registrations/visitors at the event: current + trailing pace x days left (CONTRACT §4)."""
    days_left = (snap.event_start - snap.as_of_date).days
    assumptions: list[str] = []
    paces = {w: _pace(snap, w) for w in (PACE_WINDOW_DAYS, *PACE_LOW_HIGH_WINDOWS)}
    reg_now = tot["registered_external"]
    vis_now = tot["unique_external_visitors"]
    if snap.phase != "pre_event":
        note = ("Event in progress: values are actuals so far, not a forecast."
                if snap.phase == "event" else "Event is over: values are actuals, not a forecast.")
        return {"registrations": {"base": reg_now, "low": reg_now, "high": reg_now},
                "visitors": {"base": vis_now, "low": vis_now, "high": vis_now},
                "days_left": max(days_left, 0), "pace_per_day": {f"{k}d": round(v, 2) for k, v in paces.items()},
                "show_up_rate": ratio(tot["registered_visitors"], reg_now), "show_up_assumed": False,
                "assumed": False, "is_actual": True, "assumptions": [note]}
    base_new = paces[PACE_WINDOW_DAYS] * days_left
    lo_new = min(paces.values()) * days_left
    hi_new = max(paces.values()) * days_left
    active_share = ratio(tot["active_registrations"], tot["registrations"]) or 1.0
    # historical show-up rate is unknown before the event -> explicit assumption
    if tot["registered_visitors"] > 0:
        show_up = tot["registered_visitors"] / reg_now
        show_assumed = False
    else:
        show_up = ASSUMED_SHOW_UP
        show_assumed = True
        assumptions.append(f"Show-up rate unknown before the event: ASSUMED_SHOW_UP = {ASSUMED_SHOW_UP:.0%} "
                           "of active registrations (assumption, not data).")
    assumptions += [
        f"Registrations = {reg_now} now + trailing {PACE_WINDOW_DAYS}-day pace "
        f"{paces[PACE_WINDOW_DAYS]:.1f}/day x {days_left} days to event start.",
        f"Low/high band uses the slowest/fastest of the 7/14/28-day paces "
        f"({', '.join(f'{v:.1f}' for v in paces.values())} per day).",
        f"New registrations stay active at today's active share ({active_share:.1%}); "
        "no extra cancellations modelled.",
        "Walk-ins are not forecast (none observable before the event); visitors are registered visitors only.",
    ]

    def vis(new: float) -> int:
        return round((tot["active_registrations"] + new * active_share) * show_up)

    return {
        "registrations": {"base": round(reg_now + base_new), "low": round(reg_now + lo_new), "high": round(reg_now + hi_new)},
        "visitors": {"base": vis(base_new), "low": vis(lo_new), "high": vis(hi_new)},
        "active_registrations": {"base": round(tot["active_registrations"] + base_new * active_share)},
        "days_left": days_left,
        "pace_per_day": {f"{k}d": round(v, 2) for k, v in paces.items()},
        "show_up_rate": round(show_up, 4), "show_up_assumed": show_assumed, "assumed": show_assumed,
        "is_actual": False, "assumptions": assumptions,
    }


def _funnel_stages(tot: dict, *, confirmed: int, visitors: int, visitors_note: str | None = None) -> list[dict]:
    stages = [
        {"stage": "Impressions", "value": tot["impressions"], "kind": "anonymous_events"},
        {"stage": "Clicks", "value": tot["clicks"], "kind": "anonymous_events"},
        {"stage": "Landing page sessions", "value": tot["landing_page_sessions"], "kind": "anonymous_events"},
        {"stage": "Registration starts", "value": tot["registration_starts"], "kind": "anonymous_events"},
        {"stage": "Identified people", "value": tot["identified_external_people"], "kind": "people"},
        {"stage": "Registered people", "value": tot["registered_external"], "kind": "people"},
        {"stage": "Confirmed registrations", "value": confirmed, "kind": "people"},
        {"stage": "Verified visitors", "value": visitors, "kind": "people"},
    ]
    prev = None
    for s in stages:
        s["conversion_from_prev"] = ratio(s["value"], prev) if prev is not None else None
        prev = s["value"]
    walk_ins = tot.get("walk_in_visitors") or 0
    if walk_ins and tot.get("registered_visitors") is not None:
        # walk-ins never had a registration, so they are not part of "confirmed": compare like with like
        stages[-1]["conversion_from_prev"] = ratio(tot["registered_visitors"], confirmed)
        stages[-1]["conversion_basis"] = (f"of confirmed registrations (registered visitors only; {walk_ins} "
                                          "walk-ins excluded)")
    if visitors_note:
        stages[-1]["note"] = visitors_note
    stages[4]["note"] = "People stages count distinct person_id; the stages above are anonymous events (not people)."
    return stages


def overview(conn: sqlite3.Connection, as_of: str | None = None) -> dict:
    """Headline KPIs, target progress, funnel and projection as of end of `as_of` (IST)."""
    snap = snapshot(conn, as_of)
    tot = _totals(snap)
    tg = _targets_from(conn, snap.as_of)
    kpis = {
        "identified_external_people": tot["identified_external_people"],
        "registered_external": tot["registered_external"],
        "active_registrations": tot["active_registrations"],
        "status_counts": tot["status_counts"],
        "unique_external_visitors": tot["unique_external_visitors"],
        "registered_visitors": tot["registered_visitors"],
        "walk_in_visitors": tot["walk_in_visitors"],
        "spend_inr": tot["spend_inr"],
        "cpl_inr": _inr(tot["spend_inr"], tot["identified_external_people"]),
        "cpr_inr": _inr(tot["spend_inr"], tot["registered_external"]),
        "cpv_inr": _inr(tot["spend_inr"], tot["unique_external_visitors"]),
        "cpv_campaign_attributed_inr": _inr(tot["spend_inr"], tot["registered_visitors"]),
        "lead_to_reg": ratio(tot["registered_external"], tot["identified_external_people"]),
        "show_up_rate": (ratio(tot["registered_visitors"], tot["registered_external"])
                         if snap.phase != "pre_event" else None),
        "ctr": ratio(tot["clicks"], tot["impressions"]),
        "anonymous_events": {c: tot[c] for c in DAILY_COLS},
    }
    budget = tg.get("marketing_budget_inr")
    progress = {
        "identified_pct": _pct(tot["identified_external_people"], tg.get("identified_external_people_goal")),
        "registration_pct": _pct(tot["registered_external"], tg.get("registration_goal")),
        "visitors_pct": _pct(tot["unique_external_visitors"], tg.get("unique_external_visitors_goal")),
        "budget_used_pct": _pct(tot["spend_inr"], budget),
        "budget_remaining_inr": None if budget is None else budget - tot["spend_inr"],
    }
    vis_note = (f"{tot['walk_in_visitors']} of {tot['unique_external_visitors']} verified visitors are walk-ins "
                "without a registration (no campaign).") if tot["unique_external_visitors"] else None
    return _clean({
        "as_of": snap.as_of,
        "phase": snap.phase,
        "event": snap.event,
        "targets": {k: tg.get(k) for k in ("version", "effective_at", "identified_external_people_goal",
                                           "registration_goal", "unique_external_visitors_goal",
                                           "marketing_budget_inr")},
        "kpis": kpis,
        "progress": progress,
        "funnel": _funnel_stages(tot, confirmed=tot["status_counts"].get("confirmed", 0),
                                 visitors=tot["unique_external_visitors"], visitors_note=vis_note),
        "projection": _projection(snap, tot),
        "days_to_event": max((snap.event_start - snap.as_of_date).days, 0),
        "definitions": {
            "as_of": "end of day Asia/Kolkata; nothing later is counted",
            "people": "distinct person_id, person_type='external'",
            "visitors": "admitted + verified check-ins, walk-ins included",
            "anonymous_events": "impressions/clicks/reach/sessions/registration_starts are events, not people",
        },
    })


# ---------------------------------------------------------------------------------------------
# Campaign level
# ---------------------------------------------------------------------------------------------
def _check_attr(attribution: str) -> str:
    if attribution not in ("registration", "first_touch"):
        raise ValueError("attribution must be 'registration' or 'first_touch'")
    return attribution


def _campaign_frame(snap: Snapshot, attribution: str) -> pd.DataFrame:
    """One row per campaign (+ 'unattributed' when it has people) with raw counts."""
    cids = list(snap.campaigns["campaign_id"])
    idx = pd.Index(cids + [UNATTRIBUTED], name="campaign_id")
    out = pd.DataFrame(index=idx)
    d = snap.daily
    g = d.groupby("campaign_id")[[*DAILY_COLS, "marketing_spend_inr"]].sum()
    for c in [*DAILY_COLS, "marketing_spend_inr"]:
        out[c] = g[c].reindex(idx).fillna(0).astype("int64")
    out = out.rename(columns={"marketing_spend_inr": "spend_inr"})
    ident = snap.identified["first_campaign_id"].fillna(UNATTRIBUTED).value_counts()
    out["identified"] = ident.reindex(idx).fillna(0).astype("int64")
    if attribution == "registration":
        reg_camp = snap.person_reg["campaign_id"]
        regs = snap.regs.assign(campaign_id=snap.regs["campaign_id"].fillna(UNATTRIBUTED))
        vis_col = "camp_registration"
    else:
        ft = snap.people.set_index("person_id")["first_campaign_id"]
        reg_camp = snap.person_reg["person_id"].map(ft).fillna(UNATTRIBUTED)
        regs = snap.regs.assign(campaign_id=snap.regs["person_id"].map(ft).fillna(UNATTRIBUTED))
        vis_col = "camp_first_touch"
    out["registered"] = reg_camp.value_counts().reindex(idx).fillna(0).astype("int64")
    st = regs.groupby(["campaign_id", "status"]).size().unstack(fill_value=0)
    for s in STATUSES:
        out[s] = (st[s] if s in st.columns else pd.Series(dtype="int64")).reindex(idx).fillna(0).astype("int64")
    out["active"] = out["confirmed"] + out["interested"] + out["waitlisted"]
    out["registrations"] = regs["campaign_id"].value_counts().reindex(idx).fillna(0).astype("int64")
    out["visitors"] = snap.visitors[vis_col].value_counts().reindex(idx).fillna(0).astype("int64")
    # windows for marginal cost / trend
    end = snap.ref_date
    pr = snap.person_reg.assign(c=reg_camp.values)
    w0 = (end - timedelta(days=PACE_WINDOW_DAYS)).isoformat()
    t0 = (end - timedelta(days=TREND_WINDOW_DAYS)).isoformat()
    t1 = (end - timedelta(days=2 * TREND_WINDOW_DAYS)).isoformat()
    e = end.isoformat()
    out["regs_window"] = pr[(pr.reg_date > w0) & (pr.reg_date <= e)]["c"].value_counts().reindex(idx).fillna(0).astype("int64")
    out["regs_last_7d"] = pr[(pr.reg_date > t0) & (pr.reg_date <= e)]["c"].value_counts().reindex(idx).fillna(0).astype("int64")
    out["regs_prev_7d"] = pr[(pr.reg_date > t1) & (pr.reg_date <= t0)]["c"].value_counts().reindex(idx).fillna(0).astype("int64")
    dw = d[(d.activity_date > w0) & (d.activity_date <= e)]
    out["spend_window"] = dw.groupby("campaign_id")["marketing_spend_inr"].sum().reindex(idx).fillna(0).astype("int64")
    if out.loc[UNATTRIBUTED, ["identified", "registered", "visitors", "spend_inr"]].sum() == 0:
        out = out.drop(index=UNATTRIBUTED)
    return out


def campaign_table(conn: sqlite3.Connection, as_of: str | None = None, attribution: str = "registration") -> list[dict]:
    """Per-campaign KPIs. Registered/visitors follow `attribution`; identified is first-touch.
    Rates: ctr=clicks/impressions, lead_to_reg=registered/identified, show_up_rate=visitors/registered,
    cpl/cpr/cpv = spend / identified|registered|visitors; trend_7d = (regs last 7d - prev 7d)/prev 7d,
    with the window ending at min(as_of, day before event). verdict comes from recommendations()."""
    attribution = _check_attr(attribution)
    snap = snapshot(conn, as_of)
    return _clean(_campaign_rows(snap, attribution, _verdicts(snap)))


def _campaign_rows(snap: Snapshot, attribution: str, verdicts: dict[str, str] | None = None) -> list[dict]:
    f = _campaign_frame(snap, attribution)
    camps = snap.campaigns.set_index("campaign_id")
    total_reg = int(f["registered"].sum())
    rows = []
    for cid, r in f.iterrows():
        c = {k: _py(v) for k, v in camps.loc[cid].to_dict().items()} if cid in camps.index else {}
        rows.append({
            "campaign_id": cid,
            "campaign_name": c.get("campaign_name") or UNATTRIBUTED_LABEL,
            "channel": c.get("channel"),
            "owner_name": c.get("owner_name"),
            "status": c.get("status") or ("n/a" if cid == UNATTRIBUTED else "active"),
            "spend_inr": int(r.spend_inr),
            "planned_budget_inr": _py(c.get("planned_budget_inr")),
            "notes": c.get("notes"), "objective": c.get("objective"), "target_audience": c.get("target_audience"),
            "planned_start_at": c.get("planned_start_at"), "planned_end_at": c.get("planned_end_at"),
            "updated_at": c.get("updated_at"),
            "impressions": int(r.impressions), "clicks": int(r.clicks), "ctr": ratio(r.clicks, r.impressions),
            "reported_reach": int(r.reported_reach),
            "landing_page_sessions": int(r.landing_page_sessions),
            "registration_starts": int(r.registration_starts),
            "session_to_reg_start": ratio(r.registration_starts, r.landing_page_sessions),
            "identified": int(r.identified),
            "registered": int(r.registered),
            "confirmed": int(r.confirmed), "interested": int(r.interested),
            "waitlisted": int(r.waitlisted), "cancelled": int(r.cancelled), "active": int(r.active),
            "visitors": int(r.visitors),
            "lead_to_reg": None if cid == UNATTRIBUTED else ratio(r.registered, r.identified),
            "show_up_rate": ratio(r.visitors, r.registered) if snap.phase != "pre_event" else None,
            "cancel_rate": ratio(r.cancelled, r.registrations),
            "cpl_inr": None if cid == UNATTRIBUTED else _inr(r.spend_inr, r.identified),
            "cpr_inr": None if cid == UNATTRIBUTED else _inr(r.spend_inr, r.registered),
            "cpv_inr": None if cid == UNATTRIBUTED else _inr(r.spend_inr, r.visitors),
            "marginal_cpr_inr": None if cid == UNATTRIBUTED else _inr(r.spend_window, r.regs_window),
            "spend_window_inr": int(r.spend_window), "regs_window": int(r.regs_window),
            "share_of_registrations": ratio(r.registered, total_reg),
            "regs_last_7d": int(r.regs_last_7d), "regs_prev_7d": int(r.regs_prev_7d),
            "trend_7d": ratio(r.regs_last_7d - r.regs_prev_7d, r.regs_prev_7d),
            "verdict": (verdicts or {}).get(cid),
            "attribution": attribution,
            "as_of": snap.as_of,
        })
    return rows


def funnel(conn: sqlite3.Connection, as_of: str | None = None, campaign_id: str | None = None,
           attribution: str = "registration") -> dict:
    """Funnel stages (anonymous events then people) for the portfolio or one campaign."""
    attribution = _check_attr(attribution)
    snap = snapshot(conn, as_of)
    if not campaign_id:
        tot = _totals(snap)
        stages = _funnel_stages(tot, confirmed=tot["status_counts"].get("confirmed", 0),
                                visitors=tot["unique_external_visitors"],
                                visitors_note=f"includes {tot['walk_in_visitors']} walk-in visitors without a campaign")
        return _clean({"as_of": snap.as_of, "campaign_id": None, "attribution": attribution, "stages": stages})
    rows = {r["campaign_id"]: r for r in _campaign_rows(snap, attribution)}
    if campaign_id not in rows:
        raise LookupError(f"campaign {campaign_id} not found")
    r = rows[campaign_id]
    tot = {"impressions": r["impressions"], "clicks": r["clicks"], "landing_page_sessions": r["landing_page_sessions"],
           "registration_starts": r["registration_starts"], "identified_external_people": r["identified"],
           "registered_external": r["registered"]}
    stages = _funnel_stages(tot, confirmed=r["confirmed"], visitors=r["visitors"])
    stages[4]["note"] = "Identified people use first-touch campaign (people.first_campaign_id)."
    return _clean({"as_of": snap.as_of, "campaign_id": campaign_id, "campaign_name": r["campaign_name"],
                   "attribution": attribution, "stages": stages})


# ---------------------------------------------------------------------------------------------
# Time series
# ---------------------------------------------------------------------------------------------
def timeseries(conn: sqlite3.Connection, metric: str, as_of: str | None = None, campaign_id: str | None = None,
               cumulative: bool = False) -> list[dict]:
    """Daily series [{date, value}] from event.history_start to as_of.
    Flows: impressions/clicks/reported_reach/landing_page_sessions/registration_starts/spend by activity_date;
    identified = new external people by first_seen date (campaign = first touch); registrations = new
    registered external people by first registration date (registration attribution); visitors = new
    verified visitors by first admission date. 'confirmed' is a stock: confirmed registrations as of
    the end of each day (cumulative flag ignored). reported_reach is a daily platform figure; its
    cumulative sum is NOT unique people."""
    if metric not in TIMESERIES_METRICS:
        raise ValueError(f"metric must be one of {TIMESERIES_METRICS}")
    snap = snapshot(conn, as_of)
    start = _d(snap.event["history_start"])
    end = snap.as_of_date
    if end < start:
        return []
    days = pd.date_range(start, end, freq="D").strftime("%Y-%m-%d")
    if metric in (*DAILY_COLS, "spend"):
        d = snap.daily if not campaign_id else snap.daily[snap.daily["campaign_id"] == campaign_id]
        col = "marketing_spend_inr" if metric == "spend" else metric
        s = d.groupby("activity_date")[col].sum()
    elif metric == "identified":
        p = snap.identified if not campaign_id else snap.identified[snap.identified["first_campaign_id"] == campaign_id]
        s = p["first_seen_at"].str[:10].value_counts()
    elif metric == "registrations":
        p = snap.person_reg if not campaign_id else snap.person_reg[snap.person_reg["campaign_id"] == campaign_id]
        s = p["reg_date"].value_counts()
    elif metric == "visitors":
        v = snap.visitors if not campaign_id else snap.visitors[snap.visitors["camp_registration"] == campaign_id]
        s = v["visit_date"].value_counts()
    else:  # confirmed (stock) via version validity intervals
        return _confirmed_series(conn, snap, days, campaign_id)
    s = s.reindex(days).fillna(0)
    if cumulative:
        s = s.cumsum()
    return [{"date": d, "value": int(v)} for d, v in s.items()]


def _confirmed_series(conn, snap: Snapshot, days, campaign_id: str | None) -> list[dict]:
    b = bound(snap.as_of)
    h = _df(conn, "SELECT h.registration_id, h.status, h.effective_at, h.history_id, r.registered_at, r.campaign_id "
                  "FROM registration_history h JOIN registrations r USING(registration_id) "
                  "JOIN people p ON p.person_id = r.person_id "
                  "WHERE p.person_type='external' AND h.effective_at <= ?", (b,))
    if campaign_id:
        h = h[h["campaign_id"] == campaign_id]
    h = h.sort_values(["registration_id", "effective_at", "history_id"])
    # a version is the state at end of day D for D in [date(effective), date(next effective) - 1]
    h["start"] = h["effective_at"].str[:10]
    # a registration only counts once registered_at <= end of day
    rd = h["registered_at"].str[:10]
    h["start"] = h["start"].where(h["start"] >= rd, rd)
    h["next"] = h.groupby("registration_id")["effective_at"].shift(-1).str[:10]
    conf = h[h["status"] == "confirmed"]
    delta = pd.Series(0, index=pd.Index(days))
    add = conf["start"].value_counts()
    rem = conf["next"].dropna().value_counts()
    delta = delta.add(add.reindex(delta.index).fillna(0), fill_value=0)
    delta = delta.sub(rem.reindex(delta.index).fillna(0), fill_value=0)
    # versions whose start is before the first day (should not happen) are added on day 1
    early = int(add[add.index < days[0]].sum()) - int(rem[rem.index < days[0]].sum())
    vals = delta.cumsum() + early
    # same-day supersession (start == next) adds and removes on the same day -> net 0, as required
    return [{"date": d, "value": int(v)} for d, v in vals.items()]


# ---------------------------------------------------------------------------------------------
# Scoring, recommendations, diagnostics
# ---------------------------------------------------------------------------------------------
def _scorecard(snap: Snapshot) -> tuple[pd.DataFrame, dict]:
    """Per campaign: marginal cost per registration and per expected visitor, quality and stage ratios
    vs the pooled portfolio. Excludes the unattributed bucket."""
    f = _campaign_frame(snap, "registration")
    f = f.drop(index=UNATTRIBUTED, errors="ignore")
    post = snap.phase != "pre_event"
    port: dict[str, Any] = {}
    # marginal (window) cost; fall back to cumulative when the window has no registrations portfolio-wide
    use_window = f["regs_window"].sum() > 0 and snap.phase == "pre_event"
    f["cost_base_spend"] = f["spend_window"] if use_window else f["spend_inr"]
    f["cost_base_regs"] = f["regs_window"] if use_window else f["registered"]
    port["cost_basis"] = (f"marginal: last {PACE_WINDOW_DAYS} days to {snap.ref_date}" if use_window
                          else "cumulative to date")
    f["mcpr"] = [_inr(s, r) for s, r in zip(f["cost_base_spend"], f["cost_base_regs"])]
    port["mcpr"] = _inr(f["cost_base_spend"].sum(), f["cost_base_regs"].sum())
    # quality: actual show-up after the event, active-registration share before it
    if post:
        f["quality"] = [ratio(v, r) for v, r in zip(f["visitors"], f["registered"])]
        port["quality"] = ratio(f["visitors"].sum(), f["registered"].sum())
        port["quality_metric"] = "show_up_rate (verified visitors / registered)"
    else:
        f["quality"] = [ratio(a, n) for a, n in zip(f["active"], f["registrations"])]
        port["quality"] = ratio(f["active"].sum(), f["registrations"].sum())
        port["quality_metric"] = "active share of registrations (1 - cancelled share); show-up not yet observable"
    f["quality_ratio"] = [ratio(q, port["quality"]) if q is not None else None for q in f["quality"]]
    # expected show-up per campaign (for cost per expected visitor)
    if post:
        f["exp_show_up"] = f["quality"]
    else:
        f["exp_show_up"] = [None if qr is None else round(ASSUMED_SHOW_UP * qr, 4) for qr in f["quality_ratio"]]
    f["mcpv"] = [None if (m is None or not s) else round(m / s, 2) for m, s in zip(f["mcpr"], f["exp_show_up"])]
    port_show = port["quality"] if post else ASSUMED_SHOW_UP
    port["mcpv"] = None if (port["mcpr"] is None or not port_show) else round(port["mcpr"] / port_show, 2)
    f["cost_ratio"] = [ratio(m, port["mcpv"]) if m is not None else None for m in f["mcpv"]]
    # funnel stage rates vs portfolio
    stages = {
        "ctr": ("clicks", "impressions"),
        "click_to_session": ("landing_page_sessions", "clicks"),
        "session_to_reg_start": ("registration_starts", "landing_page_sessions"),
        "lead_to_reg": ("registered", "identified"),
    }
    if post:
        stages["show_up"] = ("visitors", "registered")
    port["stages"] = {}
    for name, (n, dn) in stages.items():
        pr = ratio(f[n].sum(), f[dn].sum())
        port["stages"][name] = pr
        f[f"stage_{name}"] = [ratio(a, b) for a, b in zip(f[n], f[dn])]
        f[f"stage_{name}_ratio"] = [ratio(x, pr) if (x is not None and pr) else None for x in f[f"stage_{name}"]]
    f.attrs["stages"] = list(stages)
    return f, port


def _verdict_for(r: pd.Series, port: dict, stages: list[str]) -> tuple[str, float | None, list[str]]:
    th = THRESHOLDS
    reasons: list[str] = []
    cr, qr = _py(r["cost_ratio"]), _py(r["quality_ratio"])
    status = r.get("status") or "active"
    if r["registered"] < th["min_registrations_for_verdict"] and r["spend_inr"] <= 0:
        return "keep", None, ["Not enough data yet (no spend and fewer than "
                              f"{th['min_registrations_for_verdict']} registrations)."]
    worst_stage, worst_ratio = None, None
    for s in stages:
        v = _py(r[f"stage_{s}_ratio"])
        if v is not None and (worst_ratio is None or v < worst_ratio):
            worst_stage, worst_ratio = s, v
    # score 0-100: 45 cost efficiency, 30 quality, 15 momentum, 10 share
    e = 0.5 if cr is None else min(1 / cr, 2) / 2 if cr > 0 else 1.0
    q = 0.5 if qr is None else min(qr, 1.5) / 1.5
    tr = _py(r["trend"])
    m = 0.5 if tr is None else max(0.0, min(1.0, (1 + tr) / 2))
    s_ = min(_py(r["share"]) or 0, 0.4) / 0.4
    score = round(100 * (0.45 * e + 0.30 * q + 0.15 * m + 0.10 * s_), 1)

    if cr is not None:
        reasons.append(f"Marginal cost per expected visitor INR {r['mcpv']:.0f} = {cr:.2f}x portfolio "
                       f"(INR {port['mcpv']:.0f}); marginal CPR INR {r['mcpr']:.0f}.")
    if qr is not None:
        reasons.append(f"Quality ({'show-up' if 'show_up' in port['quality_metric'] else 'active share'}) "
                       f"{r['quality']:.1%} = {qr:.2f}x portfolio ({port['quality']:.1%}).")
    if worst_stage and worst_ratio is not None:
        reasons.append(f"Weakest funnel stage: {worst_stage} at {worst_ratio:.2f}x portfolio rate.")
    if tr is not None:
        reasons.append(f"Registrations last 7d vs prior 7d: {tr:+.0%}.")

    no_reg_spend = r["cost_base_spend"] >= th["stop_min_spend_no_regs_inr"] and r["cost_base_regs"] == 0
    if no_reg_spend:
        verdict = "stop"
        reasons.insert(0, f"Spent INR {int(r['cost_base_spend'])} in the window with zero new registrations.")
    elif cr is not None and cr >= th["stop_min_cost_ratio"] and (qr is None or qr < th["stop_max_quality_ratio"]):
        verdict = "stop"
        reasons.insert(0, f"Cost >= {th['stop_min_cost_ratio']}x portfolio and quality below portfolio.")
    elif (cr is not None and cr <= th["scale_max_cost_ratio"] and qr is not None
          and qr >= th["scale_min_quality_ratio"]):
        verdict = "scale"
        reasons.insert(0, f"Cost <= {th['scale_max_cost_ratio']}x portfolio with quality >= "
                          f"{th['scale_min_quality_ratio']}x: best place for the next rupee.")
    elif ((cr is not None and cr >= th["fix_min_cost_ratio"]) or (qr is not None and qr < th["fix_max_quality_ratio"])
          or (worst_ratio is not None and worst_ratio < th["fix_max_stage_ratio"])):
        verdict = "fix"
        reasons.insert(0, "Fixable weakness: " + ", ".join(
            x for x in [
                f"cost {cr:.2f}x portfolio" if cr is not None and cr >= th["fix_min_cost_ratio"] else None,
                f"quality {qr:.2f}x portfolio" if qr is not None and qr < th["fix_max_quality_ratio"] else None,
                f"{worst_stage} {worst_ratio:.2f}x portfolio" if worst_ratio is not None
                and worst_ratio < th["fix_max_stage_ratio"] else None,
            ] if x))
    else:
        verdict = "keep"
        reasons.insert(0, "Within normal bands on cost and quality.")
    if status in ("stopped", "paused"):
        reasons.append(f"Campaign is currently '{status}' in the management tool.")
    return verdict, score, reasons


def _recs(snap: Snapshot) -> list[dict]:
    f, port = _scorecard(snap)
    stages = f.attrs["stages"]
    camps = snap.campaigns.set_index("campaign_id")
    total_reg = f["registered"].sum()
    f["share"] = [ratio(x, total_reg) for x in f["registered"]]
    f["trend"] = [ratio(a - b, b) for a, b in zip(f["regs_last_7d"], f["regs_prev_7d"])]
    out = []
    for cid, r in f.iterrows():
        r = r.astype(object)
        r["status"] = camps.loc[cid].get("status") if cid in camps.index else None
        if r["spend_inr"] == 0 and r["registered"] == 0 and r["identified"] == 0:
            verdict, score, reasons = "keep", None, ["No activity recorded yet; no evidence for a verdict."]
        else:
            verdict, score, reasons = _verdict_for(r, port, stages)
        out.append({
            "campaign_id": cid,
            "campaign_name": camps.loc[cid].get("campaign_name") if cid in camps.index else cid,
            "status": r["status"],
            "verdict": verdict,
            "score": score,
            "reasons": reasons,
            "metrics": {
                "spend_inr": int(r["spend_inr"]), "registered": int(r["registered"]), "visitors": int(r["visitors"]),
                "marginal_spend_inr": int(r["cost_base_spend"]), "marginal_regs": int(r["cost_base_regs"]),
                "marginal_cpr_inr": _py(r["mcpr"]), "marginal_cost_per_expected_visitor_inr": _py(r["mcpv"]),
                "cost_ratio": _py(r["cost_ratio"]), "quality": _py(r["quality"]),
                "quality_ratio": _py(r["quality_ratio"]), "trend_7d": _py(r["trend"]),
                "share_of_registrations": _py(r["share"]),
                "stage_ratios": {s: _py(r[f"stage_{s}_ratio"]) for s in stages},
            },
            "thresholds": dict(THRESHOLDS),
            "portfolio": {"marginal_cpr_inr": port["mcpr"], "marginal_cost_per_expected_visitor_inr": port["mcpv"],
                          "quality": port["quality"], "quality_metric": port["quality_metric"],
                          "cost_basis": port["cost_basis"], "stage_rates": port["stages"]},
        })
    out.sort(key=lambda x: (-(x["score"] or 0)))
    return out


def _verdicts(snap: Snapshot) -> dict[str, str]:
    try:
        return {r["campaign_id"]: r["verdict"] for r in _recs(snap)}
    except Exception:  # verdicts are decoration on the table; never break it
        return {}


def recommendations(conn: sqlite3.Connection, as_of: str | None = None) -> list[dict]:
    """Scale / keep / fix / stop per campaign with a transparent 0-100 score.

    cost  = marginal cost per expected verified visitor = marginal CPR / expected show-up, where marginal
            CPR = spend / new registrations in the last 14 days to min(as_of, day before event)
            (cumulative after the event) and expected show-up = actual show-up after the event, else
            ASSUMED_SHOW_UP x (campaign active share / portfolio active share).
    quality = show-up rate (post-event) or active share of registrations (pre-event), vs portfolio.
    Rules (first match): stop if >= INR 5,000 spent in the window with 0 registrations, or cost >= 2x
    portfolio with quality < 1x; scale if cost <= 0.8x and quality >= 0.95x; fix if cost >= 1.25x or
    quality < 0.85x or any funnel stage < 0.75x portfolio; else keep.
    score = 100 x (0.45 efficiency + 0.30 quality + 0.15 momentum + 0.10 share), each in [0,1].
    """
    snap = snapshot(conn, as_of)
    recs = _recs(snap)
    for r in recs:
        r["as_of"] = snap.as_of
        r["phase"] = snap.phase
    return _clean(recs)


def diagnostics(conn: sqlite3.Connection, as_of: str | None = None) -> list[dict]:
    """Evidence-backed findings, most severe first. Each: {severity, kind, campaign_id, title,
    evidence{...numbers...}, suggestion}. Uses only data <= as_of."""
    snap = snapshot(conn, as_of)
    tot = _totals(snap)
    tg = _targets_from(conn, snap.as_of)
    f, port = _scorecard(snap)
    camps = snap.campaigns.set_index("campaign_id")
    name = lambda c: camps.loc[c, "campaign_name"] if c in camps.index else c  # noqa: E731
    out: list[dict] = []

    def add(sev, kind, cid, title, evidence, suggestion):
        out.append({"severity": sev, "kind": kind, "campaign_id": cid,
                    "campaign_name": name(cid) if cid else None, "title": title,
                    "evidence": {k: _py(v) for k, v in evidence.items()}, "suggestion": suggestion,
                    "as_of": snap.as_of})

    total_spend = max(tot["spend_inr"], 1)

    # 1) pace / gap vs targets
    proj = _projection(snap, tot)
    for metric, cur, goal_key, proj_key in (
        ("registrations", tot["registered_external"], "registration_goal", "registrations"),
        ("verified visitors", tot["unique_external_visitors"], "unique_external_visitors_goal", "visitors"),
        ("identified people", tot["identified_external_people"], "identified_external_people_goal", None),
    ):
        goal = tg.get(goal_key)
        if not goal:
            continue
        if snap.phase == "pre_event" and proj_key:
            base = proj[proj_key]["base"]
            days = proj["days_left"]
            gap = goal - base
            if gap > 0:
                need = (goal - cur) / days if days else None
                cur_pace = proj["pace_per_day"][f"{PACE_WINDOW_DAYS}d"]
                ev = {"current": cur, "goal": goal, "projected_base": base,
                      "projected_low": proj[proj_key]["low"], "projected_high": proj[proj_key]["high"],
                      "shortfall_vs_goal": gap, "days_to_event": days, "target_version": tg.get("version")}
                if metric == "registrations":
                    ev.update(required_regs_per_day=round(need, 1) if need else None,
                              current_regs_per_day_14d=cur_pace)
                if metric == "verified visitors":
                    ev.update(show_up_rate_used=proj["show_up_rate"], show_up_assumed=proj["show_up_assumed"])
                sev = "high" if gap / goal > 0.10 else "medium"
                add(sev, "pace_gap", None, f"Projected {metric} {base} miss the goal of {goal} by {gap}",
                    ev, "Shift budget to the lowest marginal cost-per-visitor campaigns (see budget reallocation) "
                        "and add a confirmation/reminder push to protect show-up.")
        elif snap.phase != "pre_event" and cur < goal:
            add("high" if (goal - cur) / goal > 0.10 else "medium", "target_missed", None,
                f"{metric.capitalize()} {cur} vs goal {goal} ({cur / goal:.0%})",
                {"actual": cur, "goal": goal, "shortfall": goal - cur, "attainment": round(cur / goal, 4),
                 "target_version": tg.get("version")},
                "Post-mortem: compare campaign show-up and cost per verified visitor before planning the next edition.")

    # 2) budget overrun risk
    budget = tg.get("marketing_budget_inr")
    if budget:
        if snap.phase == "pre_event":
            daily_rate = _spend_between(snap, snap.ref_date - timedelta(days=PACE_WINDOW_DAYS), snap.ref_date) / PACE_WINDOW_DAYS
            run_days = max((snap.event_end - snap.as_of_date).days + 1, 0)
            projected = tot["spend_inr"] + daily_rate * run_days
            if projected > budget:
                add("high" if projected > budget * 1.05 else "medium", "budget_overrun_risk", None,
                    f"Spend run-rate projects INR {projected:,.0f} vs budget INR {budget:,}",
                    {"spend_to_date_inr": tot["spend_inr"], "budget_inr": budget,
                     "daily_run_rate_14d_inr": round(daily_rate), "days_of_spend_left": run_days,
                     "projected_spend_inr": round(projected), "projected_overrun_inr": round(projected - budget)},
                    "Cap the highest marginal-cost campaigns now; keep budget for the final-week reminders.")
            elif budget - projected > 0.15 * budget:
                add("low", "budget_underspend", None,
                    f"Run-rate leaves INR {budget - projected:,.0f} of the budget unused",
                    {"spend_to_date_inr": tot["spend_inr"], "budget_inr": budget,
                     "daily_run_rate_14d_inr": round(daily_rate), "projected_spend_inr": round(projected)},
                    "Deploy the headroom into 'scale' campaigns while marginal cost stays below portfolio.")
        elif tot["spend_inr"] > budget:
            add("high", "budget_overrun", None, f"Spend INR {tot['spend_inr']:,} exceeded budget INR {budget:,}",
                {"spend_inr": tot["spend_inr"], "budget_inr": budget, "overrun_inr": tot["spend_inr"] - budget}, "Review approvals.")
    for cid, r in f.iterrows():
        pb = camps.loc[cid, "planned_budget_inr"] if cid in camps.index else None
        if pb is not None and not pd.isna(pb) and r["spend_inr"] > pb:
            add("medium", "campaign_budget_overrun", cid, f"{name(cid)} spent INR {int(r['spend_inr']):,} vs planned INR {int(pb):,}",
                {"spend_inr": int(r["spend_inr"]), "planned_budget_inr": int(pb)}, "Pause or re-approve the campaign budget.")

    # 3) funnel bottlenecks per campaign
    stage_labels = {"ctr": "click-through (clicks/impressions)", "click_to_session": "click -> landing session",
                    "session_to_reg_start": "session -> registration start", "lead_to_reg": "identified -> registered",
                    "show_up": "registered -> verified visit (show-up)"}
    for cid, r in f.iterrows():
        worst, wr = None, None
        for s in f.attrs["stages"]:
            if s == "show_up":  # covered by the dedicated low_show_up finding
                continue
            v = _py(r[f"stage_{s}_ratio"])
            if v is not None and (wr is None or v < wr):
                worst, wr = s, v
        if worst and wr is not None and wr < THRESHOLDS["fix_max_stage_ratio"] + 0.1:
            share = r["spend_inr"] / total_spend
            sev = "high" if (wr < 0.6 and share >= 0.15) or (worst == "show_up" and wr < 0.8 and share >= 0.15) else (
                "medium" if wr < THRESHOLDS["fix_max_stage_ratio"] or share >= 0.15 else "low")
            add(sev, "funnel_bottleneck", cid,
                f"{name(cid)}: weakest stage is {stage_labels[worst]} at {wr:.2f}x portfolio",
                {"stage": worst, "campaign_rate": r[f"stage_{worst}"], "portfolio_rate": port["stages"][worst],
                 "ratio_vs_portfolio": wr, "spend_inr": int(r["spend_inr"]), "spend_share": round(share, 4),
                 "registered": int(r["registered"]), "identified": int(r["identified"]), "visitors": int(r["visitors"])},
                {"ctr": "Refresh creative / targeting; CTR is an anonymous-event rate.",
                 "click_to_session": "Check link tracking and landing-page load; clicks are not reaching the page.",
                 "session_to_reg_start": "Simplify the landing page CTA and form entry.",
                 "lead_to_reg": "Add follow-up (nurture, ambassador call) for identified leads who have not registered.",
                 "show_up": "Add reminders, confirmations and group check-in incentives; audit audience fit."}[worst])

    # 3b) CTR decay (creative fatigue): last 14 days vs the campaign's first 14 days with impressions.
    # Same line as the deck's paid-social guardrail: change when CTR < 70% of launch weeks.
    if snap.phase == "pre_event" and len(snap.daily):
        d = snap.daily[snap.daily["impressions"] > 0]
        recent_start = (pd.Timestamp(snap.as_of) - pd.Timedelta(days=PACE_WINDOW_DAYS - 1)).strftime("%Y-%m-%d")
        for cid, g in d.groupby("campaign_id"):
            first = str(g["activity_date"].min())
            launch_end = (pd.Timestamp(first) + pd.Timedelta(days=PACE_WINDOW_DAYS - 1)).strftime("%Y-%m-%d")
            if recent_start <= launch_end:
                continue  # windows overlap: too early to compare
            la, re_ = g[g["activity_date"] <= launch_end], g[g["activity_date"] >= recent_start]
            if re_["impressions"].sum() < 5000 or la["impressions"].sum() <= 0:
                continue
            l_ctr = la["clicks"].sum() / la["impressions"].sum()
            r_ctr = re_["clicks"].sum() / re_["impressions"].sum()
            if l_ctr > 0 and r_ctr / l_ctr < 0.7:
                add("high" if r_ctr / l_ctr < 0.5 else "medium", "ctr_decay", cid,
                    f"{name(cid)} CTR fell to {r_ctr:.2%} in the last {PACE_WINDOW_DAYS} days from {l_ctr:.2%} "
                    f"in its first {PACE_WINDOW_DAYS} days ({r_ctr / l_ctr:.2f}x)",
                    {"launch_ctr": round(float(l_ctr), 4), "recent_ctr": round(float(r_ctr), 4),
                     "ratio": round(float(r_ctr / l_ctr), 2), "launch_window": f"{first} to {launch_end}",
                     "recent_window": f"{recent_start} to {snap.as_of}",
                     "recent_impressions": int(re_["impressions"].sum())},
                    "Creative fatigue: rotate creative or audience; hold spend at its floor until CTR recovers "
                    "(CTR is an anonymous-event rate).")

    # 4) cost outliers (CPR / marginal CPR / CPV)
    port_cpr = _inr(f["spend_inr"].sum(), f["registered"].sum())
    for cid, r in f.iterrows():
        cpr = _inr(r["spend_inr"], r["registered"])
        if cpr and port_cpr and cpr >= 1.5 * port_cpr:
            add("high" if cpr >= 2 * port_cpr else "medium", "cpr_outlier", cid,
                f"{name(cid)} CPR INR {cpr:.0f} is {cpr / port_cpr:.1f}x portfolio (INR {port_cpr:.0f})",
                {"spend_inr": int(r["spend_inr"]), "registered": int(r["registered"]), "cpr_inr": cpr,
                 "portfolio_cpr_inr": port_cpr, "ratio": round(cpr / port_cpr, 2)},
                "Cut or re-target; move budget to campaigns below portfolio CPR.")
        cum, marg = cpr, _py(r["mcpr"])
        if snap.phase == "pre_event" and cum and marg and marg >= 1.5 * cum and r["cost_base_spend"] > 0:
            add("medium", "rising_marginal_cost", cid,
                f"{name(cid)} marginal CPR INR {marg:.0f} is {marg / cum:.1f}x its cumulative CPR (saturation)",
                {"marginal_cpr_inr": marg, "cumulative_cpr_inr": cum, "window_days": PACE_WINDOW_DAYS,
                 "window_spend_inr": int(r["cost_base_spend"]), "window_regs": int(r["cost_base_regs"])},
                "Diminishing returns: cap daily spend and test a new audience/creative before adding budget.")
    if snap.phase != "pre_event":
        port_cpv = _inr(f["spend_inr"].sum(), f["visitors"].sum())
        for cid, r in f.iterrows():
            cpv = _inr(r["spend_inr"], r["visitors"])
            if cpv and port_cpv and cpv >= 1.5 * port_cpv:
                add("high", "cpv_outlier", cid, f"{name(cid)} cost per verified visitor INR {cpv:.0f} is "
                    f"{cpv / port_cpv:.1f}x the campaign portfolio (INR {port_cpv:.0f}, walk-ins excluded)",
                    {"spend_inr": int(r["spend_inr"]), "visitors": int(r["visitors"]), "cpv_inr": cpv,
                     "portfolio_cpv_inr": port_cpv, "ratio": round(cpv / port_cpv, 2),
                     "portfolio_basis": "campaign-attributed visitors only (walk-ins have no spend)"},
                    "Attendance is the goal: deprioritise this channel next edition unless show-up is fixed.")

    # 5) spend without registrations (window) and with no activity
    for cid, r in f.iterrows():
        if r["spend_window"] > 0 and r["regs_window"] == 0 and snap.phase == "pre_event":
            add("high" if r["spend_window"] >= THRESHOLDS["stop_min_spend_no_regs_inr"] else "medium",
                "spend_without_registrations", cid,
                f"{name(cid)} spent INR {int(r['spend_window']):,} in {PACE_WINDOW_DAYS} days with 0 new registrations",
                {"window_spend_inr": int(r["spend_window"]), "window_regs": 0, "window_end": snap.ref_date.isoformat()},
                "Pause spend until the tracking or offer is fixed.")
        if r["spend_inr"] > 0 and r["registered"] == 0:
            add("high", "spend_without_registrations", cid, f"{name(cid)} has spent INR {int(r['spend_inr']):,} and has no registrations",
                {"spend_inr": int(r["spend_inr"]), "registered": 0}, "Stop or fix tracking.")

    # 6) show-up / cancellations / waitlist
    port_cancel = ratio(f["cancelled"].sum(), f["registrations"].sum())
    for cid, r in f.iterrows():
        cr_ = ratio(r["cancelled"], r["registrations"])
        if cr_ is not None and port_cancel and r["cancelled"] >= 5 and cr_ >= 1.3 * port_cancel:
            add("medium", "high_cancellations", cid, f"{name(cid)} cancellation rate {cr_:.1%} vs portfolio {port_cancel:.1%}",
                {"cancelled": int(r["cancelled"]), "registrations": int(r["registrations"]), "cancel_rate": cr_,
                 "portfolio_cancel_rate": port_cancel},
                "Check message/offer mismatch; send a reconfirmation nudge to at-risk registrants.")
    if snap.phase != "pre_event":
        port_show = ratio(f["visitors"].sum(), f["registered"].sum())
        for cid, r in f.iterrows():
            su = ratio(r["visitors"], r["registered"])
            if su is not None and port_show and r["registered"] >= 20 and su <= port_show - 0.10:
                share = r["spend_inr"] / total_spend
                no_show = int(r["registered"] - r["visitors"])
                add("high" if share >= 0.15 else "medium", "low_show_up", cid,
                    f"{name(cid)} show-up {su:.0%} vs portfolio {port_show:.0%}: {no_show} registrants never attended",
                    {"registered": int(r["registered"]), "visitors": int(r["visitors"]), "show_up_rate": su,
                     "portfolio_show_up_rate": port_show, "no_shows": no_show, "spend_inr": int(r["spend_inr"]),
                     "spend_share": round(share, 4), "cpv_inr": _inr(r["spend_inr"], r["visitors"])},
                    "Registrations from this channel convert poorly to attendance: add reminders/confirmation and "
                    "judge it on cost per verified visitor, not CPR.")
    else:
        port_int = ratio(f["interested"].sum(), f["registrations"].sum())
        for cid, r in f.iterrows():
            ir = ratio(r["interested"], r["registrations"])
            if ir is not None and port_int and r["interested"] >= 10 and ir >= 1.5 * port_int:
                add("medium", "unconfirmed_backlog", cid,
                    f"{name(cid)}: {int(r['interested'])} registrations still only 'interested' ({ir:.0%} vs portfolio {port_int:.0%})",
                    {"interested": int(r["interested"]), "registrations": int(r["registrations"]),
                     "interested_share": ir, "portfolio_interested_share": port_int},
                    "Run a confirmation push (call/WhatsApp) for unconfirmed registrants; unconfirmed people show up less.")
    total_wait = int(f["waitlisted"].sum())
    if total_wait:
        add("medium" if snap.phase == "pre_event" else "low", "waitlist", None,
            f"{total_wait} registrations are waitlisted as of {snap.as_of}",
            {"waitlisted": total_wait, "by_campaign": {c: int(v) for c, v in f["waitlisted"].items() if v},
             "active_registrations": tot["active_registrations"]},
            "Waitlisted people are demand you already paid for: confirm capacity and convert them before buying new registrations."
            if snap.phase == "pre_event" else "Waitlist demand signals capacity, not marketing, was a constraint for some people.")

    # 7) opt-outs
    b = bound(snap.as_of)
    oo = _df(conn, "SELECT campaign_id, person_id, occurred_at FROM lead_interactions WHERE event_type='opted_out' "
                   "AND occurred_at <= ?", (b,))
    sent = _df(conn, "SELECT campaign_id, COUNT(DISTINCT person_id) n FROM lead_interactions "
                     "WHERE event_type='nurture_email_sent' AND occurred_at <= ? GROUP BY campaign_id", (b,))
    sent = sent.set_index("campaign_id")["n"] if len(sent) else pd.Series(dtype="int64")
    if len(oo):
        by = oo.groupby("campaign_id")["person_id"].nunique()
        port_rate = ratio(by.sum(), f["identified"].sum())
        end = snap.as_of_date
        last7 = oo[oo["occurred_at"].str[:10] > (end - timedelta(days=7)).isoformat()].groupby("campaign_id")["person_id"].nunique()
        prev7 = oo[(oo["occurred_at"].str[:10] > (end - timedelta(days=14)).isoformat())
                   & (oo["occurred_at"].str[:10] <= (end - timedelta(days=7)).isoformat())].groupby("campaign_id")["person_id"].nunique()
        for cid, n in by.items():
            ident = int(f.loc[cid, "identified"]) if cid in f.index else 0
            rate = ratio(n, ident)
            if rate is not None and port_rate and rate >= 1.5 * port_rate and n >= 10:
                add("high" if rate >= 2 * port_rate else "medium", "opt_out_rate", cid,
                    f"{name(cid)} opt-outs {int(n)} ({rate:.1%} of identified) vs portfolio {port_rate:.1%}",
                    {"opted_out_people": int(n), "identified": ident, "opt_out_rate": rate, "portfolio_opt_out_rate": port_rate,
                     "nurture_emails_sent_people": int(sent.get(cid, 0)), "opt_outs_last_7d": int(last7.get(cid, 0)),
                     "opt_outs_prev_7d": int(prev7.get(cid, 0))},
                    "Reduce contact frequency and tighten targeting; opt-outs shrink the reachable audience.")
            l7, p7 = int(last7.get(cid, 0)), int(prev7.get(cid, 0))
            if l7 >= 5 and l7 >= 2 * max(p7, 1):
                add("medium", "opt_out_spike", cid, f"{name(cid)} opt-outs spiked: {l7} in last 7 days vs {p7} before",
                    {"opt_outs_last_7d": l7, "opt_outs_prev_7d": p7}, "Pause the latest nurture send and review frequency.")

    # 8) negative spend credits
    neg = snap.daily[snap.daily["marketing_spend_inr"] < 0]
    if len(neg):
        add("low", "negative_spend_credits", None,
            f"{len(neg)} vendor credit rows net INR {int(neg['marketing_spend_inr'].sum()):,} off spend",
            {"rows": len(neg), "total_credit_inr": int(neg["marketing_spend_inr"].sum()),
             "by_campaign": {c: int(v) for c, v in neg.groupby("campaign_id")["marketing_spend_inr"].sum().items()},
             "activity_ids": list(neg["activity_id"])},
            "Spend is net of credits (posted on their date); gross spend is higher than net.")

    # 9) unattributed walk-ins
    if tot["walk_in_visitors"]:
        add("low" if tot["walk_in_visitors"] / max(tot["unique_external_visitors"], 1) < 0.1 else "medium",
            "unattributed_walk_ins", None,
            f"{tot['walk_in_visitors']} verified visitors ({tot['walk_in_visitors'] / tot['unique_external_visitors']:.1%}) "
            "had no registration and no campaign",
            {"walk_in_visitors": tot["walk_in_visitors"], "unique_external_visitors": tot["unique_external_visitors"],
             "registered_visitors": tot["registered_visitors"]},
            "Capture source at the gate (QR 'how did you hear about us') so walk-ins can be attributed next time.")

    # 10) data-quality traps that change numbers
    internal = _df(conn, "SELECT r.campaign_id, COUNT(*) n FROM registrations r JOIN people p USING(person_id) "
                         "WHERE p.person_type <> 'external' AND r.registered_at <= ? GROUP BY r.campaign_id", (b,))
    for _, r in internal.iterrows():
        add("low", "non_external_registrations", r["campaign_id"],
            f"{int(r['n'])} registrations under {name(r['campaign_id'])} belong to internal/staff/test people (excluded)",
            {"excluded_registrations": int(r["n"])}, "Exclude internal sign-ups from campaign CPR (already done here).")

    # 11) app status conflicts: spend entered after a campaign was paused/stopped in the app
    for cid, c in camps.iterrows():
        st = c.get("status")
        if st in ("paused", "stopped") and c.get("updated_at"):
            late = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(d.marketing_spend_inr),0) FROM audit_log a JOIN campaign_daily d "
                "ON d.activity_id = a.entity_id WHERE a.entity='campaign_daily' AND a.action='create' "
                "AND d.campaign_id=? AND a.at > ? AND d.activity_date <= ? AND d.marketing_spend_inr > 0",
                (cid, c["updated_at"], snap.as_of)).fetchone()
            if late[0]:
                add("medium", "status_spend_conflict", cid,
                    f"{name(cid)} is '{st}' but INR {late[1]:,} of spend was logged after the status change",
                    {"status": st, "status_changed_at": c["updated_at"], "rows_logged_after": late[0],
                     "spend_logged_after_inr": late[1]}, "Confirm the pause with the vendor/owner.")

    sev_rank = {"high": 0, "medium": 1, "low": 2}
    out.sort(key=lambda x: (sev_rank[x["severity"]], -(x["evidence"].get("spend_inr") or x["evidence"].get("spend_share") or 0)))
    return _clean(out)


# ---------------------------------------------------------------------------------------------
# Budget reallocation
# ---------------------------------------------------------------------------------------------
def budget_reallocation(conn: sqlite3.Connection, as_of: str | None = None, total_budget_inr: int | None = None) -> dict:
    """Propose how to spend the remaining budget to maximise expected verified visitors.

    pool = (total_budget_inr or targets.marketing_budget_inr in effect) - spend to date.
    Pre-event the horizon is the days left until the event; each eligible campaign's baseline is its
    last-14-day spend share of the pool ("before" = keep today's mix). Post-event there is no horizon,
    so the same logic is run as a next-edition what-if on the full budget with cumulative costs.
    Response curve (diminishing returns): regs_i(x) = R0_i * (x / S_i)^alpha, alpha = 0.7, where S_i is
    the baseline spend and R0_i = S_i / unit_cost_i (marginal CPR). Visitors = regs x expected show-up.
    Greedy allocation in 1% steps to the campaign with the highest marginal visitors per rupee, capped at
    2.5x baseline. Stopped/paused campaigns and campaigns without registrations get nothing.
    """
    snap = snapshot(conn, as_of)
    tot = _totals(snap)
    tg = _targets_from(conn, snap.as_of)
    f, port = _scorecard(snap)
    camps = snap.campaigns.set_index("campaign_id")
    post = snap.phase != "pre_event"
    budget = int(total_budget_inr) if total_budget_inr is not None else tg.get("marketing_budget_inr")
    if budget is None:
        raise ValueError("no budget: pass total_budget_inr or add a target version")
    remaining = budget - tot["spend_inr"]
    days_left = max((snap.event_start - snap.as_of_date).days, 0)
    assumptions = [
        f"Diminishing returns: registrations scale with spend^{RESPONSE_ALPHA} (doubling spend gives "
        f"{2 ** RESPONSE_ALPHA:.2f}x registrations).",
        f"No campaign can absorb more than {MAX_SCALE_VS_BASELINE}x its baseline spend (audience saturation).",
        "Unit cost = " + ("cumulative CPR (event is over: next-edition what-if)." if post else
                         f"marginal CPR over the last {PACE_WINDOW_DAYS} days to {snap.ref_date}."),
        ("Expected show-up = actual verified show-up per campaign." if post else
         f"Expected show-up = ASSUMED_SHOW_UP {ASSUMED_SHOW_UP:.0%} x campaign active share / portfolio active share (assumption)."),
        "Stopped or paused campaigns, and campaigns whose verdict is 'stop', receive no new budget; money that "
        "no eligible campaign can absorb under the cap stays unallocated (reserve).",
    ]
    if post:
        pool = budget
        mode = "next_edition_what_if"
        base_spend = f["spend_inr"].clip(lower=0).astype(float)
        assumptions.insert(0, f"Event is over: allocating the full budget INR {pool:,} across campaigns as a "
                              "next-edition what-if, using this edition's costs.")
    else:
        pool = max(remaining, 0)
        mode = "remaining_budget"
        base_spend = f["spend_window"].clip(lower=0).astype(float)
        assumptions.insert(0, f"Remaining budget INR {pool:,} = budget INR {budget:,} - spend to date "
                              f"INR {tot['spend_inr']:,}, to be spent over {days_left} days to the event.")
    eligible = []
    excluded = []
    verdicts = _verdicts(snap)
    for cid, r in f.iterrows():
        st = camps.loc[cid, "status"] if cid in camps.index else "active"
        uc, su = _py(r["mcpr"]), _py(r["exp_show_up"])
        if st in ("stopped", "paused"):
            excluded.append({"campaign_id": cid, "reason": f"status '{st}'"})
        elif verdicts.get(cid) == "stop":
            # the decision engine already says stop: the simulator must not hand it new money
            excluded.append({"campaign_id": cid, "reason": "verdict 'stop' (see recommendations)"})
        elif uc is None or uc <= 0 or not su:
            excluded.append({"campaign_id": cid, "reason": "no registrations (or no spend) in the cost window: no cost evidence"})
        elif base_spend[cid] <= 0:
            excluded.append({"campaign_id": cid, "reason": "no baseline spend"})
        else:
            eligible.append(cid)
    rows = []
    if not eligible or pool <= 0:
        return {"as_of": snap.as_of, "mode": mode, "budget_inr": budget, "spent_inr": tot["spend_inr"],
                "pool_inr": pool, "days_left": days_left, "allocations": [], "excluded": excluded,
                "before": {"registrations": 0, "visitors": 0}, "after": {"registrations": 0, "visitors": 0},
                "assumptions": assumptions + (["Nothing to allocate: remaining budget is zero or negative."] if pool <= 0 else []),
                "attribution": "registration"}
    bs = base_spend[eligible]
    baseline = (bs / bs.sum() * pool).to_dict()      # "before": today's mix scaled to the pool
    unit = {c: float(f.loc[c, "mcpr"]) for c in eligible}
    show = {c: float(f.loc[c, "exp_show_up"]) for c in eligible}

    def regs(c: str, x: float) -> float:
        S = baseline[c]
        return 0.0 if x <= 0 else (S / unit[c]) * (x / S) ** RESPONSE_ALPHA

    def marginal_vis(c: str, x: float, step: float) -> float:
        return (regs(c, x + step) - regs(c, x)) * show[c] / step

    alloc = {c: 0.0 for c in eligible}
    steps = 100
    step = pool / steps
    for _ in range(steps):
        best, best_v = None, -1.0
        for c in eligible:
            if alloc[c] + step > MAX_SCALE_VS_BASELINE * baseline[c] + 1e-9:
                continue
            v = marginal_vis(c, alloc[c], step)
            if v > best_v:
                best, best_v = c, v
        if best is None:
            break
        alloc[best] += step
    unallocated = pool - sum(alloc.values())
    for c in eligible + [e["campaign_id"] for e in excluded]:
        b0 = baseline.get(c, 0.0)
        a1 = alloc.get(c, 0.0)
        r0, r1 = (regs(c, b0), regs(c, a1)) if c in eligible else (0.0, 0.0)
        rows.append({
            "campaign_id": c, "campaign_name": camps.loc[c, "campaign_name"] if c in camps.index else c,
            "status": camps.loc[c, "status"] if c in camps.index else None,
            "unit_cost_cpr_inr": unit.get(c), "expected_show_up": show.get(c),
            "cost_per_expected_visitor_inr": round(unit[c] / show[c], 2) if c in eligible else None,
            "before_inr": round(b0), "after_inr": round(a1), "change_inr": round(a1 - b0),
            "before_registrations": round(r0, 1), "after_registrations": round(r1, 1),
            "before_visitors": round(r0 * show.get(c, 0), 1), "after_visitors": round(r1 * show.get(c, 0), 1),
            "marginal_cost_per_visitor_after_inr": (round(1 / marginal_vis(c, a1, step), 2)
                                                    if c in eligible and a1 > 0 else None),
        })
    rows.sort(key=lambda x: -(x["change_inr"]))
    before_r = sum(r["before_registrations"] for r in rows)
    after_r = sum(r["after_registrations"] for r in rows)
    before_v = sum(r["before_visitors"] for r in rows)
    after_v = sum(r["after_visitors"] for r in rows)
    return _clean({
        "as_of": snap.as_of, "phase": snap.phase, "mode": mode, "budget_inr": budget,
        "spent_inr": tot["spend_inr"], "pool_inr": pool, "days_left": days_left,
        "allocations": rows, "excluded": excluded, "unallocated_inr": round(unallocated),
        "before": {"label": "today's spend mix scaled to the pool", "registrations": round(before_r),
                   "visitors": round(before_v)},
        "after": {"label": "greedy marginal cost-per-visitor allocation", "registrations": round(after_r),
                  "visitors": round(after_v)},
        "delta": {"registrations": round(after_r - before_r), "visitors": round(after_v - before_v)},
        "assumptions": assumptions, "assumed": True, "attribution": "registration",
        "parameters": {"alpha": RESPONSE_ALPHA, "max_scale_vs_baseline": MAX_SCALE_VS_BASELINE,
                       "assumed_show_up": ASSUMED_SHOW_UP, "window_days": PACE_WINDOW_DAYS},
    })


# ---------------------------------------------------------------------------------------------
# Data quality
# ---------------------------------------------------------------------------------------------
def data_quality(conn: sqlite3.Connection) -> dict:
    """ETL report plus consistency checks on the loaded source data (not as-of filtered)."""
    q = lambda sql, p=(): conn.execute(sql, p).fetchone()[0]  # noqa: E731
    etl = [dict(r) for r in conn.execute("SELECT * FROM etl_report")]
    checks: list[dict] = []

    def chk(name: str, value: Any, note: str, severity: str = "info"):
        checks.append({"check": name, "value": _py(value), "severity": severity if value else "ok", "note": note})

    chk("registrations_unknown_person", q("SELECT COUNT(*) FROM registrations r LEFT JOIN people p USING(person_id) WHERE p.person_id IS NULL"),
        "registrations whose person_id is not in people", "warning")
    chk("history_unknown_registration", q("SELECT COUNT(*) FROM registration_history h LEFT JOIN registrations r USING(registration_id) WHERE r.registration_id IS NULL"),
        "history rows whose registration_id is not in registrations", "warning")
    chk("registrations_without_history", q("SELECT COUNT(*) FROM registrations r WHERE NOT EXISTS (SELECT 1 FROM registration_history h WHERE h.registration_id=r.registration_id)"),
        "registrations with no status version (status 'unknown')", "warning")
    chk("history_before_registration", q("SELECT COUNT(*) FROM registration_history h JOIN registrations r USING(registration_id) WHERE h.effective_at < r.registered_at"),
        "status versions dated before the registration", "warning")
    chk("registered_before_first_seen", q("SELECT COUNT(*) FROM registrations r JOIN people p USING(person_id) WHERE r.registered_at < p.first_seen_at"),
        "registrations earlier than the person's first_seen_at", "warning")
    chk("people_multiple_registrations", q("SELECT COUNT(*) FROM (SELECT person_id FROM registrations GROUP BY person_id HAVING COUNT(*)>1)"),
        "people with more than one registration (counted once as people)", "info")
    chk("checkins_unknown_person", q("SELECT COUNT(*) FROM checkins c LEFT JOIN people p USING(person_id) WHERE p.person_id IS NULL"),
        "check-ins whose person_id is not in people", "warning")
    chk("checkins_campaign_mismatch", q("SELECT COUNT(*) FROM checkins c JOIN registrations r USING(registration_id) WHERE c.campaign_id IS NOT NULL AND c.campaign_id <> r.campaign_id"),
        "check-ins whose campaign differs from the registration's campaign", "warning")
    chk("daily_unknown_campaign", q("SELECT COUNT(*) FROM campaign_daily d LEFT JOIN campaigns c USING(campaign_id) WHERE c.campaign_id IS NULL"),
        "daily rows for campaign_ids not in campaigns", "warning")
    chk("negative_spend_rows", q("SELECT COUNT(*) FROM campaign_daily WHERE marketing_spend_inr < 0"),
        "vendor credits (netted on their posting date)")
    chk("ledger_adjustment_rows", q("SELECT COUNT(*) FROM campaign_daily WHERE platform='marketing ledger adjustment'"),
        "spend-only adjustment rows with zero activity")
    chk("spend_after_event_inr", q("SELECT COALESCE(SUM(marketing_spend_inr),0) FROM campaign_daily d, event e WHERE d.activity_date > substr(e.event_ends_at,1,10)"),
        "net spend posted after the event ended (credits/adjustments)")
    chk("non_external_registrations", q("SELECT COUNT(*) FROM registrations r JOIN people p USING(person_id) WHERE p.person_type<>'external'"),
        "registrations by internal/staff/test people (excluded from KPIs)")
    chk("non_external_checkins", q("SELECT COUNT(*) FROM checkins c JOIN people p USING(person_id) WHERE p.person_type<>'external'"),
        "check-ins by internal/staff/test people (excluded)")
    chk("checkins_not_verified_admission", q("SELECT COUNT(*) FROM checkins WHERE NOT (result='admitted' AND verification='verified')"),
        "denied/pending/unverified check-ins (not attendance)")
    chk("repeat_admissions", q("SELECT COUNT(*) - COUNT(DISTINCT person_id) FROM checkins c JOIN people p USING(person_id) WHERE p.person_type='external' AND result='admitted' AND verification='verified'"),
        "extra verified admissions by people already admitted (re-entry, day 2, manual+scanner overlap)")
    chk("manual_checkins", q("SELECT COUNT(*) FROM checkins WHERE source='manual'"), "manual admission records (may overlap scanner records)")
    chk("unattributed_checkins", q("SELECT COUNT(*) FROM checkins WHERE campaign_id IS NULL"),
        "check-ins without a campaign (walk-in / event access)")
    chk("walk_in_people", q("SELECT COUNT(*) FROM people WHERE person_type='external' AND first_campaign_id IS NULL"),
        "external people with no campaign (walk-ins)")
    chk("duplicate_person_names", q("SELECT COUNT(*) FROM (SELECT person_name FROM people GROUP BY person_name HAVING COUNT(DISTINCT person_id)>1)"),
        "names shared by different person_ids (names are labels, ids are identity)")
    by_type = {r[0]: r[1] for r in conn.execute("SELECT person_type, COUNT(*) FROM people GROUP BY 1")}
    ev = _event(conn)
    meta = {r[0]: r[1] for r in conn.execute("SELECT key, value FROM app_meta")}
    return {"etl_report": etl, "checks": checks, "people_by_type": by_type,
            "source_file": meta.get("source_file"), "loaded_at": meta.get("loaded_at"),
            "coverage": {"history_start": ev["history_start"], "history_end": ev["history_end"],
                         "daily_min": q("SELECT MIN(activity_date) FROM campaign_daily"),
                         "daily_max": q("SELECT MAX(activity_date) FROM campaign_daily")}}
