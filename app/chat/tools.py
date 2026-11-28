"""Tools the copilot can call. Every tool reads live from the app DB, so data edits show up immediately.

Analytics tools wrap `app.metrics` (the same functions the dashboard uses, so the copilot and the
dashboard can never disagree). `run_sql` is a guarded read-only escape hatch for questions the
metric functions do not cover. `calculate` is the only place arithmetic happens. `propose_action`
never writes: it validates and returns a proposal that the user must confirm in the UI.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from app.chat import calc, sqlguard
from app.chat.grounding import NumberPool

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ATTRIBUTIONS = ("registration", "first_touch")
TIMESERIES_METRICS = (
    "impressions", "clicks", "reported_reach", "landing_page_sessions", "registration_starts", "spend",
    "identified", "registrations", "visitors", "confirmed",
)
CAMPAIGN_STATUSES = ("planned", "active", "paused", "stopped")
TASK_STATUSES = ("todo", "in_progress", "done", "blocked")
TASK_PRIORITIES = ("P0", "P1", "P2")
ACTION_TYPES = ("create_task", "update_campaign", "add_note")


class ToolError(ValueError):
    pass


@dataclass
class ToolContext:
    conn: sqlite3.Connection
    db_path: str
    as_of: str
    pool: NumberPool = field(default_factory=NumberPool)
    proposals: list[dict] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)
    last_user: str = ""  # the user's message this turn (gates unrequested campaign changes)


# ------------------------------------------------------------------ helpers
def _metrics():
    try:
        from app import metrics  # noqa: WPS433 (runtime import: backend may be reloaded)
    except Exception as e:  # pragma: no cover - only while backend is missing
        raise ToolError(f"analytics module unavailable ({e}); use run_sql instead") from None
    return metrics


def _call_metric(name: str, *args, **kwargs):
    fn = getattr(_metrics(), name, None)
    if fn is None:
        raise ToolError(f"metric function {name} is not implemented yet; use run_sql instead")
    return fn(*args, **kwargs)


def _as_of(ctx: ToolContext, args: dict) -> str:
    a = args.get("as_of") or ctx.as_of
    if not isinstance(a, str) or not DATE_RE.match(a):
        raise ToolError(f"as_of must be YYYY-MM-DD, got {a!r}")
    try:
        dt.date.fromisoformat(a)
    except ValueError:
        raise ToolError(f"invalid date {a!r}") from None
    return a


def _attr(args: dict) -> str:
    a = args.get("attribution") or "registration"
    if a not in ATTRIBUTIONS:
        raise ToolError(f"attribution must be one of {ATTRIBUTIONS}")
    return a


def _clean(obj, nd: int = 4):
    """Round floats so tool outputs stay compact (and the model copies sensible precision)."""
    if isinstance(obj, float):
        if obj != obj or obj in (float("inf"), float("-inf")):
            return None
        return round(obj, nd)
    if isinstance(obj, dict):
        return {k: _clean(v, nd) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v, nd) for v in obj]
    return obj


def _rows(conn, sql, params=()):
    cur = conn.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def campaign_ids(conn) -> dict[str, str]:
    return {r["campaign_id"]: r["campaign_name"] for r in _rows(conn, "SELECT campaign_id, campaign_name FROM campaigns")}


def _resolve_campaign(conn, cid) -> str | None:
    """Accept a campaign id or (case-insensitive) name; return the id."""
    if cid in (None, "", "all"):
        return None
    ids = campaign_ids(conn)
    if cid in ids:
        return cid
    s = str(cid).strip().lower()
    for k, v in ids.items():
        if s in (k.lower(), (v or "").lower()):
            return k
    matches = [k for k, v in ids.items() if s in (v or "").lower()]
    if len(matches) == 1:
        return matches[0]
    raise ToolError(f"unknown campaign {cid!r}; known: " + ", ".join(f"{k}={v}" for k, v in ids.items()))


# ------------------------------------------------------------------ analytics tools
def _fix_boundary(stages):
    """Blank the events->people 'conversion' (people / anonymous form starts is not a conversion rate)."""
    prev_kind = None
    for s in stages or []:
        if isinstance(s, dict):
            if prev_kind == "anonymous_events" and s.get("kind") == "people":
                s["conversion_from_prev"] = None
                s["boundary_note"] = "not a conversion rate: previous stage counts anonymous events, this one people"
            prev_kind = s.get("kind")
    return stages


def t_overview(ctx, args):
    ov = _call_metric("overview", ctx.conn, as_of=_as_of(ctx, args))
    if isinstance(ov, dict):
        _fix_boundary(ov.get("funnel"))
    return ov


def t_targets(ctx, args):
    return _call_metric("targets_at", ctx.conn, as_of=_as_of(ctx, args))


def t_funnel(ctx, args):
    f = _call_metric(
        "funnel", ctx.conn, as_of=_as_of(ctx, args),
        campaign_id=_resolve_campaign(ctx.conn, args.get("campaign_id")), attribution=_attr(args),
    )
    if isinstance(f, dict):
        _fix_boundary(f.get("stages"))
    return f


def t_campaign_table(ctx, args):
    rows = _call_metric("campaign_table", ctx.conn, as_of=_as_of(ctx, args), attribution=_attr(args))
    cid = _resolve_campaign(ctx.conn, args.get("campaign_id"))
    if cid:
        rows = [r for r in rows if r.get("campaign_id") == cid]
    fields = args.get("fields")
    if fields:
        keep = set(fields) | {"campaign_id", "campaign_name", "attribution"}
        rows = [{k: v for k, v in r.items() if k in keep} for r in rows]
    return rows


def t_timeseries(ctx, args):
    metric = args.get("metric")
    if metric not in TIMESERIES_METRICS:
        raise ToolError(f"metric must be one of {TIMESERIES_METRICS}")
    as_of = _as_of(ctx, args)
    pts = _call_metric(
        "timeseries", ctx.conn, metric, as_of=as_of,
        campaign_id=_resolve_campaign(ctx.conn, args.get("campaign_id")), cumulative=bool(args.get("cumulative")),
    )
    start, end = args.get("start"), args.get("end")
    if start:
        pts = [p for p in pts if str(p.get("date"))[:10] >= start]
    if end:
        pts = [p for p in pts if str(p.get("date"))[:10] <= end]
    gran = args.get("granularity", "day")
    if gran in ("week", "month") and not args.get("cumulative"):
        buckets: dict[str, float] = {}
        for p in pts:
            d = dt.date.fromisoformat(str(p["date"])[:10])
            key = (d - dt.timedelta(days=d.weekday())).isoformat() if gran == "week" else d.strftime("%Y-%m")
            buckets[key] = buckets.get(key, 0) + (p.get("value") or 0)
        label = "week_starting" if gran == "week" else "month"
        pts = [{label: k, "value": v} for k, v in sorted(buckets.items())]
    total = None
    if not args.get("cumulative"):
        total = sum((p.get("value") or 0) for p in pts)
    out = {"metric": metric, "as_of": as_of, "campaign_id": args.get("campaign_id"), "points": pts}
    if total is not None:
        out["sum_of_points"] = total
    if metric == "visitors":
        out["note"] = ("value = NEW unique verified external visitors on that date (first verified admission), so points sum "
                       "to unique visitors. People who attended ON a given day (incl. repeat visitors) = COUNT(DISTINCT person_id) "
                       "from v_verified_visits grouped by ist_date via run_sql.")
    if metric in ("registrations", "identified"):
        out["note"] = "value = new distinct external people on that date (first registration / first seen)."
    if metric in ("impressions", "clicks", "reported_reach", "landing_page_sessions", "registration_starts"):
        out["kind"] = "anonymous_events (not people; never sum reach as unique people)"
    return out


def t_diagnostics(ctx, args):
    return _call_metric("diagnostics", ctx.conn, as_of=_as_of(ctx, args))


def t_recommendations(ctx, args):
    return _call_metric("recommendations", ctx.conn, as_of=_as_of(ctx, args))


def t_budget(ctx, args):
    tb = args.get("total_budget_inr")
    if tb is not None:
        try:
            tb = int(round(float(tb)))
        except (TypeError, ValueError):
            raise ToolError("total_budget_inr must be a number") from None
    return _call_metric("budget_reallocation", ctx.conn, as_of=_as_of(ctx, args), total_budget_inr=tb)


def t_data_quality(ctx, args):
    return _call_metric("data_quality", ctx.conn)


# ------------------------------------------------------------------ app-data tools
def t_campaigns_info(ctx, args):
    rows = _rows(ctx.conn, "SELECT * FROM campaigns ORDER BY campaign_id")
    cid = _resolve_campaign(ctx.conn, args.get("campaign_id"))
    if cid:
        rows = [r for r in rows if r["campaign_id"] == cid]
    return rows


def t_list_tasks(ctx, args):
    sql = "SELECT * FROM tasks WHERE 1=1"
    params: list[Any] = []
    if args.get("status") == "open":
        sql += " AND status <> 'done'"
    elif args.get("status"):
        sql += " AND status = ?"
        params.append(args["status"])
    cid = _resolve_campaign(ctx.conn, args.get("campaign_id")) if args.get("campaign_id") else None
    if cid:
        sql += " AND campaign_id = ?"
        params.append(cid)
    if args.get("owner_name"):
        sql += " AND lower(owner_name) LIKE ?"
        params.append(f"%{str(args['owner_name']).lower()}%")
    sql += " ORDER BY CASE priority WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 ELSE 2 END, due_date LIMIT 100"
    try:
        rows = _rows(ctx.conn, sql, params)
    except sqlite3.OperationalError as e:
        raise ToolError(f"tasks table unavailable: {e}") from None
    today = dt.date.today().isoformat()
    for r in rows:
        r["overdue"] = bool(r.get("due_date") and r.get("status") != "done" and str(r["due_date"]) < today)
    return {"today": today, "count": len(rows), "tasks": rows}


SCHEMA_NOTES = {
    "event": "One row. history_start/history_end = data coverage; event_starts_at/event_ends_at = festival (12-13 Apr 2025).",
    "targets": "Versioned: use the latest row with effective_at <= as_of end-of-day (+05:30).",
    "campaigns": "7 source campaigns plus app-owned columns status, planned_budget_inr (app assumption), notes, updated_at.",
    "campaign_daily": "Daily marketing per campaign. impressions/clicks/reported_reach/landing_page_sessions/registration_starts are ANONYMOUS EVENTS, not people. marketing_spend_inr is net (negatives are vendor credits). Filter activity_date <= as_of.",
    "people": "Identified people. Only person_type='external' counts toward goals. first_seen_at <= as_of. first_campaign_id = first-touch attribution (empty = walk-in/event access).",
    "lead_interactions": "Identified engagement events per person (page_visit, brochure_download, registration_start, nurture_email_*, opted_out...). Filter occurred_at <= as_of.",
    "registrations": "One row per registration; campaign_id = recorded acquisition source (default attribution). Filter registered_at <= as_of.",
    "registration_history": "Versioned status per registration_id; use the latest version with effective_at <= as_of. status in interested|confirmed|cancelled|waitlisted.",
    "checkins": "Admission observations (occurred_at is IST text). A verified visitor needs result='admitted' AND verification='verified' AND an external person. Several rows can belong to one person (count DISTINCT person_id). Empty campaign_id = unattributed walk-in.",
    "tasks": "App-owned action items (title, campaign_id, owner_name, due_date, status, priority, source manual|copilot).",
    "audit_log": "App-owned write log (actor user|copilot|system).",
    "etl_report": "Rows in/out and duplicates dropped per source table during import.",
}


SQL_RULES = (
    "Timestamps are ISO text in IST with +05:30 (e.g. 2025-04-12T18:05:00+05:30); as_of D means ts <= 'DT23:59:59+05:30'; "
    "date columns (activity_date) compare <= 'D'. NEVER apply date()/strftime()/datetime() to timestamps: SQLite converts "
    "+05:30 to UTC and shifts hours/dates. Use substr(ts,1,10) for the IST date and substr(ts,12,2) for the IST hour. "
    "Count people with COUNT(DISTINCT person_id); join people to keep person_type='external'. Never join campaign_daily "
    "to registrations/people row-by-row (fan-out): aggregate each side per campaign first, then join. Latest status: "
    "ROW_NUMBER() OVER (PARTITION BY registration_id ORDER BY effective_at DESC) on registration_history filtered to as_of."
)


def compact_schema(conn) -> str:
    """One line per table: name(col, col, ...) - used in the system prompt so run_sql never guesses columns."""
    lines = []
    for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name <> 'app_meta' ORDER BY name"):
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info('{t}')")]
        lines.append(f"- {t}({', '.join(cols)})")
    vals = []
    for t, c in ENUM_COLUMNS:
        try:
            vs = [r[0] for r in conn.execute(f"SELECT DISTINCT {c} FROM {t} WHERE {c} IS NOT NULL ORDER BY 1 LIMIT 15")]
        except sqlite3.Error:
            continue
        if vs:
            vals.append(f"{t}.{c}: {'|'.join(map(str, vs))}")
    lines.append("- values: " + "; ".join(vals))
    lines.append("- helper views (read-only, temp): " + sqlguard.HELPER_VIEWS_DOC)
    return "\n".join(lines)


ENUM_COLUMNS = [
    ("people", "person_type"), ("people", "first_touch_source"), ("lead_interactions", "event_type"),
    ("registration_history", "status"), ("checkins", "result"), ("checkins", "verification"), ("checkins", "source"),
    ("campaign_daily", "platform"), ("campaigns", "status"), ("tasks", "status"),
]


def t_schema(ctx, args):
    tables = [r["name"] for r in _rows(ctx.conn, "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    want = args.get("table")
    out = {}
    for t in tables:
        if want and t != want:
            continue
        cols = [f"{c['name']} {c['type']}".strip() for c in _rows(ctx.conn, f"PRAGMA table_info('{t}')")]
        n = ctx.conn.execute(f"SELECT count(*) FROM '{t}'").fetchone()[0]
        out[t] = {"columns": cols, "rows": n, "notes": SCHEMA_NOTES.get(t, "")}
    out["_time_rules"] = SQL_RULES
    return out


def t_run_sql(ctx, args):
    q = args.get("query") or args.get("sql")
    try:
        res = sqlguard.run_readonly(ctx.db_path, q)
    except sqlguard.SQLGuardError as e:
        raise ToolError(str(e)) from None
    res["note"] = "Read-only result. You are responsible for applying as_of filters and the metric definitions."
    return res


CALC_CONSTANTS = {12, 14, 24, 28, 30, 31, 52, 60, 100, 1000, 100000, 10000000, 365}
_CALC_NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")


def ungrounded_inputs(expr: str, pool: NumberPool) -> list[str]:
    """Numeric literals in a calculate expression that do not come from any earlier tool output or the user."""
    from app.chat.grounding import Mention

    bad = []
    for m in _CALC_NUM.finditer(str(expr)):
        lit = m.group(0)
        v = float(lit)
        if v <= 10 or v in CALC_CONSTANTS:
            continue
        dec = len(lit.split(".")[1]) if "." in lit else 0
        if not pool.matches(Mention(raw=lit, value=v, tol=0.5 * 10 ** (-dec))):
            bad.append(lit)
    return bad


def t_calculate(ctx, args):
    exprs = args.get("expressions")
    if exprs is None and args.get("expression") is not None:
        exprs = {"result": args["expression"]}
    if isinstance(exprs, list):
        exprs = {f"e{i + 1}": e for i, e in enumerate(exprs)}
    if not isinstance(exprs, dict) or not exprs:
        raise ToolError("pass expressions as {label: expression}")
    out = {}
    for label, e in list(exprs.items())[:20]:
        try:
            v = calc.calculate(str(e))
            if isinstance(v, float):
                v = round(v, 6)
            out[label] = {"expression": e, "value": v}
            bad = ungrounded_inputs(str(e), ctx.pool)
            if bad:
                out[label]["ungrounded_inputs"] = bad
                out[label]["warning"] = (
                    "these inputs are not in any tool result: " + ", ".join(bad)
                    + ". Fetch them with a tool first; this result will not count as grounded."
                )
        except calc.CalcError as err:
            out[label] = {"expression": e, "error": str(err)}
    return out


# ------------------------------------------------------------------ strategy what-if (Plan 2027)
PLAN_NUM_PARAMS = (
    "budget_inr", "city_cost_index", "crew_budget_inr", "ambassador_budget_inr", "after_hours_budget_inr",
    "referral_reward_inr", "referral_platform_inr", "confirm_engine_inr", "paid_social_inr", "creators_inr", "organic_inr",
    "knee_mult", "marginal_cost_mult", "referral_k", "show_uplift", "crew_show", "crew_threshold", "crew_size",
    "amb_show", "pro_id_to_reg", "pro_show", "walkin_mult", "show_cap",
    "venue_concurrent", "turnover_per_day", "event_days", "scanner_lane_per_hour",
)


def t_plan_scenario(ctx, args):
    """Rerun the Bengaluru 2027 strategy model with changed assumptions; deltas vs the slide plan."""
    from app import plan_model

    params = {k: args[k] for k in PLAN_NUM_PARAMS if args.get(k) is not None}
    off = args.get("ideas_off")
    if off:
        params["ideas_off"] = [off] if isinstance(off, str) else list(off)
    try:
        return plan_model.scenario_delta(params)
    except plan_model.PlanParamError as e:
        raise ToolError(str(e)) from None


# ------------------------------------------------------------------ actions (proposal only)
def validate_action(conn, atype: str, payload: dict) -> dict:
    """Validate and normalise an action payload. Shared by propose_action and /api/chat/confirm."""
    if atype not in ACTION_TYPES:
        raise ToolError(f"type must be one of {ACTION_TYPES}")
    if not isinstance(payload, dict):
        raise ToolError("payload must be an object")
    p = dict(payload)
    if atype == "create_task":
        title = str(p.get("title") or "").strip()
        if not title:
            raise ToolError("create_task needs a title")
        out = {"title": title[:200], "description": str(p.get("description") or "")[:2000]}
        out["campaign_id"] = _resolve_campaign(conn, p.get("campaign_id")) if p.get("campaign_id") else None
        owner = p.get("owner_name")
        if not owner and out["campaign_id"]:
            r = conn.execute("SELECT owner_name FROM campaigns WHERE campaign_id=?", (out["campaign_id"],)).fetchone()
            owner = r[0] if r else None
        out["owner_name"] = owner or None
        due = p.get("due_date")
        if due:
            if not DATE_RE.match(str(due)):
                raise ToolError("due_date must be YYYY-MM-DD")
            out["due_date"] = str(due)
        else:
            out["due_date"] = None
        pr = p.get("priority") or "P1"
        if pr not in TASK_PRIORITIES:
            raise ToolError(f"priority must be one of {TASK_PRIORITIES}")
        out["priority"] = pr
        st = p.get("status") or "todo"
        if st not in TASK_STATUSES:
            raise ToolError(f"status must be one of {TASK_STATUSES}")
        out["status"] = st
        out["linked_insight"] = (str(p.get("linked_insight"))[:1000] if p.get("linked_insight") else None)
        return out
    cid = _resolve_campaign(conn, p.get("campaign_id"))
    if not cid:
        raise ToolError(f"{atype} needs campaign_id")
    if atype == "update_campaign":
        out = {"campaign_id": cid}
        if "status" in p and p["status"] is not None:
            if p["status"] not in CAMPAIGN_STATUSES:
                raise ToolError(f"status must be one of {CAMPAIGN_STATUSES}")
            out["status"] = p["status"]
        if "planned_budget_inr" in p and p["planned_budget_inr"] is not None:
            try:
                b = int(round(float(p["planned_budget_inr"])))
            except (TypeError, ValueError):
                raise ToolError("planned_budget_inr must be a number") from None
            if b < 0:
                raise ToolError("planned_budget_inr must be >= 0")
            out["planned_budget_inr"] = b
        if p.get("notes"):
            out["notes"] = str(p["notes"])[:2000]
        if len(out) == 1:
            raise ToolError("update_campaign needs at least one of status, planned_budget_inr, notes")
        return out
    note = str(p.get("note") or p.get("notes") or p.get("text") or "").strip()
    if not note:
        raise ToolError("add_note needs note text")
    return {"campaign_id": cid, "note": note[:2000]}


def describe_action(conn, atype: str, p: dict) -> str:
    names = campaign_ids(conn)
    cname = names.get(p.get("campaign_id"), p.get("campaign_id"))
    if atype == "create_task":
        bits = [f"Create {p['priority']} task \"{p['title']}\""]
        if p.get("campaign_id"):
            bits.append(f"for {cname} ({p['campaign_id']})")
        if p.get("owner_name"):
            bits.append(f"owner {p['owner_name']}")
        if p.get("due_date"):
            bits.append(f"due {p['due_date']}")
        return ", ".join(bits)
    if atype == "update_campaign":
        ch = []
        if "status" in p:
            ch.append(f"status -> {p['status']}")
        if "planned_budget_inr" in p:
            ch.append(f"planned budget -> INR {p['planned_budget_inr']:,}")
        if "notes" in p:
            ch.append("replace notes")
        return f"Update {cname} ({p['campaign_id']}): " + "; ".join(ch)
    return f"Add note to {cname} ({p['campaign_id']}): \"{p['note'][:80]}\""


# a campaign change (pause/stop/budget) may only be proposed when the user asked for an action or a decision
_DECISION_RE = re.compile(
    r"\b(?:pause|stop|resume|reactivate|cut|increase|decrease|reduce|raise|lower|set|change|move|shift|reallocat\w*|"
    r"budget|propose|do it|go ahead|yes)\b|what (?:should|do) we do|should we|what to do|recommend|scale|kill|fix",
    re.I,
)


def t_propose_action(ctx, args):
    atype = args.get("type")
    if atype == "update_campaign" and ctx.last_user and not _DECISION_RE.search(ctx.last_user):
        raise ToolError("the user did not ask to change a campaign (this is a lookup question): do not propose a "
                        "campaign change; answer the question and, if useful, name the step in words")
    payload = args.get("payload") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            raise ToolError("payload must be a JSON object") from None
    clean = validate_action(ctx.conn, atype, payload)
    rationale = str(args.get("rationale") or "").strip()
    if atype == "create_task" and rationale and not clean.get("linked_insight"):
        clean["linked_insight"] = rationale[:1000]
    for old in ctx.proposals:  # the same action proposed twice (e.g. after a corrective round) is shown once
        same_task = atype == old["type"] == "create_task" and old["payload"].get("title") == clean.get("title")
        if (old["type"] == atype and old["payload"] == clean) or same_task:
            return {"proposal_id": old["id"], "status": "ALREADY PROPOSED - NOT EXECUTED. Awaiting Confirm.", "summary": old["summary"]}
    prop = {
        "id": uuid.uuid4().hex[:12],
        "type": atype,
        "payload": clean,
        "summary": describe_action(ctx.conn, atype, clean),
        "rationale": rationale,
    }
    ctx.proposals.append(prop)
    return {
        "proposal_id": prop["id"],
        "status": "PROPOSED - NOT EXECUTED. The user must click Confirm in the chat UI.",
        "summary": prop["summary"],
    }


# ------------------------------------------------------------------ registry
def _fn(name, desc, props=None, required=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {"type": "object", "properties": props or {}, "required": required or []},
        },
    }


AS_OF = {"type": "string", "description": "YYYY-MM-DD, end of that day IST. Omit to use the dashboard's current as_of."}
CAMP = {"type": "string", "description": "campaign_id like C02 (or exact campaign name)."}
ATTR = {"type": "string", "enum": list(ATTRIBUTIONS), "description": "registration (default: registrations.campaign_id) or first_touch (people.first_campaign_id)."}

TOOL_SPECS = [
    _fn("get_overview", "Headline KPIs vs targets as of a date: identified external people, registered external, active registrations, status counts, verified unique external visitors, spend, CPR, CPV, progress %, funnel, projection, days_to_event.", {"as_of": AS_OF}),
    _fn("get_targets", "Target version in effect as of a date (goals and approved marketing budget).", {"as_of": AS_OF}),
    _fn("get_funnel", "Funnel stages (anonymous events then people) overall or for one campaign.", {"as_of": AS_OF, "campaign_id": CAMP, "attribution": ATTR}),
    _fn("get_campaign_table", "Per-campaign KPIs: spend, impressions, clicks, CTR, sessions, registration starts, identified, registered, confirmed, visitors, lead_to_reg, show_up_rate, CPL, CPR, CPV, share_of_registrations, trend_7d, verdict, status, planned_budget_inr.", {
        "as_of": AS_OF, "attribution": ATTR, "campaign_id": CAMP,
        "fields": {"type": "array", "items": {"type": "string"}, "description": "Optional subset of columns to return."}}),
    _fn("get_timeseries", "Daily, weekly or monthly series of one metric (optionally one campaign, start/end window) plus sum_of_points. Use for trends, pace, period totals and 'what changed' questions.", {
        "metric": {"type": "string", "enum": list(TIMESERIES_METRICS)}, "as_of": AS_OF, "campaign_id": CAMP,
        "cumulative": {"type": "boolean"}, "start": {"type": "string", "description": "YYYY-MM-DD, drop earlier points."},
        "end": {"type": "string", "description": "YYYY-MM-DD, drop later points (still capped at as_of)."},
        "granularity": {"type": "string", "enum": ["day", "week", "month"], "description": "week/month return bucket sums (use for period comparisons)."}}, ["metric"]),
    _fn("get_diagnostics", "Rule-based findings (bottlenecks, overspend, decay, data issues) with evidence and suggestions.", {"as_of": AS_OF}),
    _fn("get_recommendations", "Per-campaign scale/keep/fix/stop verdict with score, reasons and the thresholds used.", {"as_of": AS_OF}),
    _fn("get_budget_reallocation", "Marginal-cost based allocation of the REMAINING budget (budget minus spend to date) across campaigns, with expected extra registrations/visitors and its assumptions. total_budget_inr overrides the TOTAL approved budget (not the increment): for 'X extra', pass current budget + X (compute it with calculate first).", {"as_of": AS_OF, "total_budget_inr": {"type": "number", "description": "TOTAL budget in INR, e.g. current marketing_budget_inr + extra."}}),
    _fn("get_data_quality", "Import/data-quality report (duplicates dropped, credits, unverified check-ins, etc.)."),
    _fn("get_campaigns_info", "Campaign master data: channel, audience, objective, owner, planned dates, app status, planned_budget_inr, notes.", {"campaign_id": CAMP}),
    _fn("list_tasks", "Tasks in the management tool (filter by status, campaign, owner); each row has an overdue flag (due before today and not done). Use status='open' for everything not done.", {
        "status": {"type": "string", "enum": ["open"] + list(TASK_STATUSES)}, "campaign_id": CAMP, "owner_name": {"type": "string"}}),
    _fn("get_schema", "Live DB tables, columns, row counts and semantics. Call before run_sql.", {"table": {"type": "string"}}),
    _fn("run_sql", "Read-only SQLite SELECT for questions the other tools do not cover (max 200 rows, 5 s). Apply as_of filters yourself.", {"query": {"type": "string"}}, ["query"]),
    _fn("calculate", "Exact arithmetic. Use for EVERY derived number (sums, ratios, differences, % of budget, combined CPR). Pass several labelled expressions at once. Numbers only, no thousands separators; functions: round, abs, min, max, sum, avg, sqrt.", {
        "expressions": {"type": "object", "additionalProperties": {"type": "string"}, "description": "{label: expression}, e.g. {\"combined_cpr\": \"(52000+18000)/(130+45)\"}"}}, ["expressions"]),
    _fn("run_plan_scenario", "What-if on the Bengaluru 2027 STRATEGY PLAN (the 3 slides), not on 2025 campaign data. Reruns the strategy model with the given assumptions changed (omit a param to keep its slide value) and returns verified attendees for low/base/stretch vs the slide plan (4,378 base, 2,762 low, 6,143 stretch, venue limit 7,682), spend, cost per attendee, the channels that change most, re-ranked ideas (CIVR) and gate lines. Use for 'what if the budget is cut to Rs 4L', 'what if referrals only reach k=0.15', 'what if the venue holds 3,000', 'what if we drop crew passes'.", {
        "budget_inr": {"type": "number", "description": "Total campaign budget in INR (slide: 600000). Rs 4L = 400000."},
        "city_cost_index": {"type": "number", "description": "Bengaluru cost index on cost per lead (slide 1.15)."},
        "referral_k": {"type": "number", "description": "Referral coefficient k = referred regs per other reg (slide 0.25; 2025 observed 0.14)."},
        "show_uplift": {"type": "number", "description": "Confirm-engine relative show-up lift as a fraction (slide 0.06 = +6%)."},
        "crew_show": {"type": "number", "description": "Crew-pass show-up rate 0-1 (slide 0.86)."},
        "crew_threshold": {"type": "number", "description": "Share of a crew that must be verified to unlock perks (slide 0.70); affects gates only."},
        "amb_show": {"type": "number", "description": "Ambassador-lead show-up 0-1 (slide 0.78)."},
        "knee_mult": {"type": "number", "description": "Saturation knee as a multiple of 2025 channel spend (slide 1.5)."},
        "marginal_cost_mult": {"type": "number", "description": "Cost multiplier above the knee (slide 1.8)."},
        "walkin_mult": {"type": "number", "description": "Walk-in capture vs 2025 rate (slide 1.5)."},
        "venue_concurrent": {"type": "number", "description": "Licensed concurrent venue capacity (slide 4000)."},
        "turnover_per_day": {"type": "number", "description": "Venue turnover per day (slide 1.3)."},
        "event_days": {"type": "number", "description": "Event days (slide 2)."},
        "crew_budget_inr": {"type": "number", "description": "Club Crew Passes media budget (slide 175000)."},
        "ambassador_budget_inr": {"type": "number", "description": "Ambassadors budget (slide 135000)."},
        "after_hours_budget_inr": {"type": "number", "description": "Tech-park After-Hours budget (slide 70000)."},
        "paid_social_inr": {"type": "number", "description": "Paid social budget (slide 55000)."},
        "referral_reward_inr": {"type": "number", "description": "Referral reward per verified referred attendee (slide 75)."},
        "confirm_engine_inr": {"type": "number", "description": "Confirm-and-Arrive engine cost (slide 30000)."},
        "ideas_off": {"type": "array", "items": {"type": "string", "enum": ["I1", "I2", "I3", "I4", "I5"]}, "description": "Ideas to switch off: I1 crew passes, I2 ambassadors, I3 referral loop, I4 confirm engine, I5 After-Hours."}}),
    _fn("propose_action", "Propose a write (does NOT execute). The user confirms in the UI. Types: create_task {title, description, campaign_id, owner_name, due_date YYYY-MM-DD, priority P0|P1|P2}; update_campaign {campaign_id, status planned|active|paused|stopped, planned_budget_inr, notes}; add_note {campaign_id, note}.", {
        "type": {"type": "string", "enum": list(ACTION_TYPES)}, "payload": {"type": "object"},
        "rationale": {"type": "string", "description": "One line: the evidence behind this action."}}, ["type", "payload", "rationale"]),
]

TOOLS: dict[str, Callable[[ToolContext, dict], Any]] = {
    "get_overview": t_overview,
    "get_targets": t_targets,
    "get_funnel": t_funnel,
    "get_campaign_table": t_campaign_table,
    "get_timeseries": t_timeseries,
    "get_diagnostics": t_diagnostics,
    "get_recommendations": t_recommendations,
    "get_budget_reallocation": t_budget,
    "get_data_quality": t_data_quality,
    "get_campaigns_info": t_campaigns_info,
    "list_tasks": t_list_tasks,
    "get_schema": t_schema,
    "run_sql": t_run_sql,
    "calculate": t_calculate,
    "propose_action": t_propose_action,
    "run_plan_scenario": t_plan_scenario,
}


def _summarize(name: str, args: dict, result) -> str:
    if isinstance(result, dict) and "error" in result and len(result) <= 2:
        return f"error: {result['error']}"[:200]
    if name == "calculate" and isinstance(result, dict):
        return "; ".join(f"{k}={v.get('value', v.get('error'))}" for k, v in result.items())[:300]
    if name == "run_sql" and isinstance(result, dict):
        return f"{result.get('row_count')} rows{' (truncated)' if result.get('truncated') else ''}"
    if name == "propose_action" and isinstance(result, dict):
        return f"proposed: {result.get('summary')}"
    if name == "run_plan_scenario" and isinstance(result, dict) and "verified_attendees" in result:
        v = result["verified_attendees"]
        return "plan 2027 base " + ", ".join(f"{s} {v[s]['plan']}->{v[s]['scenario']}" for s in ("low", "base", "stretch"))
    if isinstance(result, list):
        return f"{len(result)} rows"
    if isinstance(result, dict):
        return "keys: " + ", ".join(list(result.keys())[:8])
    return str(result)[:120]


def run_tool(ctx: ToolContext, name: str, args: dict) -> str:
    """Execute a tool, record trace + number pool, return compact JSON text for the model."""
    fn = TOOLS.get(name)
    if not isinstance(args, dict):
        args = {}
    if fn is None:
        result: Any = {"error": f"unknown tool {name}"}
    else:
        try:
            result = _clean(fn(ctx, args))
        except ToolError as e:
            result = {"error": str(e)}
        except sqlite3.Error as e:
            result = {"error": f"database error: {e}"}
        except Exception as e:  # never crash the chat on a tool bug
            result = {"error": f"{type(e).__name__}: {e}"}
    if name == "calculate" and isinstance(result, dict):
        # only results computed from grounded inputs become legitimate numbers
        ctx.pool.add_obj({k: v.get("value") for k, v in result.items() if isinstance(v, dict) and not v.get("ungrounded_inputs")})
    else:
        ctx.pool.add_obj(result)
    ctx.trace.append({"tool": name, "args": args, "summary": _summarize(name, args, result)})
    text = json.dumps(result, default=str, ensure_ascii=False, separators=(",", ":"))
    if len(text) > 24000:
        text = text[:24000] + '..."TRUNCATED: narrow the request (campaign_id, fields, start, granularity=week)"'
    return text
