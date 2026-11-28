"""Live, parameterised version of the Bengaluru 2027 plan (Part 1 strategy -> Part 2 product).

`run_plan(params)` reruns the strategy model (`strategy/model.py`, the same code that produced the
slides) with any subset of the assumptions changed. With no params it reproduces
`strategy/out/model.json` exactly (base 4,378, stretch 6,143, low 2,762, venue limit 7,573, the
per-channel table, the five ideas with leave-one-out increments and CIVR ranks, the sensitivity
table and the dated gate checkpoints of slide 3).

Pure: no DB, no network, no file writes. Every number carries a tag:
D = from the CampusFest 2025 dataset, S = public source, A = assumption (what the sliders change).

Rules for changed inputs (stated in the response under `rules`):
- Scenario assumptions you set (cost index, saturation, k, show-up lift...) are the BASE case. Low and
  stretch keep their slide values unless the new base value falls outside them, in which case the
  band widens to include it (low is never better than base, stretch never worse).
- Budget, idea budgets, capacity and idea on/off apply to all three scenarios.
- Budget above the slide envelope: the extra goes to crew passes and ambassadors in proportion to
  their budgets (slide 2: "they get first call on every released reserve").
- Budget below what the plan spends: spend is cut in the pre-agreed order (paid social, creators,
  After-Hours, organic, ambassadors, crew passes), the same rule the model uses for referral overruns.
- An idea switched off runs its channel the 2025 way (2025 spend and rates), as in the leave-one-out.
"""
from __future__ import annotations

import copy
import importlib.util
import math
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = ROOT / "strategy" / "model.py"


@lru_cache(maxsize=1)
def _model():
    """Import strategy/model.py as a module (it is a script folder, not a package)."""
    name = "strategy_model_live"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, MODEL_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


IDEA_IDS = ("I1", "I2", "I3", "I4", "I5")
SCENARIO_KEYS = ("city_cost_index", "knee_mult", "marginal_cost_mult", "referral_k", "show_uplift",
                 "crew_show", "amb_show", "pro_id_to_reg", "pro_show", "walkin_mult")
# +1: higher is better for attendance; -1: higher is worse
DIRECTION = {"city_cost_index": -1, "marginal_cost_mult": -1, "knee_mult": 1, "referral_k": 1, "show_uplift": 1,
             "crew_show": 1, "amb_show": 1, "pro_id_to_reg": 1, "pro_show": 1, "walkin_mult": 1}

CHANNEL_LABEL = {
    "C04": "Club Crew Passes (college partners)", "C01": "Ambassadors, paid per verified visit",
    "C05": "Referral loop, show-up gated", "C07": "Tech-park and community After-Hours",
    "C06": "Organic search and SEO", "C02": "Paid social, retargeting only", "C03": "Creators, capped",
}
CHANNEL_ORDER = ["C04", "C01", "C05", "C07", "C06", "C02", "C03"]
CHANNEL_IDEA = {"C04": "I1", "C01": "I2", "C05": "I3", "C07": "I5"}
BUDGET_KEY = {"crew_budget_inr": "C04", "ambassador_budget_inr": "C01", "after_hours_budget_inr": "C07",
              "paid_social_inr": "C02", "creators_inr": "C03", "organic_inr": "C06"}


