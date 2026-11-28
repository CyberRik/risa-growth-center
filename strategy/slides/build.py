"""Builds strategy/slides/slides.html from strategy/out/model.json + benchmarks.json, then prints it
to deliverables/Ritankar_Mondal_RISA_Growth_APM.pdf with headless Chrome and renders PNG previews.

Run: .venv/Scripts/python.exe strategy/slides/build.py
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "strategy" / "out"
SL = ROOT / "strategy" / "slides"
M = json.loads((OUT / "model.json").read_text(encoding="utf-8"))
B = json.loads((OUT / "benchmarks.json").read_text(encoding="utf-8"))
PDF = ROOT / "deliverables" / "Ritankar_Mondal_RISA_Growth_APM.pdf"
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

S = M["scenarios"]
LO, BA, ST = S["low"]["totals"], S["base"]["totals"], S["stretch"]["totals"]
CH = S["base"]["channels"]
CAP = M["capacity"]
T25 = B["totals"]
C25 = {c["campaign_id"]: c for c in B["campaigns"]}
PR = {x["idea"]: x for x in M["prioritization"]["ideas"]}
SENS = M["sensitivity"]["rows"]
PACE = {c["weeks_before"]: c for c in M["pace_checkpoints"]}
BASE0 = M["baseline_2025_playbook"]


def _half_up(v):
    # Python's round() is banker's rounding (round(80.5) == 80); slides use the usual half-up rule
    import math
    return int(math.floor(v + 0.5))


def n(v):
    return f"{_half_up(v):,}"


def inr(v):
    return f"₹{_half_up(v):,}"


def lakh(v, d=2):
    return f"₹{v / 100000:.{d}f}L"


def pct(v, d=0):
    return f"{v * 100:.{d}f}%"


def tag(t):
    return f'<span class="tg tg-{t.lower()}">{t}</span>'


D, Sx, A = tag("D"), tag("S"), tag("A")

# ---------------------------------------------------------------- derived numbers
marg_cpv = (BA["spend_inr"] - BASE0["spend_inr"]) / (BA["verified_visitors"] - BASE0["verified_visitors"])
crews_total = round(CH["C04"]["registered"] / 10)
crews_gate = round(crews_total * PACE[6]["cum_share_2025"])
amb_rate = CH["C01"]["registered"] / 120 / 11
ctr_feb = next(x for x in B["monthly_by_campaign"]["C02"] if x["month"] == "2025-02")
ctr_mar = next(x for x in B["monthly_by_campaign"]["C02"] if x["month"] == "2025-03")
c04_mar = next(x for x in B["monthly_by_campaign"]["C04"] if x["month"] == "2025-03")
pace_gate = PACE[4]
k25 = C25["C05"]["registered"] / (T25["registered_external"] - C25["C05"]["registered"])
lost_unconf = T25["status_final"]["interested"] + T25["status_final"]["waitlisted"]
qe = B["question_effect"]
ne = B["nurture_effect"]
lead_success = [x for x in B["show_up_by_lead_time"]]
top3 = SENS[:3]
pool_people = sum(a["size"] for a in M["audiences"] if a.get("size"))
pool_share = BA["verified_visitors"] / pool_people
cap90 = round(CAP["unique_visitor_cap"] * 0.9)
import sys
sys.path.insert(0, str(ROOT / "strategy"))
import model as _model  # noqa: E402
import tempfile  # noqa: E402
sys.path.insert(0, str(ROOT))
from app import db as _adb, etl as _etl, metrics as _am  # noqa: E402
_gc = _adb.get_conn(str(Path(tempfile.mkdtemp()) / "asof.db"))
_adb.ensure_schema(_gc)
_etl.run_etl(_adb.DEFAULT_XLSX, _gc, actor="system")
REC31 = {r["campaign_id"]: r for r in _am.recommendations(_gc, "2025-03-31")}
DIAG31 = {(d["kind"], d["campaign_id"]): d["evidence"] for d in _am.diagnostics(_gc, "2025-03-31")}
_gc.close()
ps_decay = DIAG31[("ctr_decay", "C02")]
ps_marg = DIAG31[("rising_marginal_cost", "C02")]
_p = dict(_model.SCEN["base"]); _p["referral_k"] = 0.17
k_drop = _model.run(_model.SCEN["base"])[1]["verified_visitors_uncapped"] - _model.run(_p)[1]["verified_visitors_uncapped"]

# ---------------------------------------------------------------- slide 1 blocks
fun_rows = [
    ("Est. unique people reached", f"{n(T25['impressions'] / 3)}", n(LO["est_unique_reach"]), n(BA["est_unique_reach"]), n(ST["est_unique_reach"]), A, "impressions ÷ 3 frequency"),
    ("Impressions (anonymous events)", n(T25["impressions"]), n(LO["impressions"]), n(BA["impressions"]), n(ST["impressions"]), D, "2025 impressions per identified person, by channel"),
    ("Identified people", n(T25["identified_external"]), n(LO["identified"]), n(BA["identified"]), n(ST["identified"]), D, "spend ÷ (2025 CPL × city index), saturating"),
    ("Registered", n(T25["registered_external"]), n(LO["registered"]), n(BA["registered"]), n(ST["registered"]), D, "2025 identified→registered by channel"),
    ("Show-up of registered", pct(T25["show_up_rate_registered"], 1), pct(LO["show_up_registered"], 1), pct(BA["show_up_registered"], 1), pct(ST["show_up_registered"], 1), D, "2025 channel show-up, mix + idea lift"),
    ("Registered verified visitors", n(T25["registered_visitors"]), n(LO["registered_visitors"]), n(BA["registered_visitors"]), n(ST["registered_visitors"]), D, "admitted + verified at gate"),
    ("Walk-ins (verified, unregistered)", n(T25["walk_in_visitors"]), n(LO["walk_ins"]), n(BA["walk_ins"]), n(ST["walk_ins"]), D, f"{pct(M['assumptions']['walkin_per_registered_visitor'],1)} of reg. visitors × capture"),
]
fun_total = ("Verified attendees", n(T25["verified_external_visitors"]), n(LO["verified_visitors"]), n(BA["verified_visitors"]), n(ST["verified_visitors"]))
fun_cost = [
    ("Spend", lakh(T25["spend_inr"]), lakh(LO["spend_inr"]), lakh(BA["spend_inr"]), lakh(ST["spend_inr"])),
    ("Cost per registration", inr(T25["cpr_inr"]), inr(LO["cpr_inr"]), inr(BA["cpr_inr"]), inr(ST["cpr_inr"])),
    ("Cost per verified attendee", inr(T25["cpv_inr_all_visitors"]), inr(LO["cpv_inr"]), inr(BA["cpv_inr"]), inr(ST["cpv_inr"])),
]


def funnel_html():
    h = ['<table class="t funnel"><thead><tr><th>Funnel stage</th><th class="r">2025 actual</th><th class="r">Low</th>'
         '<th class="r hb">Base</th><th class="r">Stretch</th><th>Basis</th></tr></thead><tbody>']
    for lab, a, lo, ba, st, tg, basis in fun_rows:
        h.append(f'<tr><td>{lab}</td><td class="r">{a}</td><td class="r">{lo}</td><td class="r hb">{ba}</td><td class="r">{st}</td><td class="mu">{tg} {basis}</td></tr>')
    lab, a, lo, ba, st = fun_total
    h.append(f'<tr class="tot"><td>{lab}</td><td class="r">{a}</td><td class="r">{lo}</td><td class="r hb">{ba}</td><td class="r">{st}</td><td class="mu">capped at venue limit {n(CAP["unique_visitor_cap"])}</td></tr>')
    for lab, a, lo, ba, st in fun_cost:
        h.append(f'<tr class="cost"><td>{lab}</td><td class="r">{a}</td><td class="r">{lo}</td><td class="r hb">{ba}</td><td class="r">{st}</td><td></td></tr>')
    h.append("</tbody></table>")
    return "".join(h)


CH_LABEL = {"C04": "Club Crew Passes (college partners)", "C01": "Ambassadors, paid per verified visit",
            "C05": "Referral loop, show-up gated", "C07": "Tech-park and community After-Hours",
            "C06": "Organic search and SEO", "C02": "Paid social, retargeting only", "C03": "Creators, capped"}
ORDER = ["C04", "C01", "C05", "C07", "C06", "C02", "C03"]


def channel_html():
    h = ['<table class="t ch"><thead><tr><th>Base plan by channel</th><th class="r">Spend</th><th class="r">Identified</th>'
         '<th class="r">Registered</th><th class="r">Show-up</th><th class="r">Visitors</th><th class="r">CPV</th><th class="r">2025 CPV</th></tr></thead><tbody>']
    for c in ORDER:
        r = CH[c]
        h.append(f'<tr><td>{CH_LABEL[c]}</td><td class="r">{lakh(r["spend_inr"])}</td><td class="r">{n(r["identified"])}</td>'
                 f'<td class="r">{n(r["registered"])}</td><td class="r">{pct(r["show_up"])}</td><td class="r">{n(r["visitors"])}</td>'
                 f'<td class="r">{inr(r["spend_inr"] / r["visitors"])}</td><td class="r mu">{inr(C25[c]["cpv_inr"])}</td></tr>')
    h.append(f'<tr class="cost"><td>Confirm-and-Arrive engine (all channels)</td><td class="r">{lakh(30000)}</td><td colspan="6" class="mu">lifts show-up 6% relative and walk-in capture 1.5×; {n(BA["walk_ins"])} walk-ins</td></tr>')
    h.append("</tbody></table>")
    return "".join(h)


AUD = [
    ("Partner-college students", "60,000", A, "60 colleges within 45 min by metro or bus × 1,000", "1", "Partners showed 85.6% show-up and ₹81 CPV in 2025"),
    ("Friends of registrants", "k × regs", D, f"k = {M['scenarios']['base']['params']['referral_k']} vs {k25:.2f} in 2025", "1", "Cheapest registrations in 2025 (₹54), 78.6% show-up"),
    ("Other Bengaluru students, 18 to 24", n(M["audiences"][2]["size"]), Sx, "1,106 colleges × 433 avg enrolment, less partners", "2", "Large but cold; paid show-up was 50%, so reach via peers"),
    ("Tech professionals aged 26 or under", "200,000", Sx, "10 lakh tech workforce (CBRE) × 20% [A]", "3", "Bengaluru-only pool; test cell for a Saturday-night pass"),
    ("Walk-ins near the venue", f"{pct(M['assumptions']['walkin_per_registered_visitor'],1)}", D, "of registered visitors in 2025", "4", "Capture at metro exit and gate; never buy"),
]


def aud_html():
    h = ['<table class="t aud"><thead><tr><th>Audience</th><th class="r">Size</th><th>Basis</th><th class="c">Pri.</th></tr></thead><tbody>']
    for name, size, tg, basis, pri, why in AUD:
        h.append(f'<tr><td><b>{name}</b><div class="why">{why}</div></td><td class="r">{size}</td><td class="mu">{tg} {basis}</td><td class="c">{pri}</td></tr>')
    h.append("</tbody></table>")
    return "".join(h)


def ruler_html():
    cap = CAP["unique_visitor_cap"]
    W = 100.0
    pts = [("2025 actual", T25["verified_external_visitors"], "k25"), ("Low", LO["verified_visitors"], "klo"),
           ("Base", BA["verified_visitors"], "kba"), ("Stretch", ST["verified_visitors"], "kst")]
    marks = []
    for lab, v, cls in pts:
        x = v / 8000 * W
        marks.append(f'<div class="mk {cls}" style="left:{x:.2f}%"><span class="mv">{n(v)}</span><span class="ml">{lab}</span></div>')
    capx = cap / 8000 * W
    ticks = "".join(f'<div class="tk" style="left:{v/8000*100:.2f}%"><span>{v//1000}k</span></div>' for v in range(0, 8001, 1000))
    return (f'<div class="ruler"><div class="bar"><div class="fill" style="width:{BA["verified_visitors"]/8000*100:.2f}%"></div>'
            f'<div class="fill2" style="left:{BA["verified_visitors"]/8000*100:.2f}%;width:{(ST["verified_visitors"]-BA["verified_visitors"])/8000*100:.2f}%"></div>'
            f'<div class="cap" style="left:{capx:.2f}%"><span>Venue limit {n(cap)}</span></div></div>{"".join(marks)}<div class="ticks">{ticks}</div></div>')


slide1 = f"""
<section class="slide s1">
  <header class="top"><div><b>Ritankar Mondal</b>, IIT Madras &middot; RISA Growth APM, Challenge A: attendee growth</div><div class="links">Live product <a href="https://rik0411-risa-growth-center.hf.space">rik0411-risa-growth-center.hf.space</a> &middot; Code + README <a href="https://github.com/CyberRik/risa-growth-center">github.com/CyberRik/risa-growth-center</a></div><div class="pg">1 / 3</div></header>
  <div class="q">How high can you aim?</div>
  <h1>CampusFest Bengaluru, 20 and 21 Feb 2027: we aim for {n(BA['verified_visitors'])} verified attendees on ₹6L and stretch to {n(ST['verified_visitors'])}, 3× last year. Above {n(CAP['unique_visitor_cap'])} the venue, not demand, is the limit.</h1>
  <div class="g1">
    <div class="colA">
      <h3>Why Bengaluru</h3>
      <p class="city">The densest student city in India: <b>1,106 colleges</b> in Bengaluru Urban, the most of any district {Sx}, plus a <b>10 lakh+ tech workforce</b> {Sx} that gives us a young audience no other city has at this scale. Namma Metro carries 7.6 to 10 lakh riders a day {Sx}, so a metro-linked venue makes arrival cheap. Late February is dry and falls before even-semester exams {A}.</p>
      <h3>Who we target, in priority order</h3>
      {aud_html()}
    </div>
    <div class="colB">
      <h3>Funnel model: reach to verified attendee, 12 weeks, ₹6.0L budget</h3>
      {funnel_html()}
      {channel_html()}
    </div>
    <div class="colC">
      <h3>Target against the capacity ceiling</h3>
      {ruler_html()}
      <p class="capm">Venue limit {A}: {n(CAP['licensed_concurrent'])} licensed concurrent × {CAP['turnover_per_day']} turnover × {CAP['days']} days ÷ {M['assumptions']['day_visits_per_unique']} day-visits per person {D} = <b>{n(CAP['unique_visitor_cap'])} unique</b>. Stretch peak hour ≈ {n(ST['peak_hour_admissions'])} admissions, so 4 scanner lanes at 300/hour; 2025 peaked at 400/hour {D}.</p>
      <h3>Why believe the number</h3>
      <ul class="pts">
        <li>Every conversion rate is a 2025 channel rate {D}; we change the mix, not the physics. Base show-up {pct(BA['show_up_registered'])} is below partners' 85.6% in 2025.</li>
        <li>The extra ₹3L buys attendees at <b>{inr(marg_cpv)} each</b>, below 2025's average {inr(T25['cpv_inr_all_visitors'])}: rerunning the 2025 mix at {lakh(BASE0['spend_inr'], 1)} gives only {n(BASE0['verified_visitors'])}.</li>
        <li>Saturation is priced in: beyond 1.5× 2025 spend a channel costs 1.8× more per lead {A}, set from paid social's CTR fall of {pct(1-ctr_mar['ctr']/ctr_feb['ctr'])} in one month {D}.</li>
        <li>Base needs only {pct(pool_share, 1)} of the {pool_people / 100000:.1f} lakh addressable pool to attend; Bengaluru fests already draw 10,000 to 15,000 {Sx}.</li>
      </ul>
      <h3>What moves the outcome most</h3>
      <table class="t sens"><tbody>
        {''.join(f'<tr><td>{r["variable"].split(" (")[0]}</td><td class="r">{n(r["visitors_low"])} to {n(r["visitors_high"])}</td></tr>' for r in top3)}
      </tbody></table>
    </div>
  </div>
  <footer class="ft"><span>{D} CampusFest 2025 dataset (deduplicated, latest status, admitted + verified external only)</span><span>{Sx} public source, listed in docs/STRATEGY.md</span><span>{A} assumption, tested in sensitivity</span><span>Low case leaves {lakh(LO['reserve_inr'])} unreleased because gates fail</span></footer>
