"""Bengaluru attendee-growth model: CampusFest Bengaluru 2027 (Challenge A).

Every conversion rate is either DATA (from strategy/out/benchmarks.json, CampusFest 2025),
SOURCED (public figure, URL in SOURCES) or ASSUMED (explicit constant below, tested in
the sensitivity table). Outputs strategy/out/model.json; slides and docs/STRATEGY.md read
their numbers from that file, so the arithmetic is identical everywhere.

Run: .venv/Scripts/python.exe strategy/analysis.py && .venv/Scripts/python.exe strategy/model.py
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "strategy" / "out"
B = json.loads((OUT / "benchmarks.json").read_text(encoding="utf-8"))
CAMP = {c["campaign_id"]: c for c in B["campaigns"]}

SOURCES = {
    "aishe_blr_colleges": ("Bengaluru Urban has 1,106 colleges, most of any district (AISHE 2021-22)",
                           "https://www.deccanherald.com/india/karnataka/state-s-gross-enrolment-ratio-up-by-0-2-in-2021-22-2867728"),
    "aishe_ka_avg_enrol": ("Karnataka colleges average 433 students per college; ~23.2 lakh enrolled (AISHE 2023-24)",
                           "https://www.deccanherald.com/education/karnataka-continues-to-record-highest-college-density-in-india-past-5-years-aishe-report-4067791"),
    "cbre_tech": ("Bengaluru tech workforce crossed 1 million (CBRE, May 2025)",
                  "https://www.cbre.co.in/press-releases/bengaluru-joins-top-12-global-tech-hubs-as"),
    "metro": ("Namma Metro averaged 7.58 lakh riders/day in FY2024-25; >10 lakh after Yellow Line (Aug 2025)",
              "https://www.deccanherald.com/india/karnataka/bengaluru/months-after-fare-hike-bengalurus-namma-metro-records-second-highest-daily-ridership-of-908-lakh-3500794"),
    "saarang": ("Saarang 2025 (IIT Madras) expected footfall 80,000 over 5 days",
                "https://www.iitm.ac.in/happenings/press-releases-and-coverages/iit-madras-saarang-2025-cultural-fest-be-held-9th-13th-jan"),
    "blr_fests": ("Mount Carmel Esplendida ~15,000 from colleges across Bangalore; ABBS Regalia 2026 2,000+ students from 80+ institutions",
                  "https://citizenmatters.in/3208-money-and-technology-jazz-up-college-fests-3208"),
    "abbs": ("ABBS Regalia 2026: 2,000+ students, 80+ institutions",
             "https://education21.in/abbs-bengalurus-regalia-2026-sees-an-impressive-footfall-attracts-2000-students/"),
    "moodi_crowd": ("Mood Indigo 2025 cancelled pre-registrations after crowd chaos at the gate",
                    "https://news.careers360.com/iit-bombay-cancels-mood-indigo-pre-registrations-stops-entry-outsiders-crowd-chaos-seedhe-maut-concert-sonu-nigam-vicky-kaushal"),
    "pheedloop": ("Median no-show ~28% for free events vs ~17% for paid (1,070+ events)",
                  "https://pheedloop.com/blog/event-data-lab-report-5"),
    "meta_india_cpm": ("India Instagram CPM roughly Rs 45-350, CPC Rs 6-55 (agency benchmark, 2026)",
                       "https://upgrowth.in/instagram-ads-pricing-india-2026/"),
    "palace_grounds": ("Bengaluru open-air venue constraints (Palace Grounds concert restrictions, crowd management)",
                       "https://www.deccanherald.com/india/karnataka/bengaluru/no-room-to-rock-bengaluru-s-venue-crisis-muffles-the-music-3279756"),
}

# ---------------------------------------------------------------- envelope
ENVELOPE = {
    "event": "CampusFest Bengaluru 2027, Sat 20 - Sun 21 Feb 2027, host campus + partner venues",
    "campaign_window": "12 weeks: Mon 30 Nov 2026 - Thu 18 Feb 2027 (registration closes T-2 days, as in 2025)",
    "budget_inr": 600_000,
    "budget_rationale": "2x the 2025 revised budget (Rs 3.0L). 2025 delivered 2,050 verified visitors on Rs 2.74L "
                        "(Rs 134/visitor). Bengaluru's addressable base is far larger, and the efficient channels "
                        "(partners, referrals, organic) were the least funded, so the marginal rupee still buys visitors "
                        "below Rs 200. Each Rs 1L tranche is released only if its gate (slide 3) is met.",
    "team": "6 core (growth lead, 2 campus leads, performance marketer, community lead, ops) + ambassadors",
    "team_hours_available": 6 * 12 * 25,
}

# ---------------------------------------------------------------- assumptions
A = {
    # cost of acquisition in Bengaluru vs 2025 benchmark city (media + stipends are pricier)
    "city_cost_index": 1.15,
    # saturation: spend beyond knee = knee_mult x 2025 channel spend buys identified people at
    # marginal_cost_mult x the base CPL (evidence: paid-social CTR halved Feb->Apr, CPR 113->199)
    "knee_mult": 1.5,
    "marginal_cost_mult": 1.8,
    # Bengaluru market lift on referral coefficient etc. are idea-specific below
    "walkin_per_registered_visitor": round(B["totals"]["walk_in_visitors"] / B["totals"]["registered_visitors"], 4),
    "impression_frequency": 3.0,       # impressions per unique person reached (assumed)
    "day_visits_per_unique": round(sum(B["checkin_ops"]["unique_visitors_by_day"].values())
                                   / B["totals"]["verified_external_visitors"], 4),
}

# capacity (assumed venue: host campus ground + 2 auditoria under fire NOC)
CAPACITY = {
    "licensed_concurrent": 4_000,
    "turnover_per_day": 1.3,           # people cycle through: day footfall / peak concurrent (assumed)
    "days": 2,
    "scanner_lane_per_hour": 300,      # admissions per lane-hour (assumed)
    "peak_hour_share_of_day_admissions": None,  # filled from data below
}
day1 = B["checkin_ops"]["unique_visitors_by_day"]["2025-04-12"]
CAPACITY["peak_hour_share_of_day_admissions"] = round(B["checkin_ops"]["peak_admissions_per_hour"] / (
    B["checkin_ops"]["admission_records_verified"] * day1 / sum(B["checkin_ops"]["unique_visitors_by_day"].values())), 4)
CAPACITY["day_footfall_cap"] = int(CAPACITY["licensed_concurrent"] * CAPACITY["turnover_per_day"])
CAPACITY["unique_visitor_cap"] = int(CAPACITY["day_footfall_cap"] * CAPACITY["days"] / A["day_visits_per_unique"])

# ---------------------------------------------------------------- audiences
COLLEGES = 1_106
AVG_ENROL = 433
AUDIENCES = [
    {"id": "A1", "name": "Partner-college students (60 colleges <=45 min by metro/bus)",
     "size": 60 * 1_000, "size_basis": "ASSUMED 60 partner colleges x 1,000 students (Bengaluru colleges larger than the 433 state avg)",
     "channels": ["C04", "C01"], "priority": 1,
     "why": "Highest show-up in data (college partners 85.6%, CPV Rs 81); group decision = group attendance"},
    {"id": "A2", "name": "Friends of registrants (referral graph)",
     "size": None, "size_basis": "Grows with registrations: k referred registrations per registrant",
     "channels": ["C05"], "priority": 1,
     "why": "Cheapest CPR in data (Rs 54) and 78.6% show-up; cost only on verified attendance"},
    {"id": "A3", "name": "Other Bengaluru college students 18-24",
     "size": COLLEGES * AVG_ENROL - 60_000,
     "size_basis": "SOURCED 1,106 colleges x 433 avg enrolment = 4.79 lakh, minus A1",
     "channels": ["C01", "C02", "C03", "C06"], "priority": 2,
     "why": "Large but cold; paid/creator show-up only 50% in data, so reach them via ambassadors first"},
    {"id": "A4", "name": "Young tech professionals <=26 (tech parks, startup communities)",
     "size": int(1_000_000 * 0.20),
     "size_basis": "SOURCED 10 lakh tech workforce (CBRE) x ASSUMED 20% aged <=26",
     "channels": ["C07"], "priority": 3,
     "why": "Bengaluru-specific pool; community channel showed 82.5% show-up; test cell, Saturday-evening slot"},
    {"id": "A5", "name": "On-day walk-ins near venue",
     "size": None, "size_basis": f"DATA walk-ins = {A['walkin_per_registered_visitor']:.1%} of registered visitors",
     "channels": ["walk_in"], "priority": 4,
     "why": "Capture with QR at gate and metro signage; do not buy"},
]

# ---------------------------------------------------------------- channel plan (base)
# spend in INR, sums to ENVELOPE budget with idea overheads
CH_HIST = {cid: {"spend": c["spend_inr"], "cpl": c["cpl_inr"], "id_to_reg": c["identified_to_registered"],
                 "show": c["show_up_rate"], "imp_per_id": c["impressions"] / c["identified"],
                 "clk_per_id": c["clicks"] / c["identified"], "sess_per_id": c["landing_page_sessions"] / c["identified"],
                 "confirmed_final_share": c["registered_to_confirmed_final"]}
           for cid, c in CAMP.items()}

PLAN = {
    # idea -> channel spends and parameter changes
    "media": {"C01": 135_000, "C02": 55_000, "C03": 20_000, "C04": 175_000, "C06": 25_000, "C07": 70_000},
    "fixed": {   # non-media costs of ideas (INR)
        "I3_referral_rewards_platform": 20_000,      # + per-visitor reward below
        "I4_confirm_engine": 30_000,                 # WhatsApp BSP msgs, SMS, QR tickets, reminder ops
    },
    "referral_reward_per_verified_inr": 75,          # paid only when referred friend is verified at gate
}

IDEAS = {
    "I1": {"name": "Club Crew Passes", "channels": ["C04"], "hours": 260},
    "I3": {"name": "Show-up-gated referral loop", "channels": ["C05"], "hours": 120},
    "I2": {"name": "Ambassadors paid per verified visitor", "channels": ["C01"], "hours": 220},
    "I4": {"name": "Confirm-and-Arrive engine", "channels": ["all"], "hours": 140},
    "I5": {"name": "Tech-park After-Hours pass", "channels": ["C07"], "hours": 160},
}

SCEN = {
    "low": {"city_cost_index": 1.30, "marginal_cost_mult": 2.2, "referral_k": 0.14, "show_uplift": 0.00,
            "crew_show": 0.856, "amb_show": 0.75, "pro_id_to_reg": 0.65, "pro_show": 0.70, "walkin_mult": 1.0,
            "knee_mult": 1.25},
    "base": {"city_cost_index": A["city_cost_index"], "marginal_cost_mult": A["marginal_cost_mult"],
             "referral_k": 0.25, "show_uplift": 0.06, "crew_show": 0.86, "amb_show": 0.78,
             "pro_id_to_reg": 0.72, "pro_show": 0.75, "walkin_mult": 1.5, "knee_mult": A["knee_mult"]},
    "stretch": {"city_cost_index": 1.05, "marginal_cost_mult": 1.5, "referral_k": 0.35, "show_uplift": 0.10,
                "crew_show": 0.90, "amb_show": 0.82, "pro_id_to_reg": 0.80, "pro_show": 0.80, "walkin_mult": 2.0,
                "knee_mult": 2.0},
}
SHOW_CAP = 0.90

# Plan policy used when spend has to be cut (pay-on-result referral rewards overrun, or a smaller
# envelope in app/plan_model.py): cut the lowest-value spend first. Paid social is first, as on slide 2.
CUT_ORDER = ["C02", "C03", "C07", "C06", "C01", "C04"]
IDEA_CHANNEL = {"I1": "C04", "I2": "C01", "I5": "C07"}   # ideas that own a media line


def default_cfg():
    """Everything run() reads besides the scenario params. app/plan_model.py passes a modified copy;
    with these defaults the outputs are exactly the slide numbers."""
    return {"media": dict(PLAN["media"]), "fixed": dict(PLAN["fixed"]),
            "reward_per_verified_inr": PLAN["referral_reward_per_verified_inr"],
            "budget_inr": ENVELOPE["budget_inr"], "show_cap": SHOW_CAP,
            "walkin_rate": A["walkin_per_registered_visitor"], "capacity": dict(CAPACITY),
            "cut_order": list(CUT_ORDER)}


DEFAULT_CFG = default_cfg()


def identified_from_spend(cid, spend, p):
    """Piecewise-linear saturation: below knee at base CPL, above at marginal CPL."""
    h = CH_HIST[cid]
    cpl = h["cpl"] * p["city_cost_index"]
    knee = h["spend"] * p["knee_mult"]
    if spend <= knee:
        return spend / cpl
    return knee / cpl + (spend - knee) / (cpl * p["marginal_cost_mult"])


def run(p, active=("I1", "I3", "I2", "I4", "I5"), media=None, cfg=None):
    cfg = cfg or DEFAULT_CFG
    media = dict(media or cfg["media"])
    p = dict(p)
    show_cap = cfg["show_cap"]
    rows = {}
    # Ideas switched off fall back to the 2025 playbook for that channel at 2025 spend x knee? No:
    # off = channel run like 2025 (same spend, same rates). That makes the leave-one-out increment honest.
    if "I1" not in active:
        media["C04"] = CH_HIST["C04"]["spend"]
    if "I2" not in active:
        media["C01"] = CH_HIST["C01"]["spend"]
    if "I5" not in active:
        media["C07"] = CH_HIST["C07"]["spend"]
    uplift = p["show_uplift"] if "I4" in active else 0.0
    for cid, spend in media.items():
        h = CH_HIST[cid]
        ident = identified_from_spend(cid, spend, p)
        id_to_reg = h["id_to_reg"]
        show = h["show"]
        if cid == "C04" and "I1" in active:
            show = p["crew_show"]
        if cid == "C01" and "I2" in active:
            show = p["amb_show"]
        if cid == "C07" and "I5" in active:
            # professionals mixed with community groups; own rates (assumed), spend above 2025 goes to pros
            id_to_reg = p["pro_id_to_reg"]
            show = p["pro_show"]
        show = min(show_cap, show * (1 + uplift))
        reg = ident * id_to_reg
        rows[cid] = {"spend_inr": spend, "identified": ident, "registered": reg, "show_up": show,
                     "visitors": reg * show, "impressions": ident * h["imp_per_id"], "clicks": ident * h["clk_per_id"],
                     "sessions": ident * h["sess_per_id"]}
    # referral loop: k referred registrations per non-referral registration
    base_regs = sum(r["registered"] for r in rows.values())
    k = p["referral_k"] if "I3" in active else round(CAMP["C05"]["registered"] / (B["totals"]["registered_external"] - CAMP["C05"]["registered"]), 4)
    h5 = CH_HIST["C05"]
    reg5 = base_regs * k
    show5 = min(show_cap, h5["show"] * (1 + uplift))
    vis5 = reg5 * show5
    if "I3" in active:
        spend5 = cfg["fixed"]["I3_referral_rewards_platform"] + vis5 * cfg["reward_per_verified_inr"]
    else:
        spend5 = reg5 * CAMP["C05"]["cpr_inr"] * p["city_cost_index"]   # 2025 cost per registration
    ident5 = reg5 / h5["id_to_reg"]
    rows["C05"] = {"spend_inr": spend5, "identified": ident5, "registered": reg5, "show_up": show5, "visitors": vis5,
                   "impressions": ident5 * h5["imp_per_id"], "clicks": ident5 * h5["clk_per_id"], "sessions": ident5 * h5["sess_per_id"]}
    reg_vis = sum(r["visitors"] for r in rows.values())
    # on-day capture (metro-exit signage, gate QR quick-register) is part of I4; off = 2025 walk-in rate
    walk = reg_vis * cfg["walkin_rate"] * (p["walkin_mult"] if "I4" in active else 1.0)
    tot = {k2: sum(r[k2] for r in rows.values()) for k2 in ["spend_inr", "identified", "registered", "visitors",
                                                             "impressions", "clicks", "sessions"]}
    if "I4" in active:
        tot["spend_inr"] += cfg["fixed"]["I4_confirm_engine"]
    cap = cfg["capacity"]["unique_visitor_cap"]
    tot["walk_ins"] = walk
    tot["verified_visitors_uncapped"] = tot["visitors"] + walk
    tot["verified_visitors"] = min(tot["verified_visitors_uncapped"], cap)
    tot["capacity_bound"] = tot["verified_visitors_uncapped"] > cap
    return rows, tot


def cut_spend(media, over, active, order=CUT_ORDER):
    """Remove `over` rupees from media, lowest-value line first. Lines whose idea is off are skipped
    (run() pins them at 2025 spend). Returns what could not be cut."""
    for cid in order:
        if over <= 0:
            break
        idea = next((i for i, c in IDEA_CHANNEL.items() if c == cid), None)
        if cid not in media or (idea and idea not in active):
            continue
        new = max(0.0, media[cid] - over)
        over -= media[cid] - new
        media[cid] = new
    return over


def run_budgeted(p, active=("I1", "I3", "I2", "I4", "I5"), cfg=None):
    """Referral rewards are pay-on-result; if they push spend over budget, paid social (C02) is cut
    by the overage (the pre-agreed funding rule), then the next line in CUT_ORDER, so no scenario
    exceeds the envelope (unless fixed costs alone exceed it)."""
    cfg = cfg or DEFAULT_CFG
    media = dict(cfg["media"])
    for _ in range(50):
        rows, tot = run(p, active, media, cfg)
        over = tot["spend_inr"] - cfg["budget_inr"]
        if over <= 0.5:
            break
        cut_spend(media, over, active, cfg["cut_order"])
    return rows, tot, media


def rnd(rows, tot):
    R = {c: {k: (round(v) if isinstance(v, float) and k not in ("show_up",) else (round(v, 4) if k == "show_up" else v))
             for k, v in r.items()} for c, r in rows.items()}
    T = {k: (round(v) if isinstance(v, float) else v) for k, v in tot.items()}
    return R, T


def summarize(rows, tot, active=("I1", "I3", "I2", "I4", "I5"), cfg=None):
    """Rounded per-channel rows + integer-consistent totals and venue/gate operations figures."""
    cfg = cfg or DEFAULT_CFG
    cap = cfg["capacity"]
    R, T = rnd(rows, tot)
    T["spend_inr"] = sum(r["spend_inr"] for r in R.values()) + (cfg["fixed"]["I4_confirm_engine"] if "I4" in active else 0)
    T["registered"] = sum(r["registered"] for r in R.values())
    T["identified"] = sum(r["identified"] for r in R.values())
    T["registered_visitors"] = sum(r["visitors"] for r in R.values())
    T["walk_ins"] = round(tot["walk_ins"])
    T["verified_visitors_uncapped"] = T["registered_visitors"] + T["walk_ins"]
    T["verified_visitors"] = min(T["verified_visitors_uncapped"], cap["unique_visitor_cap"])
    T["impressions"] = sum(r["impressions"] for r in R.values())
    T["clicks"] = sum(r["clicks"] for r in R.values())
    T["sessions"] = sum(r["sessions"] for r in R.values())
    T.pop("visitors", None)
    T["capacity_bound"] = T["verified_visitors_uncapped"] > cap["unique_visitor_cap"]
    T["capacity_utilisation"] = round(T["verified_visitors"] / cap["unique_visitor_cap"], 4)
    T["est_unique_reach"] = round(T["impressions"] / A["impression_frequency"])
    T["show_up_registered"] = round(T["registered_visitors"] / T["registered"], 4) if T["registered"] else None
    T["cpr_inr"] = round(T["spend_inr"] / T["registered"], 1) if T["registered"] else None
    T["cpv_inr"] = round(T["spend_inr"] / T["verified_visitors"], 1) if T["verified_visitors"] else None
    T["reserve_inr"] = cfg["budget_inr"] - T["spend_inr"]
    T["day_visits"] = round(T["verified_visitors"] * A["day_visits_per_unique"])
    T["peak_day_footfall"] = round(T["day_visits"] * day1 / sum(B["checkin_ops"]["unique_visitors_by_day"].values()))
    T["peak_hour_admissions"] = round(T["peak_day_footfall"] * cap["peak_hour_share_of_day_admissions"])
    T["scanner_lanes_needed"] = -(-T["peak_hour_admissions"] // cap["scanner_lane_per_hour"])
    return R, T


def baseline_2025_playbook(p, cfg=None):
    """2025 channel mix and rates at Rs 3L in Bengaluru, no new ideas."""
    scale = 300_000 / B["totals"]["spend_inr"]
    base0_media = {cid: round(CH_HIST[cid]["spend"] * scale) for cid in PLAN["media"]}
    rows0, tot0 = run(dict(p), active=(), media=base0_media, cfg=cfg)
    # rerun with channels as 2025 rates but scaled spend (run() resets C01/C04/C07 to 2025 spend when ideas off)
    return {"media": base0_media, "verified_visitors": round(tot0["verified_visitors"]),
            "registered": round(tot0["registered"]), "spend_inr": round(tot0["spend_inr"]),
            "note": "2025 channel mix and rates, Bengaluru cost index, no new ideas"}


CONFIDENCE = {"I1": 0.8, "I3": 0.7, "I2": 0.75, "I4": 0.7, "I5": 0.45}
CONFIDENCE_WHY = {"I1": "Strongest 2025 channel on show-up (85.6%) and CPV (Rs 81); group mechanic untested",
                  "I3": "Referrals had lowest CPR (Rs 54); k=0.25 vs 0.14 observed is the main bet",
                  "I2": "2025 ambassadors: 520 regs, 75% show-up; pay-per-visit incentive untested",
                  "I4": "Never-confirmed registrants showed 0% in 2025; +6% show-up lift and 1.5x walk-in capture are assumed",
                  "I5": "New audience, no 2025 data for professionals; community proxy only"}
HOUR_VALUE = 1_000   # INR per team-hour (assumed opportunity cost)


def prioritize(p, active=("I1", "I3", "I2", "I4", "I5"), media=None, cfg=None):
    """Leave-one-out increments and CIVR ranks for the active ideas (unbudgeted base run, as on slide 2).
    Ideas that are switched off get an add-one-in increment instead and no rank."""
    allI = tuple(i for i in IDEAS if i in active)
    run_full = run(p, allI, media, cfg)[1]
    full = run_full["verified_visitors_uncapped"]
    inc = {}
    for i in allI:
        wo = run(p, active=tuple(x for x in allI if x != i), media=media, cfg=cfg)[1]
        inc[i] = {"incremental_visitors": round(full - wo["verified_visitors_uncapped"]),
                  "incremental_spend_inr": round(run_full["spend_inr"] - wo["spend_inr"])}
    none = run(p, active=(), media=media, cfg=cfg)[1]
    total_inc = full - none["verified_visitors_uncapped"]
    overlap = sum(v["incremental_visitors"] for v in inc.values()) - total_inc
    prio = []
    for i, meta in IDEAS.items():
        if i not in allI:
            continue
        cost = inc[i]["incremental_spend_inr"]
        ru = (cost + meta["hours"] * HOUR_VALUE) / 100_000
        civr = CONFIDENCE[i] * inc[i]["incremental_visitors"] / ru
        prio.append({"idea": i, "name": meta["name"], "incremental_visitors": inc[i]["incremental_visitors"],
                     "incremental_spend_inr": cost, "team_hours": meta["hours"], "confidence": CONFIDENCE[i],
                     "confidence_why": CONFIDENCE_WHY[i], "resource_units": round(ru, 2),
                     "civr": round(civr), "cost_per_incremental_visitor": round(cost / inc[i]["incremental_visitors"]) if inc[i]["incremental_visitors"] else None})
    prio.sort(key=lambda x: -x["civr"])
    for n, x in enumerate(prio, 1):
        x["rank"] = n
    off = []
    for i, meta in IDEAS.items():
        if i in allI:
            continue
        w = run(p, active=allI + (i,), media=media, cfg=cfg)[1]
        off.append({"idea": i, "name": meta["name"], "active": False,
                    "incremental_visitors_if_on": round(w["verified_visitors_uncapped"] - full),
                    "incremental_spend_inr_if_on": round(w["spend_inr"] - run_full["spend_inr"]),
                    "team_hours": meta["hours"], "confidence": CONFIDENCE[i], "confidence_why": CONFIDENCE_WHY[i]})
    out = {"framework": "CIVR = confidence x incremental verified visitors / resource units; "
                        "1 resource unit = Rs 1L of incremental spend or 100 team-hours (Rs 1,000/hour)",
           "ideas": prio, "sum_of_leave_one_out": sum(v["incremental_visitors"] for v in inc.values()),
           "total_increment_all_ideas": round(total_inc),
           "overlap_or_synergy": round(overlap),
           "all_ideas_off_visitors": round(none["verified_visitors_uncapped"]),
           "all_ideas_off_spend_inr": round(none["spend_inr"]),
           "hours_used": sum(m["hours"] for i, m in IDEAS.items() if i in allI),
           "hours_available": ENVELOPE["team_hours_available"]}
    if off:
        out["ideas_off"] = off
    return out


SENS_SPEC = {
    "Show-up uplift from confirm engine (0% / +6% / +12%)": ("show_uplift", 0.0, 0.12),
    "Referral coefficient k (0.14 / 0.25 / 0.35)": ("referral_k", 0.14, 0.35),
    "Bengaluru cost index on CPL (1.30 / 1.15 / 1.00)": ("city_cost_index", 1.30, 1.00),
    "Saturation: marginal cost mult (2.4 / 1.8 / 1.3)": ("marginal_cost_mult", 2.4, 1.3),
    "Saturation knee x 2025 spend (1.0 / 1.5 / 2.0)": ("knee_mult", 1.0, 2.0),
    "Crew-pass show-up (0.78 / 0.86 / 0.90)": ("crew_show", 0.78, 0.90),
}


def sensitivity(p, active=("I1", "I3", "I2", "I4", "I5"), media=None, cfg=None):
    """One variable at a time around p, before the venue cap."""
    full = run(p, active, media, cfg)[1]["verified_visitors_uncapped"]
    sens = []
    for label, (key, lo, hi) in SENS_SPEC.items():
        vals = []
        for v in (lo, hi):
            q = dict(p); q[key] = v
            vals.append(round(run(q, active, media, cfg)[1]["verified_visitors_uncapped"]))
        sens.append({"variable": label, "key": key, "low_value": lo, "high_value": hi,
                     "visitors_low": vals[0], "visitors_high": vals[1], "swing": abs(vals[1] - vals[0])})
    sens.sort(key=lambda x: -x["swing"])
    return {"base_uncapped": round(full), "rows": sens}


def pace_checkpoints(base_registered):
    """Registration checkpoints (Saturdays before the event) from the 2025 pace curve."""
    import datetime as dt
    ev = dt.date(2027, 2, 20)
    checkpoints = []
    for w in [8, 6, 4, 2, 1]:
        # cum_share at bucket w = share registered with >= 7*w days before
        share_by = 1 - sum(c["registrations"] for c in B["pace_curve"] if c["weeks_before_event"] < w) / B["totals"]["registered_external"]
        d = ev - dt.timedelta(days=7 * w)
        checkpoints.append({"date": d.isoformat(), "weeks_before": w, "cum_share_2025": round(share_by, 4),
                            "registrations_target": round(base_registered * share_by)})
    return checkpoints


def main():
    out = {"envelope": ENVELOPE, "assumptions": A, "capacity": CAPACITY, "audiences": AUDIENCES,
           "sources": {k: {"fact": v[0], "url": v[1]} for k, v in SOURCES.items()}, "scenarios": {}}

    out["plan"] = PLAN

    for name, p in SCEN.items():
        rows, tot, _media = run_budgeted(p)
        R, T = summarize(rows, tot)
        out["scenarios"][name] = {"params": p, "channels": R, "totals": T}

    # ---------------- baseline: 2025 playbook in Bengaluru at Rs 3L (same mix) ----------------
    out["baseline_2025_playbook"] = baseline_2025_playbook(SCEN["base"])

    # ---------------- leave-one-out increments (base) + CIVR ----------------
    out["prioritization"] = prioritize(SCEN["base"])

    # ---------------- sensitivity (base, one at a time) ----------------
    out["sensitivity"] = sensitivity(SCEN["base"])

    # ---------------- weekly pace checkpoints (from 2025 pace curve) ----------------
    checkpoints = pace_checkpoints(out["scenarios"]["base"]["totals"]["registered"])
    out["pace_checkpoints"] = checkpoints

    (OUT / "model.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    for n in SCEN:
        t = out["scenarios"][n]["totals"]
        print(n, {k: t[k] for k in ["spend_inr", "identified", "registered", "registered_visitors", "walk_ins", "verified_visitors",
                                     "verified_visitors_uncapped", "show_up_registered", "cpr_inr", "cpv_inr", "reserve_inr",
                                     "est_unique_reach", "peak_day_footfall", "peak_hour_admissions", "scanner_lanes_needed"]})
        print("   ", {c: (r["spend_inr"], r["identified"], r["registered"], r["visitors"]) for c, r in out["scenarios"][n]["channels"].items()})
    print("capacity", CAPACITY)
    print("baseline", out["baseline_2025_playbook"])
    print(json.dumps(out["prioritization"], indent=1))
    print(json.dumps(out["sensitivity"], indent=1))
    print(checkpoints)


if __name__ == "__main__":
    main()