def _spec():
    m = _model()
    base = m.SCEN["base"]
    cap = m.CAPACITY
    media = m.PLAN["media"]
    # key: (default, min, max, step, group, label, tag, unit)
    S = {
        # budget & costs
        "budget_inr": (m.ENVELOPE["budget_inr"], 100_000, 1_500_000, 10_000, "budget", "Total campaign budget", "A", "inr"),
        "city_cost_index": (base["city_cost_index"], 0.8, 1.6, 0.01, "budget", "Bengaluru cost index on CPL", "A", "x"),
        "crew_budget_inr": (media["C04"], 0, 400_000, 5_000, "budget", "I1 Club Crew Passes budget", "A", "inr"),
        "ambassador_budget_inr": (media["C01"], 0, 400_000, 5_000, "budget", "I2 Ambassadors budget", "A", "inr"),
        "after_hours_budget_inr": (media["C07"], 0, 250_000, 5_000, "budget", "I5 After-Hours budget", "A", "inr"),
        "referral_reward_inr": (m.PLAN["referral_reward_per_verified_inr"], 0, 300, 5, "budget", "I3 reward per verified referred attendee", "A", "inr"),
        "referral_platform_inr": (m.PLAN["fixed"]["I3_referral_rewards_platform"], 0, 100_000, 5_000, "budget", "I3 referral platform cost", "A", "inr"),
        "confirm_engine_inr": (m.PLAN["fixed"]["I4_confirm_engine"], 0, 150_000, 5_000, "budget", "I4 Confirm-and-Arrive engine cost", "A", "inr"),
        "paid_social_inr": (media["C02"], 0, 300_000, 5_000, "budget", "Paid social (retargeting floor)", "A", "inr"),
        "creators_inr": (media["C03"], 0, 200_000, 5_000, "budget", "Creators (capped)", "A", "inr"),
        "organic_inr": (media["C06"], 0, 200_000, 5_000, "budget", "Organic search and SEO", "A", "inr"),
        # mechanics
        "knee_mult": (base["knee_mult"], 0.5, 3.0, 0.05, "mechanics", "Saturation knee (x 2025 channel spend)", "A", "x"),
        "marginal_cost_mult": (base["marginal_cost_mult"], 1.0, 3.5, 0.05, "mechanics", "Marginal cost multiplier above knee", "A", "x"),
        "referral_k": (base["referral_k"], 0.0, 0.6, 0.01, "mechanics", "Referral coefficient k (2025: 0.14)", "A", "ratio"),
        "show_uplift": (base["show_uplift"], 0.0, 0.25, 0.01, "mechanics", "Confirm engine show-up lift (relative)", "A", "pct"),
        "crew_show": (base["crew_show"], 0.5, 0.95, 0.01, "mechanics", "Crew-pass show-up (2025 partners: 85.6%)", "A", "pct"),
        "crew_threshold": (0.70, 0.5, 1.0, 0.05, "mechanics", "Crew perk unlock threshold (share verified)", "A", "pct"),
        "crew_size": (10, 3, 20, 1, "mechanics", "Crew size", "A", "count"),
        "amb_show": (base["amb_show"], 0.5, 0.95, 0.01, "mechanics", "Ambassador-lead show-up (2025: 75%)", "A", "pct"),
        "pro_id_to_reg": (base["pro_id_to_reg"], 0.3, 0.95, 0.01, "mechanics", "After-Hours lead to registration", "A", "pct"),
        "pro_show": (base["pro_show"], 0.3, 0.95, 0.01, "mechanics", "After-Hours show-up", "A", "pct"),
        "walkin_mult": (base["walkin_mult"], 0.5, 3.0, 0.1, "mechanics", "Walk-in capture (x 2025 rate)", "A", "x"),
        "show_cap": (m.SHOW_CAP, 0.6, 1.0, 0.01, "mechanics", "Show-up ceiling for any channel", "A", "pct"),
        # capacity
        "venue_concurrent": (cap["licensed_concurrent"], 500, 15_000, 100, "capacity", "Licensed concurrent capacity", "A", "count"),
        "turnover_per_day": (cap["turnover_per_day"], 1.0, 3.0, 0.05, "capacity", "Turnover per day", "A", "x"),
        "event_days": (cap["days"], 1, 3, 1, "capacity", "Event days", "A", "count"),
        "scanner_lane_per_hour": (cap["scanner_lane_per_hour"], 100, 600, 10, "capacity", "Admissions per scanner lane-hour", "A", "count"),
    }
    return S


def param_spec() -> dict:
    """Defaults, bounds and grouping for every exposed parameter (drives the UI and the copilot tool)."""
    m = _model()
    out = {}
    for k, (d, lo, hi, step, grp, label, tag, unit) in _spec().items():
        out[k] = {"default": d, "min": lo, "max": hi, "step": step, "group": grp, "label": label, "tag": tag, "unit": unit}
    out["ideas"] = {"default": {i: True for i in IDEA_IDS}, "group": "ideas", "label": "Ideas switched on",
                    "names": {i: m.IDEAS[i]["name"] for i in IDEA_IDS}, "tag": "A", "unit": "bool"}
    out["compare_to_2025"] = {"default": True, "group": "output", "label": "Include 2025 comparison", "unit": "bool"}
    return out