</section>
"""

# ---------------------------------------------------------------- slide 2
WEEKS = ["30 Nov", "7 Dec", "14 Dec", "21 Dec", "28 Dec", "4 Jan", "11 Jan", "18 Jan", "25 Jan", "1 Feb", "8 Feb", "15 Feb"]
GANTT = {  # (start_week, end_week, kind) 1-indexed inclusive; kind: prep|live|test
    "I1": [(1, 2, "prep"), (3, 11, "live")],
    "I2": [(1, 2, "prep"), (2, 12, "live")],
    "I3": [(2, 3, "prep"), (4, 12, "live")],
    "I4": [(1, 1, "prep"), (2, 12, "live")],
    "I5": [(1, 3, "test"), (4, 11, "live")],
}
IDEA_TXT = {
    "I1": ("Club Crew Passes",
           f"Clubs at 60 partner colleges register crews of 10. Crew perks (front-zone entry, a showcase slot, crew photo wall) unlock only if 70% of the crew is verified at the gate.",
           f"College partners had the best 2025 show-up (85.6%) and CPV (₹81) {D}, and got cheaper as they scaled: March CPR ₹{c04_mar['cpr_inr']:.0f} vs ₹114 in Feb {D}. Groups decide and travel together.",
           f"A/B by college: perk-gated crews vs plain group link at 10 colleges each for 2 weeks.",
           "Crews signed, names filled per crew, crew confirm rate, crew show-up"),
    "I2": ("Ambassadors paid per verified visitor",
           f"120 ambassadors, ₹500 kit stipend plus ₹40 per friend verified at the gate (not per sign-up), weekly leaderboard in the Growth Center.",
           f"2025 ambassadors drove 520 registrations at 75% show-up {D}; paying on attendance removes the incentive for junk sign-ups that inflate registration but not footfall.",
           "Pay-per-visit vs pay-per-registration across two matched ambassador cohorts, 3 weeks.",
           "Active share, regs per ambassador per week, show-up of their leads"),
    "I3": ("Show-up-gated referral loop",
           f"After registering, each person gets a crew link: 3 friends verified at the gate earns a food voucher and fast-lane entry. Reward fires only on verified check-in.",
           f"Referrals were the cheapest 2025 channel (₹54 per registration, ₹69 per visitor) {D} at k = {k25:.2f} referred per other registrant; we target k = 0.25 {A}.",
           "Reward type A/B (food voucher vs fast lane), random by registrant.",
           "k (referred regs ÷ other regs), share rate, referred show-up"),
    "I4": ("Confirm-and-Arrive engine",
           "WhatsApp confirm in 24 h, reconfirm at T-7 and T-1 with one-tap release to the waitlist, metro route and QR ticket, quick-register at the metro exit and gate.",
           f"In 2025 every never-confirmed registrant was a no-show: {lost_unconf} stuck as interested or waitlisted {D}. Registrants who asked a question showed up {pct(qe['show_up_asked_question'])} vs {pct(qe['show_up_no_question'])} {D}. Email opens made no difference ({pct(ne['show_up_opened'])} vs {pct(ne['show_up_not_opened'])}) {D}, so we move to WhatsApp.",
           "10% randomized holdout gets email only; compare confirm rate weekly and show-up on the day.",
           "72 h confirm rate, T-1 reconfirm, opt-outs, waitlist releases"),
    "I5": ("Tech-park After-Hours pass",
           "A Saturday 6 to 10 pm pass for young professionals, sold through 25 startup communities and coworking spaces in Koramangala, HSR and the ORR belt.",
           f"Unique to Bengaluru (10 lakh tech workers {Sx}). Community groups showed 82.5% show-up in 2025 {D}, but professionals are unproven, hence low confidence.",
           "₹15k pilot in 2 clusters for 3 weeks before any scale-up.",
           "CPR, lead-to-registration, Saturday-slot sell-through"),
}


def gantt(i):
    cells = []
    for w in range(1, 13):
        k = ""
        for s, e, kind in GANTT[i]:
            if s <= w <= e:
                k = kind
        cells.append(f'<span class="gw {k}"></span>')
    return f'<div class="gt">{"".join(cells)}</div>'


def ideas_html():
    h = ['<table class="t ideas"><thead><tr><th class="c">Rank</th><th>Idea and concept</th><th>Why it can work (evidence)</th>'
         '<th class="r">+Attendees</th><th class="r">+Spend vs 2025</th><th class="r">Team h</th><th class="r">Conf.</th><th class="r">CIVR</th>'
         f'<th class="gth"><div class="gt hd">{"".join(f"<span>{w.split()[0]}<br>{w.split()[1]}</span>" for w in WEEKS)}</div></th><th>Test, then KPIs</th></tr></thead><tbody>']
    for x in M["prioritization"]["ideas"]:
        i = x["idea"]
        name, concept, why, test, kpi = IDEA_TXT[i]
        h.append(f'<tr><td class="c rk">{x["rank"]}</td><td><b>{name}</b><div class="why">{concept}</div></td><td class="ev">{why}</td>'
                 f'<td class="r big">{n(x["incremental_visitors"])}</td><td class="r">{lakh(x["incremental_spend_inr"])}</td><td class="r">{x["team_hours"]}</td>'
                 f'<td class="r">{x["confidence"]:.2f}</td><td class="r b">{x["civr"]}</td><td>{gantt(i)}</td>'
                 f'<td class="ev">{test}<div class="kpi">{kpi}</div></td></tr>')
    h.append("</tbody></table>")
    return "".join(h)


P = M["prioritization"]
budget_rows = [(CH_LABEL[c], CH[c]["spend_inr"]) for c in ORDER] + [("Confirm-and-Arrive engine", 30000), ("Unallocated buffer", BA["reserve_inr"])]
budget_html = '<table class="t bud"><tbody>' + "".join(
    f'<tr><td>{a}</td><td class="r">{lakh(v)}</td><td class="r mu">{pct(v / 600000)}</td></tr>' for a, v in budget_rows) + \
    f'<tr class="tot"><td>Total envelope</td><td class="r">{lakh(sum(v for _, v in budget_rows))}</td><td class="r">100%</td></tr></tbody></table>'

slide2 = f"""
<section class="slide s2">
  <header class="top"><div><b>Ritankar Mondal</b>, IIT Madras</div><div class="links">Live product <a href="https://rik0411-risa-growth-center.hf.space">rik0411-risa-growth-center.hf.space</a> &middot; Code + README <a href="https://github.com/CyberRik/risa-growth-center">github.com/CyberRik/risa-growth-center</a></div><div class="pg">2 / 3</div></header>
  <div class="q">Where will you place your bets?</div>
  <h1>Buy attendance, not attention: three of five bets turn groups that already show up into {n(PR['I1']['incremental_visitors'] + PR['I2']['incremental_visitors'] + PR['I3']['incremental_visitors'])} extra attendees, and broad paid reach gets cut to a retargeting floor.</h1>
  <div class="frame">
    <p class="fw"><b>Ranking rule, CIVR</b> = confidence × incremental verified attendees ÷ resource units, where 1 unit = ₹1L of incremental spend or 100 team-hours (valued at ₹1,000/h {A}). Incremental attendees are leave-one-out from the base model: switch one idea off, rerun, take the difference. Ideas overlap, so the five standalone increments ({n(P['sum_of_leave_one_out'])}) exceed the joint lift of all five ({n(P['total_increment_all_ideas'])}) by {n(P['overlap_or_synergy'])}: referrals ride on crew and ambassador registrations, and the confirm engine multiplies everyone's show-up. Team load {P['hours_used']} of {P['hours_available']} available hours.</p>
  </div>
  {ideas_html()}
  <div class="legend"><span class="gw prep"></span> set-up <span class="gw test"></span> pilot gate <span class="gw live"></span> live, 12 weeks from 30 Nov 2026 to the event on 20 Feb 2027</div>
  <div class="g2">
    <div>
      <h3>₹6.0L envelope (base case)</h3>
      {budget_html}
    </div>
    <div>
      <h3>Double down</h3>
      <p><b>Crew passes and ambassadors</b> get 52% of the budget and every released reserve, because they win on both cost and show-up. If either clears its gate, it gets the money first.</p>
      <h3>Hold at a floor</h3>
      <p><b>Paid social and creators</b> keep {lakh(CH['C02']['spend_inr'] + CH['C03']['spend_inr'])} for retargeting registrants' friends and for launch awareness. In stretch, overspend on referral rewards is funded by cutting paid social first.</p>
      <h3>Dependencies</h3>
      <p>Referrals need a registration base (start week 4). Ambassador payouts and crew perks need gate scanning that writes verified check-ins to the Growth Center. The tech-park pass needs a Saturday-night programme slot.</p>
    </div>
    <div>
      <h3>Rejected, and why</h3>
      <ul class="rej">
        <li><b>Celebrity headliner.</b> A fee would swallow the whole ₹6L {A}, and a star draws a crowd the gate cannot verify. Mood Indigo 2025 had to cancel pre-registrations after crowds massed at the gate {Sx}.</li>
        <li><b>Scaling broad paid social and creators.</b> 2025 cost ₹274 and ₹337 per attendee at 50% show-up, 3 to 4× partners {D}; paid CTR fell from {pct(ctr_feb['ctr'],2)} to {pct(ctr_mar['ctr'],2)} and CPR rose from ₹{ctr_feb['cpr_inr']:.0f} to ₹{ctr_mar['cpr_inr']:.0f} in a month {D}.</li>
        <li><b>More email nurture.</b> No show-up effect in 2025 ({pct(ne['show_up_opened'],1)} opened vs {pct(ne['show_up_not_opened'],1)} not) {D}, and paid-social leads opted out at 12%.</li>
        <li><b>Paid tickets to cut no-shows</b> (deprioritized). Paid events see a median 17% no-show vs 28% for free {Sx}, but a price cuts student sign-ups; crew thresholds and reconfirmation get the commitment without the price.</li>
      </ul>
    </div>
  </div>
