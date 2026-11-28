# Growth strategy: CampusFest Bengaluru 2027 (Challenge A, attendee growth)

Ritankar Mondal, IIT Madras. Deliverable: `deliverables/Ritankar_Mondal_RISA_Growth_APM.pdf` (3 slides).

Every number in the slides is produced by code in this folder and can be regenerated:

```
.venv/Scripts/python.exe strategy/analysis.py      # 2025 benchmarks -> strategy/out/benchmarks.json
.venv/Scripts/python.exe strategy/model.py         # Bengaluru model  -> strategy/out/model.json
.venv/Scripts/python.exe strategy/slides/build.py  # slides.html -> PDF + preview PNGs (headless Chrome)
```

The slide builder reads `model.json` and `benchmarks.json` directly, so the slides, this document and the
model share the same arithmetic. Each number is tagged by origin:

- **D (data)**: derived from the CampusFest 2025 dataset (`data/raw/attendee_dataset.xlsx`).
- **S (sourced)**: public fact with a URL (see [Sources](#sources)).
- **A (assumption)**: my judgment, stated explicitly and tested in the sensitivity table.

## 1. The answer in one paragraph

Run CampusFest in **Bengaluru on Sat 20 and Sun 21 Feb 2027** with a **12-week campaign (30 Nov 2026 to
18 Feb 2027)** and a **₹6.0L budget** (2× the 2025 revised budget). The base case is **4,378 verified external
attendees** (2.1× the 2,050 in 2025). The stretch is **6,143** (3.0×), and the low case is 2,762. The hard ceiling
is the venue: **7,682 unique attendees** across two days. The plan moves money from broad paid reach
(₹274 to ₹337 per attendee in 2025, 50% show-up) into channels where groups show up together: club crew
passes, ambassadors paid per verified visit, and a referral loop that pays only on verified check-in. A
confirm-and-arrive engine protects show-up across all channels.

## 2. Why Bengaluru

| Fact | Type | Source |
|---|---|---|
| Bengaluru Urban has 1,106 colleges, the most of any district in India (AISHE 2021-22) | S | Deccan Herald |
| Karnataka averages 433 students per college (AISHE 2023-24) | S | Deccan Herald |
| Bengaluru's tech workforce passed 1 million (CBRE, 2025) | S | CBRE press release |
| Namma Metro averaged 7.58 lakh riders/day in FY2024-25 and passed 10 lakh after the Yellow Line opened (Aug 2025) | S | Deccan Herald, NewsBytes |
| Late February is dry and before even-semester exams | A | general knowledge, not verified per college |

The college density gives the largest student pool of any city, the tech workforce adds a young audience no other
city has at this scale (tested as a separate cell, not assumed), and a metro-linked venue keeps arrival cheap.
Mumbai was the alternative; its marquee fest (Mood Indigo 2025) had to cancel pre-registrations after crowds massed
at the gate, which is the failure mode this plan is designed around.

## 3. What the 2025 data says (dataset-derived benchmarks)

Data handling (`strategy/analysis.py`), following the Read me and Field guide sheets:

- Deduplicated exact repeated IDs: 2 daily-marketing rows, 4 status-history rows, 20 check-in rows dropped.
- Registration status = latest `registration_history` version per `registration_id` at 2025-04-20.
- Attendance = check-in with `result = admitted` and `verification = verified`, external person only. Denied (50),
  pending/unverified (30) and 40 admitted internal people are excluded. 725 visitors have more than one admission.
- Impressions, clicks, reach, sessions and registration starts are anonymous events, never summed as people.
- Spend is net of vendor credits (4 negative ledger rows).

These numbers were cross-checked against the backend's `app/metrics.py` (`overview`, `campaign_table`) on a fresh
database: totals and every per-campaign value match exactly.

**Totals 2025:** 3,625 identified, 2,800 registered, 2,050 verified attendees (1,925 registered + 125 walk-ins),
₹2,74,000 spend, ₹97.9 per registration, ₹133.7 per attendee. Goal was 2,200 attendees (93% achieved) on a
₹3,00,000 budget (91% used).

| Campaign | Spend | Identified | Registered | Attendees | Lead→reg | Show-up | Cancel | CPR | CPV | CTR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| C04 College partners | ₹31,000 | 500 | 450 | 385 | 90.0% | 85.6% | 4.0% | ₹69 | ₹81 | 4.48% |
| C05 Referrals | ₹19,000 | 410 | 350 | 275 | 85.4% | 78.6% | 5.1% | ₹54 | ₹69 | 4.77% |
| C06 Organic search | ₹14,000 | 290 | 250 | 195 | 86.2% | 78.0% | 6.8% | ₹56 | ₹72 | 3.51% |
| C07 Community | ₹16,000 | 250 | 200 | 165 | 80.0% | 82.5% | 5.5% | ₹80 | ₹97 | 3.77% |
| C01 Ambassadors | ₹42,000 | 600 | 520 | 390 | 86.7% | 75.0% | 4.4% | ₹81 | ₹108 | 3.55% |
| C02 Paid social | ₹93,000 | 960 | 680 | 340 | 70.8% | 50.0% | 8.8% | ₹137 | ₹274 | 2.11% |
| C03 Creators | ₹59,000 | 490 | 350 | 175 | 71.4% | 50.0% | 10.3% | ₹169 | ₹337 | 2.52% |

(Identified is by first-touch campaign, registered and attendees by registration campaign, as in the contract.)

Findings that shape the strategy:

1. **Paid social and creators took 55% of spend and produced 25% of attendees.** Their show-up was 50% against
   75% to 86% elsewhere.
2. **Paid social fatigued fast.** CTR fell from 2.72% (Feb) to 1.67% (Mar) to 1.33% (Apr); monthly CPR rose from
   ₹113 to ₹199. This is the evidence behind the saturation assumption.
3. **Partner, referral and community channels got cheaper as they ran.** College partners: CPR ₹114 in Feb,
   ₹53 in Mar, ₹48 in Apr. Referrals: ₹177, ₹46, ₹15.
4. **Unconfirmed means absent.** Show-up by final status: confirmed 77.0%, every other status 0%. 117
   registrants ended as interested (29) or waitlisted (88); 1 of 89 ever-waitlisted attended.
5. **Engagement predicts show-up, email does not.** Registrants who submitted a question showed up 79.4% vs
   68.0%. Nurture-email openers showed up 68.9% vs 69.2% for non-openers. Paid-social leads opted out at 12.2%.
6. **Pace:** registrations ran from 20 Jan to 10 Apr (closed T-2). 46.2% arrived in the final 28 days, 21.8% in the
   final 14; median 32 days before the event. Registrants 29 to 56 days out showed up least (64.9%).
7. **Cancellation** was 6.5% of registrations at the end (183); 36 cancelled and then reconfirmed; 21.9% of
   cancellations happened in the last 14 days.
8. **Walk-ins** were 125 verified attendees, 6.1% of attendees (6.49% of registered attendees).
9. **Gate operations:** peak 400 verified admissions in one hour (12 Apr, 18:00); 1,430 unique external attendees on day 1 and
   1,345 on day 2 (the 40 internal/staff/test admissions excluded), so 1.3537 day-visits per unique attendee.

## 4. Research (sourced facts)

| Topic | Fact used | Use in model |
|---|---|---|
| Student pool | 1,106 colleges × 433 average enrolment = 4.79 lakh students (derived from two AISHE figures) | Audience A3 size |
| Tech workforce | 10 lakh+ (CBRE); 20% aged 26 or under is my assumption | Audience A4 = 2 lakh |
| Fest benchmarks | Saarang 2025 expected 80,000 footfall over 5 days (a projection); Mount Carmel Esplendida ~15,000; Cul-Ah ~10,000; ABBS Regalia 2026 2,000+ from 80+ institutions | Plausibility: 4,378 to 6,143 unique is mid-pack for a Bengaluru intercollegiate fest |
| Venue constraints | Palace Grounds concert restrictions and crowd/traffic issues; Mood Indigo 2025 pre-registration cancellation after gate crowds | Capacity ceiling, reject celebrity headliner |
| Paid social costs | India Instagram CPM roughly ₹45 to ₹350, CPC ₹6 to ₹55 (agency benchmark) | Sanity check: 2025 CPM ₹204 to ₹307 and CPC ₹4.6 to ₹13.5 sit inside this range, so the 2025 cost base is realistic for India |
| No-shows | Median no-show 28% for free events vs 17% for paid (PheedLoop, 1,070+ events); Eventbrite cites up to 50% for free events | 2025's 31% no-show is typical for a free event; base show-up 82% needs the commitment mechanics |
| Referral benchmarks | Vendor-published referral stats (e.g. 37% higher retention for referred customers) are weakly sourced | Not used numerically; referral k comes from the dataset |

I did not find district-level enrolment for Bengaluru Urban, a verified Saarang or Mood Indigo final count, or
any public ambassador-programme conversion benchmark for Indian student events. Those gaps are covered by
dataset rates or labelled assumptions.

## 5. Envelope and assumptions

| Item | Value | Type | Why |
|---|---|---|---|
| Event | Sat 20 and Sun 21 Feb 2027, host campus + 2 auditoria | A | Dry season, before even-semester exams |
| Campaign window | 12 weeks, 30 Nov 2026 to 18 Feb 2027, registration closes T-2 | D | 2025 ran 11.5 weeks and closed T-2 |
| Budget | ₹6,00,000 | A | 2× 2025's ₹3L; marginal cost per added attendee ₹119 (below 2025's ₹134 average); released in tranches at gates |
| Team | 6 core × 12 weeks × 25 h = 1,800 hours | A | Ideas use 900 hours |
| City cost index on CPL | 1.15 (low 1.30, stretch 1.05) | A | Bengaluru media and stipends cost more than the 2025 city |
| Saturation knee | 1.5× the 2025 channel spend (low 1.25, stretch 2.0) | A | Larger market than 2025, but channels still saturate |
| Marginal cost multiplier above knee | 1.8× (low 2.2, stretch 1.5) | A | Paid social CPR went 113 → 199 within a month (D) |
| Referral coefficient k | 0.25 (low 0.14, stretch 0.35) | A / D | 2025 k = 350 / 2,450 = 0.143 (D) |
| Confirm-engine show-up lift | +6% relative (low 0, stretch +10%) | A | Question askers +11.4 pts (D); never-confirmed 0% (D) |
| Crew-pass show-up | 0.86 (low 0.856, stretch 0.90) | D / A | 2025 college partners 85.6% |
| Ambassador show-up when paid per visit | 0.78 (low 0.75, stretch 0.82) | D / A | 2025 ambassadors 75% |
| Professional (After-Hours) lead→reg, show-up | 0.72, 0.75 (low 0.65/0.70, stretch 0.80/0.80) | A | Community proxy 80% / 82.5%, discounted |
| Show-up cap | 0.90 | A | No channel above 90% |
| Walk-in capture | 1.5× 2025 rate (low 1.0, stretch 2.0) | A | Metro-exit and gate quick-register |
| Impression frequency | 3.0 impressions per unique person | A | Only for the reach estimate |
| Referral reward | ₹75 per verified referred attendee + ₹20,000 platform | A | Paid only on verified check-in |
| Confirm engine cost | ₹30,000 | A | WhatsApp/SMS, QR tickets |
| Venue | 4,000 licensed concurrent, turnover 1.3/day, 2 days | A | Campus ground + auditoria under fire NOC |
| Scanner lane throughput | 300 admissions per lane-hour | A | Gate staffing |
| Team-hour value | ₹1,000 | A | For the prioritization score |

## 6. Model mechanics (`strategy/model.py`)

For each channel *c* with spend *s*:

```
CPL_c      = 2025 spend_c / 2025 identified_c × city_cost_index          (D × A)
knee_c     = 2025 spend_c × knee_mult                                    (D × A)
identified = s / CPL_c                                  if s <= knee_c
           = knee_c / CPL_c + (s - knee_c) / (CPL_c × marginal_cost_mult) otherwise
registered = identified × 2025 lead→reg_c                                 (D; After-Hours uses A)
show_up    = min(0.90, base_show_c × (1 + confirm_lift))                  (D or idea value, × A)
attendees  = registered × show_up
```

Referrals are not bought by spend; they grow with everyone else's registrations:

```
referral registrations = k × (registrations from all other channels)
referral spend         = ₹20,000 + ₹75 × referral attendees      (pay on verified attendance)
```

Walk-ins = registered attendees × 6.49% (D) × capture multiplier (A).
Verified attendees = min(registered attendees + walk-ins, venue limit).
If pay-on-result referral rewards push total spend above ₹6L (stretch only), paid social is cut by the overage.

**Capacity:** 4,000 × 1.3 = 5,200 day footfall; × 2 days = 10,400 day-visits; ÷ 1.3537 day-visits per unique
attendee (D) = **7,682 unique**. Peak hour = peak-day footfall × 23.59% (2025 peak-hour share of a day's admissions,
D). Stretch: 8,316 day-visits, peak day 4,285, peak hour 1,011 admissions, 4 scanner lanes.

### Worked example: Club Crew Passes, base case

- 2025 CPL = 31,000 / 500 = ₹62.0; × 1.15 = ₹71.3.
- Knee = 31,000 × 1.5 = ₹46,500 → 46,500 / 71.3 = 652.2 identified.
- Above knee: (175,000 − 46,500) / (71.3 × 1.8) = 128,500 / 128.34 = 1,001.2 identified.
- Identified = 1,653; registered = 1,653.4 × 0.90 = 1,488.
- Show-up = min(0.90, 0.86 × 1.06 = 0.912) = 0.90; attendees = 1,339. CPV = 175,000 / 1,339 = ₹131.

### Worked example: referral loop, base case

- Registrations from other channels = 1,109 + 350 + 103 + 1,488 + 360 + 485 = 3,895.
- Referral registrations = 3,895 × 0.25 = 974; show-up = 0.7857 × 1.06 = 83.3%; attendees = 811.
- Spend = 20,000 + 811 × 75 = ₹80,823.

## 7. Scenarios

| Funnel | 2025 actual | Low | Base | Stretch |
|---|---:|---:|---:|---:|
| Est. unique people reached (impressions ÷ 3, A) | 343,005 | 368,079 | 498,331 | 596,211 |
| Impressions (anonymous events) | 1,029,015 | 1,104,237 | 1,494,992 | 1,788,633 |
| Identified people | 3,625 | 4,142 | 5,803 | 7,245 |
| Registered | 2,800 | 3,422 | 4,869 | 6,221 |
| Show-up of registered | 68.8% | 75.8% | 82.0% | 87.4% |
| Registered attendees | 1,925 | 2,594 | 3,990 | 5,437 |
| Walk-ins | 125 | 168 | 388 | 706 |
| **Verified attendees** | **2,050** | **2,762** | **4,378** | **6,143** |
| Spend | ₹2,74,000 | ₹5,54,773 | ₹5,90,823 | ₹5,93,522 |
| Cost per registration | ₹98 | ₹162 | ₹121 | ₹95 |
| Cost per verified attendee | ₹134 | ₹201 | ₹135 | ₹97 |
| Share of venue limit (7,682) | | 36% | 57% | 80% |

The low case spends less because tranches are not released when gates fail (₹45,227 held back).

**Base plan by channel**

| Channel | Spend | Identified | Registered | Show-up | Attendees | CPV | 2025 CPV |
|---|---:|---:|---:|---:|---:|---:|---:|
| Club Crew Passes (college partners) | ₹1,75,000 | 1,653 | 1,488 | 90.0% | 1,339 | ₹131 | ₹81 |
| Ambassadors, paid per verified visit | ₹1,35,000 | 1,280 | 1,109 | 82.7% | 917 | ₹147 | ₹108 |
| Referral loop, show-up gated | ₹80,823 | 1,141 | 974 | 83.3% | 811 | ₹100 | ₹69 |
| Tech-park and community After-Hours | ₹70,000 | 673 | 485 | 79.5% | 385 | ₹182 | ₹97 |
| Organic search and SEO | ₹25,000 | 418 | 360 | 82.7% | 298 | ₹84 | ₹72 |
| Paid social, retargeting only | ₹55,000 | 494 | 350 | 53.0% | 185 | ₹297 | ₹274 |
| Creators, capped | ₹20,000 | 144 | 103 | 53.0% | 55 | ₹364 | ₹337 |
| Confirm-and-Arrive engine | ₹30,000 | | | | 388 walk-ins | | |
| Unallocated buffer | ₹9,177 | | | | | | |
| **Total** | **₹6,00,000** | **5,803** | **4,869** | **82.0%** | **4,378** | **₹135** | **₹134** |

Every channel's CPV is above its 2025 value because of the city cost index and saturation: the plan does not assume
Bengaluru is cheaper, only that the mix is better.

**Why ₹6L and not ₹3L:** rerunning the 2025 channel mix and rates in Bengaluru at ₹3L gives 1,857 attendees for
₹2,90,703. The base adds 2,521 attendees for ₹3,00,120 more, ₹119 per added attendee.

**Penetration check:** base registrations are 0.72% of the 6.79 lakh addressable pool (60,000 + 4,18,898 + 2,00,000);
crew registrations are 2.5% of the 60,000 students at partner colleges.

## 8. Sensitivity (base case, one variable at a time, before the venue cap)

| Variable (low / base / high) | Attendees, low | Attendees, high | Swing |
|---|---:|---:|---:|
| Saturation: marginal cost multiplier (2.4 / 1.8 / 1.3) | 3,904 | 5,109 | 1,205 |
| Bengaluru cost index on CPL (1.30 / 1.15 / 1.00) | 3,874 | 5,036 | 1,162 |
| Referral coefficient k (0.14 / 0.25 / 0.35) | 3,987 | 4,735 | 748 |
| Saturation knee × 2025 spend (1.0 / 1.5 / 2.0) | 4,066 | 4,668 | 602 |
| Confirm-engine show-up lift (0% / +6% / +12%) | 4,149 | 4,544 | 395 |
| Crew-pass show-up (0.78 / 0.86 / 0.90) | 4,259 | 4,379 | 120 |

The two largest swings are both about acquisition cost at scale, which is why the first gates (26 Dec for
ambassadors, 20 Dec for the tech-park pilot, 9 Jan for crews) measure cost per registration early and hold back
money until it is known.

## 9. Prioritization: CIVR

**CIVR = confidence × incremental verified attendees ÷ resource units**, with 1 resource unit = ₹1L of incremental
spend or 100 team-hours (₹1,000/hour). Incremental attendees are leave-one-out: switch one idea off (its channel
returns to the 2025 playbook at 2025 spend and rates), rerun the base model, take the difference. This handles
overlap: the five standalone increments sum to 3,157, but switching all five off together loses 2,749, so 408
attendees are double-counted between ideas (referrals ride on crew and ambassador registrations; the confirm engine
multiplies everyone's show-up). Confidence reflects how much of the idea's effect is already in the 2025 data.

| Rank | Idea | +Attendees | +Spend vs 2025 | Team h | Resource units | Confidence | CIVR | Cost per added attendee |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | Club Crew Passes | 1,334 | ₹1,61,127 | 260 | 4.21 | 0.80 | 253 | ₹121 |
| 2 | Ambassadors paid per verified visitor | 762 | ₹1,03,256 | 220 | 3.23 | 0.75 | 177 | ₹136 |
| 3 | Show-up-gated referral loop | 381 | ₹46,067 | 120 | 1.66 | 0.70 | 161 | ₹121 |
| 4 | Confirm-and-Arrive engine | 353 | ₹33,443 | 140 | 1.73 | 0.70 | 142 | ₹95 |
| 5 | Tech-park After-Hours pass | 327 | ₹58,854 | 160 | 2.19 | 0.45 | 67 | ₹180 |

Confidence rationale:
- Crew passes 0.80: strongest 2025 channel on show-up and CPV; the group-threshold mechanic is untested.
- Ambassadors 0.75: 520 registrations at 75% show-up in 2025; pay-per-visit incentive untested.
- Referrals 0.70: lowest 2025 CPR; k = 0.25 vs 0.14 observed is the bet.
- Confirm engine 0.70: never-confirmed showed 0%; the +6% lift and walk-in capture are assumed.
- After-Hours 0.45: new audience, no 2025 data on professionals.

### The five ideas

1. **Club Crew Passes.** Clubs at 60 partner colleges register crews of 10 (about 149 crews in the base). Perks
   (front-zone entry, a showcase slot, crew photo wall) unlock only if 70% of the crew is verified at the gate.
   Timeline: set-up weeks 1 to 2, live weeks 3 to 11. Test: perk-gated crews vs a plain group link at 10 colleges
   each for 2 weeks. KPIs: crews signed, names filled per crew, crew confirm rate, crew show-up.
2. **Ambassadors paid per verified visitor.** 120 ambassadors, ₹500 kit stipend plus ₹40 per friend verified at the
   gate, weekly leaderboard in the Growth Center. Paying on attendance removes the incentive to inflate sign-ups.
   Test: pay-per-visit vs pay-per-registration across two matched cohorts for 3 weeks. KPIs: active share, regs per
   ambassador per week (plan 0.84), show-up of their leads.
3. **Show-up-gated referral loop.** Every registrant gets a crew link; 3 friends verified at the gate earns a food
   voucher and fast-lane entry. Starts week 4, once there is a registration base. Test: reward type A/B. KPIs: k,
   share rate, referred show-up.
4. **Confirm-and-Arrive engine.** WhatsApp confirmation within 24 h, reconfirmation at T-7 and T-1 with one-tap
   release to the waitlist, metro route and QR ticket, quick-register at the metro exit and gate. Moves away from
   email because opens showed no show-up effect. Test: 10% randomized email-only holdout. KPIs: 72 h confirm rate,
   T-1 reconfirm rate, opt-outs, waitlist releases.
5. **Tech-park After-Hours pass.** A Saturday 6 to 10 pm pass for young professionals sold through 25 startup
   communities and coworking spaces (Koramangala, HSR, ORR). ₹15k pilot for 3 weeks, the rest released only at the
   20 Dec gate. KPIs: CPR, lead-to-registration, Saturday-slot sell-through.

**Double down:** crew passes and ambassadors get 52% of the budget and first call on any released reserve.
**Hold at a floor:** paid social and creators keep ₹75,000 for retargeting and launch awareness.
**Dependencies:** referrals need a registration base; ambassador payouts and crew perks need gate scanning that
writes verified check-ins; After-Hours needs a Saturday-night programme slot.

### Rejected or deprioritized

- **Celebrity headliner (rejected).** The fee would exceed the whole budget (A), and a star draws a crowd the gate
  cannot verify; Mood Indigo 2025 cancelled pre-registrations after gate crowds (S).
- **Scaling broad paid social and creators (rejected as a growth lever).** ₹274 and ₹337 per attendee at 50% show-up,
  3 to 4× partners; CTR fell 39% in one month and CPR rose ₹113 → ₹199 (D).
- **More email nurture (rejected).** No show-up difference between openers and non-openers (68.9% vs 69.2%), and
  12.2% of paid-social leads opted out (D).
- **Paid tickets to cut no-shows (deprioritized).** Paid events have lower no-shows (median 17% vs 28%, S) but a
  price cuts student sign-ups; crew thresholds and reconfirmation get commitment without the price.

## 10. Experimentation: gates, thresholds and actions

Registration checkpoints for the base case come from the 2025 pace curve (share of final registrations that had
arrived by that many weeks before the event):

| Date | Weeks before | 2025 cumulative share | Base registrations target |
|---|---:|---:|---:|
| Sat 26 Dec 2026 | 8 | 20.96% | 1,021 |
| Sat 9 Jan 2027 | 6 | 40.86% | 1,989 |
| Sat 23 Jan 2027 | 4 | 55.79% | 2,716 |
| Sat 6 Feb 2027 | 2 | 80.11% | 3,900 |
| Sat 13 Feb 2027 | 1 | 92.18% | 4,488 |
| Thu 18 Feb 2027 (close) | | 100% | 4,869 |

| Idea | Critical variable / risk | Early signal | Gate | Scale if | Change if | Stop if | Action |
|---|---|---|---|---|---|---|---|
| Crew passes | Crew fill, crew show-up; names that never confirm, exam clashes | Crews per week, names filled, crew confirm rate | 9 Jan | ≥ 61 crews and ≥ 8/10 names filled | 35 to 60 crews or 6 to 8 names | < 35 crews | Scale: release ₹40k, add 20 colleges. Change: stage-slot perk, faculty coordinators. Stop: freeze new colleges, ₹50k to ambassadors |
| Ambassadors | Regs per ambassador; gaming (blocked by pay-per-verified) | Active share, regs/amb/week, lead confirm rate | 26 Dec | ≥ 1.0 reg/amb/week and ≥ 60% active | 0.5 to 1.0 or 35 to 60% active | < 0.5 | Scale: +40 ambassadors. Change: cull bottom quartile, new kits. Stop: keep top 30, ₹40k to crews |
| Referrals | k; reward too small, reward overrun | Weekly k, link opens | 9 Jan | k ≥ 0.25 | 0.15 to 0.25 | < 0.15 three weeks running | Scale: 5-friend tier. Change: A/B winner, prompt in confirm message. Stop: drop rewards, keep link |
| Confirm engine | Show-up; message fatigue, metro disruption | Treatment vs holdout 72 h confirm rate, opt-outs, T-1 reconfirm | 23 Jan | Gap ≥ 3 pts and opt-outs ≤ 2% | Gap 0 to 3 pts | Gap ≤ 0 or opt-outs > 3% | Scale: 100% + T-1 call to crew leads. Stop: SMS only. If T-1 reconfirm < 70% on 19 Feb: release waitlist, push gate quick-register |
| After-Hours | Professional CPR; they may not travel to campus | Pilot CPR, lead→reg, slot sell-through | 20 Dec | CPR ≤ ₹150 and lead→reg ≥ 60% | ₹150 to ₹250 | > ₹250 | Scale: release ₹55k. Change: employer clubs. Stop: ₹55k to crews |
| Paid social floor | Creative fatigue | CTR vs launch week, weekly CPR | Weekly | CPR ≤ ₹150: hold at floor | CTR < 70% of launch week: new creative | CPR > ₹250 two weeks | Pause, move money to the idea furthest ahead of its gate |
| Pace and capacity | Registrations vs curve; venue limit | Cumulative registrations vs checkpoint | 23 Jan, 6 Feb | ≥ 110%: check gates and lanes | 85 to 110%: hold | < 85% (2,309 on 23 Jan): reallocate | If projected attendees pass 6,914 (90% of limit) by 6 Feb: waitlist only, add 2 scanner lanes |

Threshold derivations: 61 crews = 1,488 crew registrations ÷ 10 × 40.86% (2025 share by T-6 weeks). Ambassador
plan rate = 1,109 ÷ 120 ÷ 11 weeks = 0.84. The 2,309 pace floor = 85% × 2,716. At k = 0.17 the base falls by 285
attendees (model rerun), which is the cost of waiting used in the worked gate on slide 3.

**How the Growth Center supports this** (built by the other agents, specified in `docs/CONTRACT.md`):
- As-of replay with no look-ahead: replaying 2025 at 31 Mar shows paid-social CTR down 39% on February and CPR at
  ₹199 while partners fell to ₹53, the signal this plan acts on.
- Verdict chips (scale / keep / fix / stop) per campaign with thresholds and evidence.
- Diagnostics: funnel bottlenecks, CTR decay, opt-out spikes, unconfirmed registrations.
- Budget reallocation simulator on marginal cost per registration within the approved budget.
- Copilot: answers from live data, re-checks quoted numbers against the database, says when data cannot answer,
  and proposes tasks that are written only after user confirmation, with an audit log.

## 11. Limitations

- The 2025 dataset is synthetic and from an unnamed city; transferring its rates to Bengaluru is the biggest
  modelling leap. The city cost index and saturation parameters carry that uncertainty and dominate the
  sensitivity table.
- Saturation is a piecewise-linear assumption calibrated loosely on one channel's month-on-month decay, not a
  fitted response curve; weekly spend in the data is posted in lumpy ledger entries, so a weekly fit was unstable.
- Idea effects (crew threshold, pay-per-visit, +6% show-up lift, k = 0.25) are untested mechanics; each has a
  pilot or holdout and an early gate.
- Audience sizes for partner colleges (1,000 students each) and young professionals (20% of the tech workforce)
  are assumptions; Bengaluru-specific enrolment by district was not found.
- Venue capacity, turnover and lane throughput are assumptions pending an actual venue and fire NOC.
- Public benchmarks (fest footfall, CPMs, no-show rates) are from news reports and vendor blogs, used for
  plausibility checks rather than as model inputs.
- Leave-one-out increments depend on the counterfactual chosen (channel reverts to 2025 spend and rates).

## Sources

- AISHE 2021-22, Bengaluru Urban 1,106 colleges: https://www.deccanherald.com/india/karnataka/state-s-gross-enrolment-ratio-up-by-0-2-in-2021-22-2867728
- AISHE 2019-20, Bengaluru Urban 1,009 colleges: https://www.deccanherald.com/india/karnataka/bengaluru/bengaluru-urban-tops-for-maximum-colleges-in-country-765335.html
- AISHE 2023-24, Karnataka 433 students per college: https://www.deccanherald.com/education/karnataka-continues-to-record-highest-college-density-in-india-past-5-years-aishe-report-4067791
- CBRE, Bengaluru tech workforce over 1 million: https://www.cbre.co.in/press-releases/bengaluru-joins-top-12-global-tech-hubs-as and https://www.business-standard.com/industry/news/bengaluru-tech-workforce-crosses-1-mn-ranks-among-top-12-global-hubs-cbre-125052700463_1.html
- Namma Metro ridership: https://www.deccanherald.com/india/karnataka/bengaluru/months-after-fare-hike-bengalurus-namma-metro-records-second-highest-daily-ridership-of-908-lakh-3500794 and https://www.newsbytesapp.com/news/india/namma-metro-hits-new-high-over-10l-daily-riders/tldr
- Saarang 2025 expected footfall 80,000: https://www.iitm.ac.in/happenings/press-releases-and-coverages/iit-madras-saarang-2025-cultural-fest-be-held-9th-13th-jan
- Bengaluru college fests (Mount Carmel Esplendida ~15,000): https://citizenmatters.in/3208-money-and-technology-jazz-up-college-fests-3208
- Mount Carmel Cul-Ah ~10,000: https://www.inkl.com/news/bengaluru-campuses-abuzz-as-college-festivals-return-in-offline-mode-after-2-years
- ABBS Regalia 2026: https://education21.in/abbs-bengalurus-regalia-2026-sees-an-impressive-footfall-attracts-2000-students/
- Mood Indigo 2025 pre-registrations cancelled after gate crowds: https://news.careers360.com/iit-bombay-cancels-mood-indigo-pre-registrations-stops-entry-outsiders-crowd-chaos-seedhe-maut-concert-sonu-nigam-vicky-kaushal
- Bengaluru venue constraints: https://www.deccanherald.com/india/karnataka/bengaluru/no-room-to-rock-bengaluru-s-venue-crisis-muffles-the-music-3279756
- India Instagram ad costs: https://upgrowth.in/instagram-ads-pricing-india-2026/ and https://bosswallah.com/blog/creator-hub/instagram-advertising-cost-in-india-real-numbers-hidden-fees-2025-guide/
- No-show rates, free vs paid events: https://pheedloop.com/blog/event-data-lab-report-5 and https://www.eventbrite.co.uk/blog/how-to-manage-attendance-free-events-ds00/
- Referral benchmarks (not used numerically): https://www.extole.com/blog/58-referral-marketing-statistics-that-every-enterprise-brand-should-know/

## Files

- `strategy/analysis.py` → `strategy/out/benchmarks.json`
- `strategy/model.py` → `strategy/out/model.json`
- `strategy/slides/build.py`, `strategy/slides/slides.css` → `strategy/slides/slides.html`, `strategy/slides/preview-*.png`
- `deliverables/Ritankar_Mondal_RISA_Growth_APM.pdf`

Tools: Python 3.12 (pandas, openpyxl, PyMuPDF for previews), headless Chrome for PDF, Archivo typeface (Google Fonts),
web research via search; Claude Code was used to write the analysis code and draft the text, and every number was
regenerated from code and cross-checked against the backend metrics.