class PlanParamError(ValueError):
    pass


def resolve_params(params: dict | None) -> tuple[dict, list[str]]:
    """Fill defaults, validate types and clamp to bounds. Returns (params, notes about clamping)."""
    spec = _spec()
    params = dict(params or {})
    out, notes = {}, []
    for k, (d, lo, hi, *_rest) in spec.items():
        v = params.pop(k, None)
        if v is None:
            out[k] = d
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise PlanParamError(f"{k} must be a number, got {v!r}") from None
        if not math.isfinite(v):
            raise PlanParamError(f"{k} must be finite")
        if v < lo or v > hi:
            notes.append(f"{k}={v:g} is outside [{lo:g}, {hi:g}]; clamped")
            v = min(hi, max(lo, v))
        if isinstance(d, int) and not isinstance(d, bool) and k not in ("city_cost_index",):
            v = int(round(v))
        out[k] = v
    ideas = {i: True for i in IDEA_IDS}
    raw = params.pop("ideas", None)
    if isinstance(raw, dict):
        for i, on in raw.items():
            if i not in ideas:
                raise PlanParamError(f"unknown idea {i!r}; known: {', '.join(IDEA_IDS)}")
            ideas[i] = bool(on)
    elif isinstance(raw, (list, tuple)):  # list of ideas that are ON
        bad = [i for i in raw if i not in ideas]
        if bad:
            raise PlanParamError(f"unknown ideas {bad}; known: {', '.join(IDEA_IDS)}")
        ideas = {i: (i in raw) for i in IDEA_IDS}
    elif raw is not None:
        raise PlanParamError("ideas must be {I1: true, ...} or a list of idea ids that are on")
    for i in params.pop("ideas_off", None) or []:
        if i not in ideas:
            raise PlanParamError(f"unknown idea {i!r}; known: {', '.join(IDEA_IDS)}")
        ideas[i] = False
    out["ideas"] = ideas
    out["compare_to_2025"] = bool(params.pop("compare_to_2025", True))
    if params:
        raise PlanParamError(f"unknown parameters: {', '.join(sorted(params))}; known: {', '.join(list(spec) + ['ideas', 'ideas_off', 'compare_to_2025'])}")
    return out, notes


def _scenario_params(P: dict) -> dict[str, dict]:
    m = _model()
    base = dict(m.SCEN["base"])
    for k in SCENARIO_KEYS:
        base[k] = P[k]
    scen = {"low": dict(m.SCEN["low"]), "base": base, "stretch": dict(m.SCEN["stretch"])}
    for k in SCENARIO_KEYS:
        if P[k] == m.SCEN["base"][k]:
            continue
        worse, better = (min, max) if DIRECTION[k] > 0 else (max, min)
        scen["low"][k] = worse(scen["low"][k], P[k])
        scen["stretch"][k] = better(scen["stretch"][k], P[k])
    return scen