</section>
"""

# ---------------------------------------------------------------- slide 3
GATES = [
    ("I1 Club Crew Passes", "Crew fill and crew show-up. Risk: club leads list names who never confirm; exam clashes at some colleges.",
     "Crews signed per week; names filled per crew; crew confirm rate", "Sat 9 Jan",
     f"≥ {crews_gate} crews signed and ≥ 8 of 10 names filled", f"35 to {crews_gate - 1} crews, or 6 to 8 names filled",
     "< 35 crews",
     "Scale: release ₹40k reserve, add 20 colleges. Change: swap perk to a stage slot, recruit via faculty coordinators. Stop: freeze new colleges, move ₹50k to ambassadors."),
    ("I2 Ambassadors per verified visit", "Regs per ambassador. Risk: gaming with junk sign-ups (blocked by paying only on verified gate check-in).",
     "Share active each week; regs per ambassador per week; confirm rate of their leads", "Sat 26 Dec",
     f"≥ 1.0 reg per ambassador per week (plan {amb_rate:.2f}) and ≥ 60% active", "0.5 to 1.0, or 35% to 60% active", "< 0.5 per week",
     "Scale: recruit 40 more from top colleges. Change: cull bottom quartile, refresh content kits. Stop: keep top 30, move ₹40k to crews."),
    ("I3 Show-up-gated referrals", f"Referral coefficient k. Risk: rewards feel too small to share; reward cost overruns (paid social funds it).",
     "k = referred regs ÷ other regs, weekly; share-link opens per registrant", "Sat 9 Jan",
     "k ≥ 0.25", "k 0.15 to 0.25", f"k < 0.15 three weeks running (2025 level {k25:.2f})",
     "Scale: add a 5-friend tier. Change: switch reward to the A/B winner, move prompt to the confirm message. Stop: drop paid rewards, keep the link."),
    ("I4 Confirm-and-Arrive engine", "Show-up of registered. Risk: message fatigue, metro disruption on event day.",
     "Treatment vs 10% holdout: 72 h confirm rate; opt-outs; T-1 reconfirm rate", "Sat 23 Jan",
     "Confirm gap ≥ 3 pts and opt-outs ≤ 2%", "Gap 0 to 3 pts", "Gap ≤ 0 or opt-outs > 3%",
     "Scale: roll to 100%, add a T-1 call to crew leads. Change: rewrite and retime. Stop: SMS only. Event week: if T-1 reconfirm < 70% on 19 Feb, release waitlist and push gate quick-register."),
    ("I5 Tech-park After-Hours", "Cost per registration among professionals. Risk: they will not travel to a campus event.",
     "Pilot CPR; lead-to-registration; Saturday slot sell-through", "Sun 20 Dec",
     "CPR ≤ ₹150 and lead-to-reg ≥ 60%", "CPR ₹150 to ₹250", "CPR > ₹250",
     "Scale: release remaining ₹55k. Change: sell through company employee clubs instead. Stop: move ₹55k to crew passes."),
    ("Guardrail: paid social floor", "Creative fatigue (2025 CTR fell 39% in a month).",
     "CTR vs launch week; weekly CPR", "Weekly",
     "CPR ≤ ₹150: hold, never scale past floor", "CTR < 70% of launch week: new creative", "CPR > ₹250 two weeks running",
     "Stop: pause and move the remaining paid budget to whichever idea is ahead of its gate."),
    ("Guardrail: pace and capacity", "Total registrations vs the 2025 pace curve; venue limit.",
     f"Cumulative registrations vs checkpoint ({n(pace_gate['registrations_target'])} by Sat 23 Jan)", "Sat 23 Jan, 6 Feb",
     f"≥ 110%: check gates and lanes", f"85% to 110%: hold plan", f"< 85% ({n(pace_gate['registrations_target']*0.85)}): reallocate",
     f"If projected attendees pass {n(cap90)} (90% of limit) by 6 Feb: close open registration, waitlist only, add 2 scanner lanes."),
]


def gates_html():
    h = ['<table class="t gates"><thead><tr><th>Idea</th><th>Critical variable and biggest risk</th><th>Early signal</th><th>Gate</th>'
         '<th><span class="chip sc">Scale</span> if</th><th><span class="chip chg">Change</span> if</th><th><span class="chip stp">Stop</span> if</th><th>Action</th></tr></thead><tbody>']
    for row in GATES:
        idea, var, sig, date, sc, chg, stp, act = row
        cls = ' class="gr"' if idea.startswith("Guardrail") else ""
        h.append(f'<tr{cls}><td><b>{idea}</b></td><td>{var}</td><td>{sig}</td><td class="dt">{date}</td><td>{sc}</td><td>{chg}</td><td>{stp}</td><td>{act}</td></tr>')
    h.append("</tbody></table>")
    return "".join(h)


pace_strip = "".join(
    f'<div class="pc"><span class="pd">{c["date"][8:10].lstrip("0")} {["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][int(c["date"][5:7])]}</span>'
    f'<span class="pv">{n(c["registrations_target"])}</span><span class="pl">{pct(c["cum_share_2025"])} of final</span></div>'
    for c in M["pace_checkpoints"]) + f'<div class="pc fin"><span class="pd">18 Feb close</span><span class="pv">{n(BA["registered"])}</span><span class="pl">base registrations</span></div>'

slide3 = f"""
<section class="slide s3">
  <header class="top"><div><b>Ritankar Mondal</b>, IIT Madras</div><div class="links">Live product <a href="https://rik0411-risa-growth-center.hf.space">rik0411-risa-growth-center.hf.space</a> &middot; Code + README <a href="https://github.com/CyberRik/risa-growth-center">github.com/CyberRik/risa-growth-center</a></div><div class="pg">3 / 3</div></header>
  <div class="q">How will you know what's working?</div>
  <h1>Attendance is only measured on the day, so every bet is judged earlier on a dated leading indicator, with the scale, change and stop lines written down before launch.</h1>
  {gates_html()}
  <div class="g3">
    <div>
      <h3>Registration checkpoints for the base case, from the 2025 pace curve {D}</h3>
      <div class="pace">{pace_strip}</div>
      <p class="note">In 2025, 46% of registrations arrived in the final 28 days and none after T-2 {D}, so a miss at 23 Jan still leaves 44% of the curve to recover. Registrants from 29 to 56 days out showed up least (65%) {D}: early sign-ups get the T-7 and T-1 reconfirm.</p>
    </div>
    <div>
      <h3>How the Growth Center and its copilot run these decisions</h3>
      <ul class="gc">
        <li><b>As-of replay.</b> Any date can be replayed without look-ahead. Replaying 2025 as of 31 Mar flags what we would have acted on: paid social at {REC31['C02']['verdict']}, CTR at {ps_decay['ratio']:.2f}× its launch weeks and marginal CPR {inr(ps_marg['marginal_cpr_inr'])}, while partners stay at {REC31['C04']['verdict']}.</li>
        <li><b>Verdict chips.</b> Each campaign shows scale, keep, fix or stop, with the threshold and the numbers behind it.</li>
        <li><b>Diagnostics with evidence.</b> Funnel bottlenecks, CTR decay, opt-out spikes and stuck unconfirmed registrations, each linked to its rows.</li>
        <li><b>Reallocation simulator.</b> Moves budget by marginal cost per expected verified visitor within the approved limit; stop-verdict campaigns get nothing.</li>
        <li><b>Copilot.</b> Answers from live data, re-checks every number it quotes against the database, says when data cannot answer, and proposes tasks (owner, due date, linked insight) that are written only after you confirm, with an audit log.</li>
      </ul>
    </div>
    <div class="wk">
      <h3>One gate, worked through (illustrative, 9 Jan)</h3>
      <ol>
        <li>The referral chip turns to <span class="chip chg">Change</span>: k = 0.17 against the 0.25 line.</li>
        <li>Asked why, the copilot splits k by source: crew registrants share at half the rate of ambassador leads; it flags that crew sign-ups never see the share prompt.</li>
        <li>It proposes a task: move the referral prompt into the crew confirm message, owner referrals lead, due 11 Jan. Written to the tracker only after a click to confirm.</li>
        <li>The simulator shows the cost of waiting: at k = 0.17 the base drops by {n(k_drop)} attendees, so ₹20k shifts to crews until k recovers.</li>
      </ol>
    </div>
  </div>
