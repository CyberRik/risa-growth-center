"""Reproducible analysis of CampusFest 2025 (synthetic) attendee data.

Produces strategy/out/benchmarks.json: the dataset-derived benchmarks that the
Bengaluru model (strategy/model.py) is grounded in.

Rules applied (from the Read me / Field guide sheets and docs/CONTRACT.md):
- exact repeated stable IDs are import copies -> dedupe
- registration status = latest registration_history version per registration_id
- attendance = check-in with result=admitted AND verification=verified, external person only
- anonymous daily counts (impressions, clicks, reach, sessions, reg starts) are events, not people
- spend = net ledger (credits negative)
Run: .venv/Scripts/python.exe strategy/analysis.py
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "raw" / "attendee_dataset.xlsx"
OUT = ROOT / "strategy" / "out"
OUT.mkdir(parents=True, exist_ok=True)

EVENT_START = pd.Timestamp("2025-04-12 10:00:00")
AS_OF = pd.Timestamp("2025-04-20 23:59:59")


def load():
    x = pd.ExcelFile(SRC)
    s = {n: pd.read_excel(x, n) for n in x.sheet_names}
    dedupe = {
        "Daily Marketing": "activity_id",
        "People": "person_id",
        "Interest and Engagement": "interaction_id",
        "Registrations": "registration_id",
        "Registration History": "history_id",
        "Check-ins": "event_id",
    }
    report = {}
    for sheet, key in dedupe.items():
        n0 = len(s[sheet])
        s[sheet] = s[sheet].drop_duplicates(subset=[key], keep="first")
        report[sheet] = {"rows_in": n0, "rows_out": len(s[sheet]), "dropped": n0 - len(s[sheet])}
    return s, report


def r(v, n=4):
    if v is None or (isinstance(v, float) and (np.isnan(v) or np.isinf(v))):
        return None
    return round(float(v), n)


def div(a, b):
    return None if not b else a / b


def main():
    s, dedupe_report = load()
    camps = s["Campaigns"][["campaign_id", "campaign_name", "channel"]]
    daily = s["Daily Marketing"]
    people = s["People"]
    li = s["Interest and Engagement"]
    regs = s["Registrations"]
    hist = s["Registration History"]
    chk = s["Check-ins"]
    targets = s["Targets"]

    ext = people[people.person_type == "external"]
    ext_ids = set(ext.person_id)

    # latest status per registration as of history end
    h = hist[hist.effective_at <= AS_OF].sort_values(["registration_id", "effective_at", "history_id"])
    latest = h.groupby("registration_id").tail(1).set_index("registration_id").status
    regs = regs.copy()
    regs["final_status"] = regs.registration_id.map(latest)
    regs["external"] = regs.person_id.isin(ext_ids)
    # ever-confirmed
    ever_conf = set(h[h.status == "confirmed"].registration_id)
    regs["ever_confirmed"] = regs.registration_id.isin(ever_conf)
    ever_wait = set(h[h.status == "waitlisted"].registration_id)
    regs["ever_waitlisted"] = regs.registration_id.isin(ever_wait)

    vis = chk[(chk.result == "admitted") & (chk.verification == "verified") & chk.person_id.isin(ext_ids)]
    visitor_ids = set(vis.person_id)
    regs["visited"] = regs.person_id.isin(visitor_ids)
    ext_regs = regs[regs.external]

    # walk-ins: verified external visitors with no registration
    reg_people = set(ext_regs.person_id)
    walkins = visitor_ids - reg_people
    walkin_src = ext[ext.person_id.isin(walkins)].first_touch_source.value_counts().to_dict()

    # -------- per campaign funnel --------
    rows = []
    for _, c in camps.iterrows():
        cid = c.campaign_id
        d = daily[daily.campaign_id == cid]
        spend = int(d.marketing_spend_inr.sum())
        imp, clk, reach, sess, starts = (int(d[k].sum()) for k in
                                         ["impressions", "clicks", "reported_reach", "landing_page_sessions", "registration_starts"])
        identified = int((ext.first_campaign_id == cid).sum())
        cr = ext_regs[ext_regs.campaign_id == cid]
        registered = cr.person_id.nunique()
        status = cr.final_status.value_counts().to_dict()
        confirmed_final = int(status.get("confirmed", 0))
        cancelled = int(status.get("cancelled", 0))
        visitors = int(cr[cr.visited].person_id.nunique())
        conf_vis = int(cr[(cr.final_status == "confirmed") & cr.visited].person_id.nunique())
        int_vis = int(cr[(cr.final_status == "interested") & cr.visited].person_id.nunique())
        n_int = int(status.get("interested", 0))
        rows.append({
            "campaign_id": cid, "campaign_name": c.campaign_name, "channel": c.channel,
            "spend_inr": spend, "impressions": imp, "clicks": clk, "reported_reach_events": reach,
            "landing_page_sessions": sess, "registration_starts": starts,
            "identified": identified, "registered": registered,
            "status_final": {k: int(v) for k, v in status.items()},
            "visitors": visitors,
            "ctr": r(div(clk, imp)), "click_to_session": r(div(sess, clk)),
            "session_to_start": r(div(starts, sess)),
            "session_to_identified": r(div(identified, sess)),
            "identified_to_registered": r(div(registered, identified)),
            "registered_to_confirmed_final": r(div(confirmed_final, registered)),
            "cancel_rate": r(div(cancelled, registered)),
            "show_up_rate": r(div(visitors, registered)),
            "show_up_if_confirmed": r(div(conf_vis, confirmed_final)),
            "show_up_if_interested": r(div(int_vis, n_int)),
            "visitors_per_identified": r(div(visitors, identified)),
            "cpm_inr": r(div(spend * 1000, imp), 1), "cpc_inr": r(div(spend, clk), 2),
            "cpl_inr": r(div(spend, identified), 1), "cpr_inr": r(div(spend, registered), 1),
            "cpv_inr": r(div(spend, visitors), 1),
            "share_of_spend": None, "share_of_visitors": None,
        })
    tot_spend = sum(x["spend_inr"] for x in rows)
    tot_vis_c = sum(x["visitors"] for x in rows)
    for x in rows:
        x["share_of_spend"] = r(div(x["spend_inr"], tot_spend))
        x["share_of_visitors"] = r(div(x["visitors"], tot_vis_c))

    # -------- totals --------
    n_ext_reg = ext_regs.person_id.nunique()
    st = ext_regs.final_status.value_counts().to_dict()
    tot = {
        "identified_external": len(ext),
        "registered_external": int(n_ext_reg),
        "status_final": {k: int(v) for k, v in st.items()},
        "verified_external_visitors": len(visitor_ids),
        "registered_visitors": int(ext_regs[ext_regs.visited].person_id.nunique()),
        "walk_in_visitors": len(walkins),
        "walk_in_sources": {k: int(v) for k, v in walkin_src.items()},
        "spend_inr": tot_spend,
        "impressions": int(daily.impressions.sum()), "clicks": int(daily.clicks.sum()),
        "landing_page_sessions": int(daily.landing_page_sessions.sum()),
        "registration_starts": int(daily.registration_starts.sum()),
    }
    tot["identified_to_registered"] = r(tot["registered_external"] / tot["identified_external"])
    tot["show_up_rate_registered"] = r(tot["registered_visitors"] / tot["registered_external"])
    tot["walk_in_share_of_visitors"] = r(tot["walk_in_visitors"] / tot["verified_external_visitors"])
    tot["cpr_inr"] = r(tot_spend / tot["registered_external"], 1)
    tot["cpv_inr_all_visitors"] = r(tot_spend / tot["verified_external_visitors"], 1)
    tot["ctr"] = r(tot["clicks"] / tot["impressions"])
    # show-up by final status
    by_status = {}
    for sname, g in ext_regs.groupby("final_status"):
        by_status[sname] = {"n": int(len(g)), "visited": int(g.visited.sum()), "show_up": r(g.visited.mean())}
    tot["show_up_by_final_status"] = by_status
    eg = ext_regs.groupby("ever_confirmed").visited.agg(["count", "mean"])
    tot["show_up_ever_confirmed"] = r(eg.loc[True, "mean"]) if True in eg.index else None
    tot["show_up_never_confirmed"] = r(eg.loc[False, "mean"]) if False in eg.index else None
    wg = ext_regs[ext_regs.ever_waitlisted]
    tot["waitlisted_ever"] = int(len(wg))
    tot["waitlisted_ever_show_up"] = r(wg.visited.mean()) if len(wg) else None

    # targets vs actuals
    t = targets.sort_values("effective_at").iloc[-1]
    tgt = {"version": t.target_version, "identified_goal": int(t.identified_external_people_goal),
           "registration_goal": int(t.registration_goal), "visitor_goal": int(t.unique_external_visitors_goal),
           "budget_inr": int(t.marketing_budget_inr)}
    tgt["visitor_attainment"] = r(tot["verified_external_visitors"] / tgt["visitor_goal"])
    tgt["registration_attainment"] = r(tot["registered_external"] / tgt["registration_goal"])
    tgt["identified_attainment"] = r(tot["identified_external"] / tgt["identified_goal"])
    tgt["budget_used"] = r(tot_spend / tgt["budget_inr"])

    # -------- pace curve: registrations by days before event --------
    er = ext_regs.copy()
    er["days_before"] = (EVENT_START.normalize() - er.registered_at.dt.normalize()).dt.days
    er["week_before"] = (er.days_before // 7).clip(lower=0)
    pace = er.groupby("week_before").agg(regs=("registration_id", "count"), show=("visited", "mean")).sort_index(ascending=False)
    pace["cum_share"] = pace.regs.cumsum() / pace.regs.sum()
    pace_curve = [{"weeks_before_event": int(k), "registrations": int(v.regs), "cum_share": r(v.cum_share),
                   "show_up_rate": r(v.show)} for k, v in pace.iterrows()]
    # share in final 14 / 28 days
    pace_summary = {
        "share_last_7d": r((er.days_before <= 7).mean()),
        "share_last_14d": r((er.days_before <= 14).mean()),
        "share_last_28d": r((er.days_before <= 28).mean()),
        "share_after_60d_before": r((er.days_before > 60).mean()),
        "median_days_before": int(er.days_before.median()),
        "first_registration": str(er.registered_at.min()), "last_registration": str(er.registered_at.max()),
        "registered_on_or_after_event_start": int((er.registered_at >= EVENT_START).sum()),
    }
    # show-up by lead-time bucket
    bins = [-100, 7, 14, 28, 56, 200]
    labels = ["0-7d", "8-14d", "15-28d", "29-56d", "57d+"]
    er["lead_bucket"] = pd.cut(er.days_before, bins=bins, labels=labels)
    lead = er.groupby("lead_bucket").agg(n=("visited", "size"), show=("visited", "mean"),
                                        cancel=("final_status", lambda s: (s == "cancelled").mean()))
    show_by_lead = [{"lead_time": str(k), "n": int(v.n), "show_up": r(v.show), "cancel_rate": r(v.cancel)} for k, v in lead.iterrows()]

    # -------- saturation: weekly spend vs weekly registrations per paid campaign --------
    dd = daily.copy()
    dd["week"] = dd.activity_date.dt.to_period("W-SUN").dt.start_time
    er["week"] = er.registered_at.dt.to_period("W-SUN").dt.start_time
    sat = {}
    for cid in camps.campaign_id:
        w_sp = dd[dd.campaign_id == cid].groupby("week").marketing_spend_inr.sum()
        w_im = dd[dd.campaign_id == cid].groupby("week").impressions.sum()
        w_cl = dd[dd.campaign_id == cid].groupby("week").clicks.sum()
        w_rg = er[er.campaign_id == cid].groupby("week").registration_id.count()
        w = pd.concat([w_sp.rename("spend"), w_im.rename("imp"), w_cl.rename("clk"), w_rg.rename("regs")], axis=1).fillna(0)
        w = w[w.spend > 0]
        if len(w) < 4:
            continue
        # split weeks into spend terciles -> CPR per tercile (marginal-ish)
        w = w.sort_values("spend")
        k = max(1, len(w) // 3)
        lo, hi = w.iloc[:k], w.iloc[-k:]
        cpr_lo = div(lo.spend.sum(), lo.regs.sum())
        cpr_hi = div(hi.spend.sum(), hi.regs.sum())
        # log-log elasticity regs ~ spend
        ww = w[(w.regs > 0) & (w.spend > 0)]
        elast = float(np.polyfit(np.log(ww.spend), np.log(ww.regs), 1)[0]) if len(ww) >= 4 else None
        # CTR trend first vs last third (by time) -> creative fatigue
        wt = w.sort_index()
        k2 = max(1, len(wt) // 3)
        ctr_first = div(wt.iloc[:k2].clk.sum(), wt.iloc[:k2].imp.sum())
        ctr_last = div(wt.iloc[-k2:].clk.sum(), wt.iloc[-k2:].imp.sum())
        sat[cid] = {"weeks": int(len(w)), "cpr_low_spend_weeks": r(cpr_lo, 1), "cpr_high_spend_weeks": r(cpr_hi, 1),
                    "spend_elasticity_of_regs": r(elast, 3), "ctr_first_third": r(ctr_first), "ctr_last_third": r(ctr_last)}

    # monthly CPR + CTR per campaign (spend is posted in lumpy ledger entries, so month is the stable grain)
    dd["month"] = dd.activity_date.dt.strftime("%Y-%m")
    er["month"] = er.registered_at.dt.strftime("%Y-%m")
    monthly = {}
    for cid in camps.campaign_id:
        g = dd[dd.campaign_id == cid].groupby("month").agg(spend=("marketing_spend_inr", "sum"),
                                                            imp=("impressions", "sum"), clk=("clicks", "sum"))
        g["regs"] = er[er.campaign_id == cid].groupby("month").registration_id.count()
        g = g.fillna(0)
        monthly[cid] = [{"month": m, "spend_inr": int(v.spend), "registrations": int(v.regs),
                         "cpr_inr": r(div(v.spend, v.regs), 1), "ctr": r(div(v.clk, v.imp))} for m, v in g.iterrows()]

    # -------- cancellation dynamics --------
    hh = h.merge(regs[["registration_id", "external"]], on="registration_id")
    hh = hh[hh.external]
    canc = hh[hh.status == "cancelled"]
    canc_days = (EVENT_START.normalize() - canc.effective_at.dt.normalize()).dt.days
    # reconfirmation after cancel
    seq = hh.sort_values(["registration_id", "effective_at"]).groupby("registration_id").status.apply(list)
    re_conf = int(sum(1 for s in seq if "cancelled" in s and s.index("cancelled") < len(s) - 1 and "confirmed" in s[s.index("cancelled"):]))
    cancellation = {
        "cancel_events": int(len(canc)), "registrations_cancelled_final": int(st.get("cancelled", 0)),
        "final_cancel_rate": r(st.get("cancelled", 0) / n_ext_reg),
        "cancel_events_last_14d_share": r((canc_days <= 14).mean()) if len(canc) else None,
        "median_days_before_event": int(canc_days.median()) if len(canc) else None,
        "cancelled_then_reconfirmed": re_conf,
        "cancelled_final_but_attended": int(ext_regs[(ext_regs.final_status == "cancelled") & ext_regs.visited].shape[0]),
    }
    # opt-outs by campaign
    opt = li[li.event_type == "opted_out"].groupby("campaign_id").person_id.nunique()
    sent = li[li.event_type == "nurture_email_sent"].groupby("campaign_id").person_id.nunique()
    opened = li[li.event_type == "nurture_email_opened"].groupby("campaign_id").person_id.nunique()
    nurture = {cid: {"sent": int(sent.get(cid, 0)), "open_rate": r(div(opened.get(cid, 0), sent.get(cid, 0))),
                     "opt_out_per_identified": r(div(opt.get(cid, 0), (ext.first_campaign_id == cid).sum()))}
               for cid in camps.campaign_id}

    # nurture effect: show-up among registrants who opened nurture vs not
    open_ids = set(li[li.event_type == "nurture_email_opened"].person_id)
    sent_ids = set(li[li.event_type == "nurture_email_sent"].person_id)
    er_s = ext_regs[ext_regs.person_id.isin(sent_ids)]
    nurture_effect = {"registrants_sent_nurture": int(len(er_s)),
                      "show_up_opened": r(er_s[er_s.person_id.isin(open_ids)].visited.mean()),
                      "show_up_not_opened": r(er_s[~er_s.person_id.isin(open_ids)].visited.mean())}
    q_ids = set(li[li.event_type == "event_question_submitted"].person_id)
    question_effect = {"show_up_asked_question": r(ext_regs[ext_regs.person_id.isin(q_ids)].visited.mean()),
                       "show_up_no_question": r(ext_regs[~ext_regs.person_id.isin(q_ids)].visited.mean()),
                       "n_asked": int(ext_regs.person_id.isin(q_ids).sum())}

    # -------- check-in ops --------
    ck = chk.copy()
    ck["hour"] = ck.occurred_at.dt.floor("h")
    adm = ck[(ck.result == "admitted") & (ck.verification == "verified")]
    peak_hour = adm.groupby("hour").event_id.count()
    # unique EXTERNAL attendees per day (the 40 internal/staff/test admissions on day 1 are not attendees)
    day_split = vis.groupby(vis.occurred_at.dt.date).person_id.nunique()
    multi = vis.groupby("person_id").event_id.count()
    ops = {"admission_records_verified": int(len(adm)), "peak_admissions_per_hour": int(peak_hour.max()),
           "peak_hour": str(peak_hour.idxmax()),
           "unique_visitors_by_day": {str(k): int(v) for k, v in day_split.items()},
           "visitors_with_multiple_admissions": int((multi > 1).sum()),
           "denied": int((ck.result == "denied").sum()), "pending_unverified": int((ck.result == "pending").sum()),
           "manual_only_visitors": int(len(set(vis[vis.source == "manual"].person_id) - set(vis[vis.source == "scanner"].person_id))),
           "non_external_admitted": int(chk[(chk.result == "admitted") & (chk.verification == "verified") & ~chk.person_id.isin(ext_ids)].person_id.nunique())}

    out = {
        "source": str(SRC.relative_to(ROOT)), "as_of": "2025-04-20", "event_start": str(EVENT_START),
        "dedupe": dedupe_report, "targets_latest": tgt, "totals": tot, "campaigns": rows,
        "pace_curve": pace_curve, "pace_summary": pace_summary, "show_up_by_lead_time": show_by_lead,
        "saturation_weekly_terciles": sat, "monthly_by_campaign": monthly, "cancellation": cancellation, "nurture": nurture, "nurture_effect": nurture_effect,
        "question_effect": question_effect, "checkin_ops": ops,
    }
    (OUT / "benchmarks.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")

    # console summary
    df = pd.DataFrame(rows).set_index("campaign_id")
    print(df[["channel", "spend_inr", "identified", "registered", "visitors", "identified_to_registered", "show_up_rate",
              "cancel_rate", "cpr_inr", "cpv_inr", "ctr", "cpm_inr", "cpc_inr"]].to_string())
    print(json.dumps({k: out[k] for k in ["targets_latest", "totals", "pace_summary", "show_up_by_lead_time",
                                          "cancellation", "nurture_effect", "question_effect", "checkin_ops"]}, indent=1, default=str))


if __name__ == "__main__":
    main()