def _cfg(P: dict) -> tuple[dict, dict]:
    """Model config (media, fixed costs, capacity) from params. Returns (cfg, budget_policy)."""
    m = _model()
    cfg = m.default_cfg()
    for key, cid in BUDGET_KEY.items():
        cfg["media"][cid] = P[key]
    cfg["fixed"]["I3_referral_rewards_platform"] = P["referral_platform_inr"]
    cfg["fixed"]["I4_confirm_engine"] = P["confirm_engine_inr"]
    cfg["reward_per_verified_inr"] = P["referral_reward_inr"]
    cfg["budget_inr"] = P["budget_inr"]
    cfg["show_cap"] = P["show_cap"]
    cap = dict(m.CAPACITY)
    cap["licensed_concurrent"] = P["venue_concurrent"]
    cap["turnover_per_day"] = P["turnover_per_day"]
    cap["days"] = P["event_days"]
    cap["scanner_lane_per_hour"] = P["scanner_lane_per_hour"]
    cap["day_footfall_cap"] = int(cap["licensed_concurrent"] * cap["turnover_per_day"])
    cap["unique_visitor_cap"] = int(cap["day_footfall_cap"] * cap["days"] / m.A["day_visits_per_unique"])
    cfg["capacity"] = cap
    policy = {"extra_budget_inr": 0, "extra_to": {}}
    extra = P["budget_inr"] - m.ENVELOPE["budget_inr"]
    if extra > 0:
        on = P["ideas"]
        tgt = {cid: cfg["media"][cid] for cid, i in (("C04", "I1"), ("C01", "I2")) if on[i]}
        tot = sum(tgt.values())
        if tgt:
            for cid, v in tgt.items():
                add = extra * (v / tot if tot else 1 / len(tgt))
                cfg["media"][cid] += add
                policy["extra_to"][cid] = round(add)
            policy["extra_budget_inr"] = round(extra)
    return cfg, policy


def _civr_short(prio):
    return [{"idea": x["idea"], "rank": x["rank"], "incremental_visitors": x["incremental_visitors"], "civr": x["civr"]} for x in prio["ideas"]]


def _fmt_date(iso: str) -> str:
    import datetime as dt
    d = dt.date.fromisoformat(iso)
    return d.strftime("%a %d %b %Y").replace(" 0", " ")