</section>
"""

CSS = (SL / "slides.css").read_text(encoding="utf-8")
html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Bengaluru Attendee Growth</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Archivo:ital,wdth,wght@0,62..125,100..900;1,62..125,100..900&display=swap" rel="stylesheet">
<style>{CSS}</style></head><body>
{slide1}{slide2}{slide3}
</body></html>"""
(SL / "slides.html").write_text(html, encoding="utf-8")

PDF.parent.mkdir(parents=True, exist_ok=True)
# print to a temp file first: the deliverable may be open (locked) in a PDF viewer on Windows.
# Own profile dir: without it Chrome can hand the job to an already-running browser and exit 0 without printing.
_tmpdir = Path(tempfile.mkdtemp())
TMP_PDF = _tmpdir / PDF.name
subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--virtual-time-budget=8000",
                f"--user-data-dir={_tmpdir / 'chrome'}", f"--print-to-pdf={TMP_PDF}", (SL / "slides.html").as_uri()],
               check=True, capture_output=True)
if not TMP_PDF.exists():
    raise SystemExit("Chrome did not write the PDF")
try:
    import fitz
    doc = fitz.open(TMP_PDF)
    print("pages:", doc.page_count, "size(in):", doc[0].rect.width / 72, doc[0].rect.height / 72)
    for i, pg in enumerate(doc):
        pg.get_pixmap(dpi=144).save(SL / f"preview-{i + 1}.png")
    doc.close()
except ImportError:
    print("pymupdf missing; no previews")
import shutil  # noqa: E402
try:
    shutil.copyfile(TMP_PDF, PDF)
    print("wrote", PDF)
except PermissionError:
    raise SystemExit(f"{PDF} is locked (open in a PDF viewer?). Close it and rerun; the new PDF is at {TMP_PDF}")