def _gates(P, base_ch, base_T, pace, cfg, scen_base, active, media) -> list[dict]:
    m = _model()
    by_w = {c["weeks_before"]: c for c in pace}
    crew_regs = base_ch["C04"]["registered"] if "C04" in base_ch else 0
    crews_total = round(crew_regs / P["crew_size"])
    crews_gate = round(crews_total * by_w[6]["cum_share_2025"])
    amb_rate = base_ch["C01"]["registered"] / 120 / 11
    k_plan = P["referral_k"]
    k_low = 0.15
    q = dict(scen_base); q["referral_k"] = 0.17
    k_drop = round(m.run(scen_base, active, media, cfg)[1]["verified_visitors_uncapped"] - m.run(q, active, media, cfg)[1]["verified_visitors_uncapped"])
    c07 = base_ch.get("C07", {})
    c07_cpr = round(c07["spend_inr"] / c07["registered"]) if c07.get("registered") else None
    pace_gate = by_w[4]
    cap = cfg["capacity"]["unique_visitor_cap"]
    cap90 = round(cap * 0.9)
    need = math.ceil(P["crew_threshold"] * P["crew_size"] - 1e-9)
    on = P["ideas"]
    G = [
        {"idea": "I1", "name": "Club Crew Passes", "active": on["I1"], "date": "2027-01-09",
         "signal": "Crews signed per week; names filled per crew; crew confirm rate",
         "scale": f">= {crews_gate} crews signed and >= 8 of {P['crew_size']} names filled",
         "change": f"35 to {max(35, crews_gate - 1)} crews, or 6 to 8 names filled", "stop": "< 35 crews",
         "derivation": f"{crews_gate} = {crews_total} planned crews ({crew_regs:,} crew registrations / {P['crew_size']}) x {by_w[6]['cum_share_2025']:.2%} (2025 share registered by 6 weeks out, D). Perks unlock when {need} of {P['crew_size']} members are verified at the gate ({P['crew_threshold']:.0%}).",
         "numbers": {"crews_planned": crews_total, "crews_gate": crews_gate, "members_needed_for_perk": need},
         "tracked_in": [{"view": "campaigns", "what": "College Partnerships (C04) registrations, confirmed and show-up"},
                        {"view": "execution", "what": "Task per gate with owner and due date"}]},
        {"idea": "I2", "name": "Ambassadors paid per verified visitor", "active": on["I2"], "date": "2026-12-26",
         "signal": "Share active each week; regs per ambassador per week; confirm rate of their leads",
         "scale": f">= 1.0 reg per ambassador per week (plan {amb_rate:.2f}) and >= 60% active",
         "change": "0.5 to 1.0, or 35% to 60% active", "stop": "< 0.5 per week",
         "derivation": f"plan rate {amb_rate:.2f} = {base_ch['C01']['registered']:,} ambassador registrations / 120 ambassadors / 11 weeks",
         "numbers": {"plan_regs_per_ambassador_week": round(amb_rate, 2)},
         "tracked_in": [{"view": "campaigns", "what": "Campus Ambassadors (C01) lead-to-registration and weekly trend"},
                        {"view": "decide", "what": "Scale / keep / fix / stop verdict chip with thresholds"}]},
        {"idea": "I3", "name": "Show-up-gated referral loop", "active": on["I3"], "date": "2027-01-09",
         "signal": "k = referred regs / other regs, weekly; share-link opens per registrant",
         "scale": f"k >= {k_plan:.2f}", "change": f"k {k_low:.2f} to {k_plan:.2f}", "stop": f"k < {k_low:.2f} three weeks running (2025 level 0.14)",
         "derivation": f"At k = 0.17 the base drops by {k_drop:,} attendees (model rerun): the cost of waiting.",
         "numbers": {"k_plan": k_plan, "drop_at_k_0_17": k_drop},
         "tracked_in": [{"view": "campaigns", "what": "Student Referrals (C05) registrations vs all other registrations"},
                        {"view": "copilot", "what": "Ask the analyst for weekly k (referred / other registrations)"}]},
        {"idea": "I4", "name": "Confirm-and-Arrive engine", "active": on["I4"], "date": "2027-01-23",
         "signal": "Treatment vs 10% holdout: 72 h confirm rate; opt-outs; T-1 reconfirm rate",
         "scale": "Confirm gap >= 3 pts and opt-outs <= 2%", "change": "Gap 0 to 3 pts", "stop": "Gap <= 0 or opt-outs > 3%",
         "derivation": f"Model assumes a +{P['show_uplift']:.0%} relative show-up lift and {P['walkin_mult']:g}x walk-in capture.",
         "numbers": {"show_uplift": P["show_uplift"]},
         "tracked_in": [{"view": "overview", "what": "Registration status counts (confirmed vs interested / waitlisted)"},
                        {"view": "decide", "what": "Diagnostics: unconfirmed registrations, opt-out spikes"}]},
        {"idea": "I5", "name": "Tech-park After-Hours pass", "active": on["I5"], "date": "2026-12-20",
         "signal": "Pilot CPR; lead-to-registration; Saturday slot sell-through",
         "scale": "CPR <= Rs 150 and lead-to-reg >= 60%", "change": "CPR Rs 150 to Rs 250", "stop": "CPR > Rs 250",
         "derivation": f"Plan CPR for this line = Rs {c07_cpr:,}" if c07_cpr else "No After-Hours spend in this plan",
         "numbers": {"plan_cpr_inr": c07_cpr},
         "tracked_in": [{"view": "campaigns", "what": "Community Groups (C07) CPR and lead-to-registration"},
                        {"view": "decide", "what": "CPR outlier diagnostic and verdict"}]},
        {"idea": "guard_paid", "name": "Guardrail: paid social floor", "active": True, "date": None, "date_label": "Weekly",
         "signal": "CTR vs launch week; weekly CPR", "scale": "CPR <= Rs 150: hold, never scale past floor",
         "change": "CTR < 70% of launch week: new creative", "stop": "CPR > Rs 250 two weeks running",
         "derivation": "2025 paid-social CTR fell 39% in a month and CPR rose Rs 113 to Rs 199 (D)", "numbers": {},
         "tracked_in": [{"view": "decide", "what": "CTR decay diagnostic, Paid Social verdict"},
                        {"view": "decide", "what": "Budget reallocation simulator (marginal cost per registration)"}]},
        {"idea": "guard_pace", "name": "Guardrail: pace and capacity", "active": True, "date": "2027-01-23", "date_label": "Sat 23 Jan, 6 Feb",
         "signal": f"Cumulative registrations vs checkpoint ({pace_gate['registrations_target']:,} by Sat 23 Jan)",
         "scale": ">= 110%: check gates and lanes", "change": "85% to 110%: hold plan",
         "stop": f"< 85% ({round(pace_gate['registrations_target'] * 0.85):,}): reallocate",
         "derivation": f"If projected attendees pass {cap90:,} (90% of the {cap:,} venue limit) by 6 Feb: waitlist only, add 2 scanner lanes.",
         "numbers": {"pace_target_23_jan": pace_gate["registrations_target"], "pace_floor_23_jan": round(pace_gate["registrations_target"] * 0.85), "cap90": cap90},
         "tracked_in": [{"view": "overview", "what": "Cumulative registrations vs target pace and low/base/high projection"},
                        {"view": "overview", "what": "As-of replay: drag the date to any checkpoint"}]},
    ]
    for g in G:
        if g.get("date") and not g.get("date_label"):
            g["date_label"] = _fmt_date(g["date"])
    return G


def run_plan(params: dict | None = None) -> dict:
    """Rerun the Bengaluru 2027 plan with `params` (any subset of `param_spec()`)."""
    m = _model()
    P, notes = resolve_params(params)
    active = tuple(i for i in ("I1", "I3", "I2", "I4", "I5") if P["ideas"][i])  # model's idea order
    cfg, policy = _cfg(P)
    scen = _scenario_params(P)
    warnings = list(notes)

    scenarios = {}
    base_media = None
    for name in ("low", "base", "stretch"):
        p = scen[name]
        rows, tot, media = m.run_budgeted(p, active, cfg)
        R, T = m.summarize(rows, tot, active, cfg)
        unfunded = round(max(0.0, tot["spend_inr"] - cfg["budget_inr"]))
        T["over_budget_inr"] = unfunded
        cuts = {c: round(cfg["media"][c] - media[c]) for c in media if round(cfg["media"][c] - media[c])}
        scenarios[name] = {"params": p, "channels": R, "totals": T, "spend_cuts_inr": cuts}
        if name == "base":
            base_media = media
            if cuts:
                warnings.append(f"To stay within the Rs {cfg['budget_inr']:,} budget the plan cuts "
                                + ", ".join(f"{CHANNEL_LABEL[c].split(',')[0].split(' (')[0]} by Rs {v:,}" for c, v in sorted(cuts.items(), key=lambda x: m.CUT_ORDER.index(x[0])))
                                + " (cut order: paid social, creators, After-Hours, organic, ambassadors, crew passes).")
            if unfunded > 0:
                warnings.append(f"Fixed costs exceed the budget even after cutting all media: Rs {unfunded:,} unfunded.")

    capd = cfg["capacity"]
    B = scenarios["base"]["totals"]
    if B["capacity_bound"]:
        warnings.append(f"Base case hits the venue limit ({capd['unique_visitor_cap']:,}): {B['verified_visitors_uncapped'] - capd['unique_visitor_cap']:,} attendees of demand cannot be admitted.")
    if P["crew_show"] < P["crew_threshold"] and P["ideas"]["I1"]:
        warnings.append(f"Crew show-up {P['crew_show']:.0%} is below the {P['crew_threshold']:.0%} perk threshold: the average crew would miss its perk, so the commitment device is not credible.")
    if P["referral_k"] > m.SCEN["stretch"]["referral_k"]:
        warnings.append(f"k = {P['referral_k']:.2f} is above the stretch assumption (0.35); 2025 observed 0.14.")

    prio = m.prioritize(scen["base"], active, base_media, cfg)
    sens = m.sensitivity(scen["base"], active, base_media, cfg)
    pace = m.pace_checkpoints(B["registered"])
    for c in pace:
        c["date_label"] = _fmt_date(c["date"])
    pace.append({"date": "2027-02-18", "date_label": _fmt_date("2027-02-18"), "weeks_before": 0, "cum_share_2025": 1.0,
                 "registrations_target": B["registered"], "close": True})

    ch_rows = []
    hist = {c["campaign_id"]: c for c in m.B["campaigns"]}
    base_ch = scenarios["base"]["channels"]
    for cid in CHANNEL_ORDER:
        r = base_ch.get(cid)
        if not r:
            continue
        idea = CHANNEL_IDEA.get(cid)
        ch_rows.append({"channel_id": cid, "label": CHANNEL_LABEL[cid], "idea": idea, "idea_active": P["ideas"].get(idea, True) if idea else None,
                        "campaign_2025": hist[cid]["campaign_name"], **r,
                        "cpv_inr": round(r["spend_inr"] / r["visitors"]) if r["visitors"] else None,
                        "cpv_2025_inr": round(hist[cid]["cpv_inr"]),
                        "show_up_2025": hist[cid]["show_up_rate"]})

    out = {
        "params": P,
        "is_default": P == resolve_params(None)[0],
        "headline": {
            "low": scenarios["low"]["totals"]["verified_visitors"],
            "base": B["verified_visitors"],
            "stretch": scenarios["stretch"]["totals"]["verified_visitors"],
            "base_uncapped": B["verified_visitors_uncapped"],
            "stretch_uncapped": scenarios["stretch"]["totals"]["verified_visitors_uncapped"],
            "venue_limit": capd["unique_visitor_cap"],
            "base_capacity_bound": B["capacity_bound"],
            "stretch_capacity_bound": scenarios["stretch"]["totals"]["capacity_bound"],
            "base_spend_inr": B["spend_inr"], "base_cpv_inr": B["cpv_inr"], "base_cpr_inr": B["cpr_inr"],
            "base_registered": B["registered"], "budget_inr": P["budget_inr"], "reserve_inr": B["reserve_inr"],
        },
        "capacity": capd,
        "scenarios": scenarios,
        "channels": ch_rows,
        "prioritization": prio,
        "sensitivity": sens,
        "pace_checkpoints": pace,
        "gates": _gates(P, base_ch, B, pace, cfg, scen["base"], active, base_media),
        "budget_policy": policy,
        "baseline_2025_playbook": m.baseline_2025_playbook(scen["base"], cfg),
        "warnings": warnings,
        "rules": [
            "Assumption sliders set the BASE case; low and stretch keep their slide values unless the new base falls outside them.",
            "Budget, idea budgets, venue and idea on/off apply to all three scenarios.",
            "Extra budget above Rs 6.0L goes to crew passes and ambassadors in proportion to their budgets.",
            "A budget below plan spend is met by cutting paid social, creators, After-Hours, organic, ambassadors, then crew passes.",
            "An idea switched off runs its channel the 2025 way (2025 spend and rates).",
            "Increments are leave-one-out on the base case before the venue cap; CIVR = confidence x increment / resource units.",
        ],
        "tags": {"D": "CampusFest 2025 dataset", "S": "public source (docs/STRATEGY.md)", "A": "assumption (a slider here)"},
    }
    if P["compare_to_2025"]:
        T25 = m.B["totals"]
        out["compare_2025"] = {
            "verified_visitors": T25["verified_external_visitors"], "registered": T25["registered_external"],
            "identified": T25["identified_external"], "spend_inr": T25["spend_inr"],
            "show_up_registered": T25["show_up_rate_registered"], "cpr_inr": T25["cpr_inr"], "cpv_inr": T25["cpv_inr_all_visitors"],
            "walk_ins": T25["walk_in_visitors"], "registered_visitors": T25["registered_visitors"],
            "impressions": T25["impressions"], "est_unique_reach": round(T25["impressions"] / m.A["impression_frequency"]),
            "multiple_base": round(B["verified_visitors"] / T25["verified_external_visitors"], 2),
            "multiple_stretch": round(scenarios["stretch"]["totals"]["verified_visitors"] / T25["verified_external_visitors"], 2),
            "multiple_low": round(scenarios["low"]["totals"]["verified_visitors"] / T25["verified_external_visitors"], 2),
        }
    return out


@lru_cache(maxsize=1)
def _default_run():
    return run_plan(None)


def default_plan() -> dict:
    return copy.deepcopy(_default_run())


def scenario_delta(params: dict | None) -> dict:
    """Compact what-if summary vs the slide plan: used by the copilot tool."""
    d = _default_run()
    r = run_plan(params)
    H0, H1 = d["headline"], r["headline"]
    changed = {k: {"from": d["params"][k], "to": v} for k, v in r["params"].items() if d["params"].get(k) != v and k != "compare_to_2025"}
    def _line(s):
        a, b = H0[s], H1[s]
        return f"{s} {a:,} -> {b:,} ({'+' if b >= a else '-'}{abs(b - a):,})"
    out = {
        "summary": "Verified attendees, slide plan -> scenario: " + "; ".join(_line(s) for s in ("base", "low", "stretch"))
                   + f". Venue limit {H1['venue_limit']:,}. Write thousands with commas, e.g. {H1['base']:,}.",
        "changed_params": changed,
        "verified_attendees": {s: {"plan": H0[s], "scenario": H1[s], "delta": H1[s] - H0[s]} for s in ("low", "base", "stretch")},
        "venue_limit": {"plan": H0["venue_limit"], "scenario": H1["venue_limit"]},
        "capped_by_venue": {"base": H1["base_capacity_bound"], "stretch": H1["stretch_capacity_bound"]},
        "uncapped_demand": {"base": H1["base_uncapped"], "stretch": H1["stretch_uncapped"]},
        "base_spend_inr": {"plan": H0["base_spend_inr"], "scenario": H1["base_spend_inr"]},
        "base_cost_per_verified_attendee_inr": {"plan": H0["base_cpv_inr"], "scenario": H1["base_cpv_inr"]},
        "base_registered": {"plan": H0["base_registered"], "scenario": H1["base_registered"]},
        "multiple_of_2025_base": r.get("compare_2025", {}).get("multiple_base"),
    }
    ch0 = {c["channel_id"]: c for c in d["channels"]}
    deltas = []
    for c in r["channels"]:
        c0 = ch0.get(c["channel_id"])
        if not c0:
            continue
        dv = c["visitors"] - c0["visitors"]
        ds = c["spend_inr"] - c0["spend_inr"]
        if dv or ds:
            deltas.append({"channel": c["label"], "visitors_plan": c0["visitors"], "visitors_scenario": c["visitors"], "visitors_delta": dv,
                           "spend_plan_inr": c0["spend_inr"], "spend_scenario_inr": c["spend_inr"], "spend_delta_inr": ds})
    dw = r["scenarios"]["base"]["totals"]["walk_ins"] - d["scenarios"]["base"]["totals"]["walk_ins"]
    if dw:
        deltas.append({"channel": "Walk-ins (verified, unregistered)", "visitors_plan": d["scenarios"]["base"]["totals"]["walk_ins"],
                       "visitors_scenario": r["scenarios"]["base"]["totals"]["walk_ins"], "visitors_delta": dw})
    deltas.sort(key=lambda x: -abs(x["visitors_delta"]))
    out["top_changes_base"] = deltas[:5]
    rank0 = {x["idea"]: x for x in d["prioritization"]["ideas"]}
    out["ideas_ranked"] = [{"idea": x["idea"], "name": x["name"], "rank": x["rank"], "rank_plan": rank0.get(x["idea"], {}).get("rank"),
                            "incremental_visitors": x["incremental_visitors"], "incremental_visitors_plan": rank0.get(x["idea"], {}).get("incremental_visitors"),
                            "civr": x["civr"]} for x in r["prioritization"]["ideas"]]
    if r["prioritization"].get("ideas_off"):
        out["ideas_off"] = [{"idea": x["idea"], "name": x["name"], "incremental_visitors_if_on": x["incremental_visitors_if_on"]} for x in r["prioritization"]["ideas_off"]]
    out["gates"] = [{"idea": g["idea"], "date": g.get("date_label"), "scale_if": g["scale"], "stop_if": g["stop"]} for g in r["gates"] if g["idea"] in ("I1", "I3", "guard_pace")]
    out["warnings"] = r["warnings"]
    out["rules"] = r["rules"][:4]
    out["note"] = "Model output for the Bengaluru 2027 plan (strategy model rerun), not campaign data. Attendees = verified external attendees."
    return out
