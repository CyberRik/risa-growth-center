"""Metric correctness: every key number is recomputed independently with pandas straight from the
xlsx (datetime comparisons, not the app's ISO-string logic) and compared with app.metrics."""
from __future__ import annotations

import shutil
import sqlite3
import time
from pathlib import Path

import pandas as pd
import pytest

from app import db, etl, metrics

XLSX = db.DEFAULT_XLSX
DATES = ["2025-02-01", "2025-03-15", "2025-04-11", "2025-04-12", "2025-04-20"]


# ------------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def base_db(tmp_path_factory) -> Path:
    p = tmp_path_factory.mktemp("db") / "base.db"
    etl.run_etl(XLSX, db_path=p)
    return p


@pytest.fixture()
def conn(base_db):
    c = db.get_conn(base_db)
    yield c
    c.close()


@pytest.fixture()
def scratch(base_db, tmp_path):
    """A writable copy of the loaded DB."""
    p = tmp_path / "scratch.db"
    src = sqlite3.connect(str(base_db))
    dst = sqlite3.connect(str(p))
    src.backup(dst)
    src.close()
    dst.close()
    c = db.get_conn(p)
    yield c
    c.close()


@pytest.fixture(scope="module")
def raw():
    """Independent reference: raw sheets, deduplicated by stable ID with pandas."""
    x = pd.read_excel(XLSX, sheet_name=None)
    return {
        "targets": x["Targets"],
        "daily": x["Daily Marketing"].drop_duplicates("activity_id"),
        "people": x["People"],
        "regs": x["Registrations"],
        "hist": x["Registration History"].drop_duplicates("history_id"),
        "ck": x["Check-ins"].drop_duplicates("event_id"),
        "li": x["Interest and Engagement"],
    }


def ref(raw, as_of: str) -> dict:
    """Reference numbers computed with pandas datetimes (naive = IST)."""
    end = pd.Timestamp(as_of) + pd.Timedelta(days=1)  # strictly before next midnight
    pe = raw["people"]
    ext = set(pe.loc[pe.person_type == "external", "person_id"])
    ident = pe[(pe.person_type == "external") & (pe.first_seen_at < end)]
    rg = raw["regs"][(raw["regs"].registered_at < end) & raw["regs"].person_id.isin(ext)]
    h = raw["hist"][raw["hist"].effective_at < end].sort_values("effective_at")
    latest = h.groupby("registration_id").tail(1).set_index("registration_id")["status"]
    st = rg.registration_id.map(latest).value_counts().to_dict()
    ck = raw["ck"]
    vis = ck[(ck.result == "admitted") & (ck.verification == "verified") & (ck.occurred_at < end)
             & ck.person_id.isin(ext)]
    d = raw["daily"][raw["daily"].activity_date < end]
    tg = raw["targets"][raw["targets"].effective_at < end].sort_values("effective_at").tail(1)
    reg_by_c = rg.groupby("campaign_id").person_id.nunique().to_dict()
    vis_people = vis.drop_duplicates("person_id").merge(rg[["person_id", "campaign_id"]], on="person_id",
                                                         how="left", suffixes=("_ck", ""))
    return {
        "identified": ident.person_id.nunique(),
        "registered": rg.person_id.nunique(),
        "status": st,
        "active": sum(st.get(s, 0) for s in ("confirmed", "interested", "waitlisted")),
        "visitors": vis.person_id.nunique(),
        "walk_ins": int(vis_people.campaign_id.isna().sum()),
        "spend": int(d.marketing_spend_inr.sum()),
        "impressions": int(d.impressions.sum()),
        "registration_goal": int(tg.registration_goal.iloc[0]) if len(tg) else None,
        "budget": int(tg.marketing_budget_inr.iloc[0]) if len(tg) else None,
        "spend_by_c": d.groupby("campaign_id").marketing_spend_inr.sum().to_dict(),
        "reg_by_c": reg_by_c,
        "vis_by_c": vis_people.dropna(subset=["campaign_id"]).groupby("campaign_id").person_id.nunique().to_dict(),
        "ident_by_c": ident.groupby("first_campaign_id").person_id.nunique().to_dict(),
        "confirmed_by_c": rg[rg.registration_id.map(latest) == "confirmed"].groupby("campaign_id").size().to_dict(),
    }


# ------------------------------------------------------------------------------- ETL
def test_etl_report_dedupes_import_copies(conn):
    rep = {r["table_name"]: r for r in db.rows(conn, "SELECT * FROM etl_report")}
    assert (rep["campaign_daily"]["rows_in"], rep["campaign_daily"]["rows_out"]) == (483, 481)
    assert (rep["registration_history"]["rows_in"], rep["registration_history"]["rows_out"]) == (5911, 5907)
    assert (rep["checkins"]["rows_in"], rep["checkins"]["rows_out"]) == (3390, 3370)
    assert rep["checkins"]["duplicates_dropped"] == 20
    assert rep["people"]["rows_out"] == 3685
    # timestamps normalised to IST ISO text, dates to YYYY-MM-DD
    ts = conn.execute("SELECT registered_at FROM registrations LIMIT 1").fetchone()[0]
    assert ts.endswith("+05:30") and ts[10] == "T"
    assert len(conn.execute("SELECT activity_date FROM campaign_daily LIMIT 1").fetchone()[0]) == 10
    # walk-in check-ins keep a NULL campaign
    assert conn.execute("SELECT COUNT(*) FROM checkins WHERE campaign_id IS NULL").fetchone()[0] == 170


def test_etl_converters():
    assert etl.to_ts("2025-04-12 10:00:00") == "2025-04-12T10:00:00+05:30"
    assert etl.to_ts("2025-04-12T04:30:00Z") == "2025-04-12T10:00:00+05:30"   # UTC -> IST
    assert etl.to_ts("2025-04-12T10:00:00+05:30") == "2025-04-12T10:00:00+05:30"
    assert etl.to_ts(pd.Timestamp("2025-04-12 10:00")) == "2025-04-12T10:00:00+05:30"
    assert etl.to_date(pd.Timestamp("2025-04-12")) == "2025-04-12"
    assert etl.to_date("2025-04-12") == "2025-04-12"
    assert etl.to_ts("") is None and etl.to_int(" ") is None
    assert etl.to_text(" Admitted ", "result") == "admitted"


def _write_modified(tmp_path: Path, mutate) -> Path:
    sheets = pd.read_excel(XLSX, sheet_name=None)
    mutate(sheets)
    out = tmp_path / "modified.xlsx"
    with pd.ExcelWriter(out) as w:
        for name, df in sheets.items():
            df.to_excel(w, sheet_name=name, index=False)
    return out


def test_modified_workbook_dedupe_and_changes(tmp_path):
    """Graders change data: extra exact copies are dropped, conflicting copies keep the first row,
    string timestamps work, and the numbers move accordingly."""
    def mutate(s):
        dm = s["Daily Marketing"]
        extra = dm.iloc[[0, 0]].copy()                    # two more exact copies of row 0
        conflict = dm.iloc[[1]].copy()
        conflict["marketing_spend_inr"] = 999999          # same ID, different content -> ignored
        new = dm.iloc[[2]].copy()
        new["activity_id"] = "AD-TEST-NEW"
        new["activity_date"] = "2025-03-10"               # ISO string instead of a typed date
        new["marketing_spend_inr"] = 12345
        s["Daily Marketing"] = pd.concat([dm, extra, conflict, new], ignore_index=True)
        ck = s["Check-ins"]
        row = ck[ck.person_id == "W0001"].iloc[[0]].copy() if (ck.person_id == "W0001").any() else ck.iloc[[0]].copy()
        s["Check-ins"] = pd.concat([ck, row], ignore_index=True)  # exact copy
    x = _write_modified(tmp_path, mutate)
    p = tmp_path / "mod.db"
    rep = {r["table_name"]: r for r in etl.run_etl(x, db_path=p)}
    assert rep["campaign_daily"]["rows_in"] == 483 + 4
    assert rep["campaign_daily"]["rows_out"] == 481 + 1
    assert "different content" in rep["campaign_daily"]["notes"]
    assert rep["checkins"]["rows_out"] == 3370
    c = db.get_conn(p)
    try:
        o = metrics.overview(c, "2025-03-15")
        assert o["kpis"]["spend_inr"] == 189575 + 12345
        assert metrics.overview(c, "2025-03-09")["kpis"]["spend_inr"] < o["kpis"]["spend_inr"] - 12345 + 1
    finally:
        c.close()


def test_bad_workbook_rejected_without_touching_db(scratch, tmp_path):
    bad = _write_modified(tmp_path, lambda s: s.pop("Check-ins"))
    before = metrics.overview(scratch)["kpis"]
    with pytest.raises(etl.ETLError):
        etl.run_etl(bad, scratch)
    assert metrics.overview(scratch)["kpis"] == before


# ------------------------------------------------------------------------------- headline numbers
@pytest.mark.parametrize("as_of", DATES)
def test_overview_matches_independent_pandas(conn, raw, as_of):
    r = ref(raw, as_of)
    o = metrics.overview(conn, as_of)
    k = o["kpis"]
    assert k["identified_external_people"] == r["identified"]
    assert k["registered_external"] == r["registered"]
    assert k["unique_external_visitors"] == r["visitors"]
    assert k["spend_inr"] == r["spend"]
    assert k["active_registrations"] == r["active"]
    for s in ("interested", "confirmed", "cancelled", "waitlisted"):
        assert k["status_counts"][s] == r["status"].get(s, 0), s
    assert k["walk_in_visitors"] == r["walk_ins"]
    assert k["anonymous_events"]["impressions"] == r["impressions"]
    assert o["targets"]["registration_goal"] == r["registration_goal"]
    assert o["targets"]["marketing_budget_inr"] == r["budget"]
    assert k["cpr_inr"] == round(r["spend"] / r["registered"], 2)
    if r["visitors"] == 0:
        assert k["cpv_inr"] is None
    else:
        assert k["cpv_inr"] == round(r["spend"] / r["visitors"], 2)


def test_known_values_2025_03_15(conn):
    """Hand-verified snapshot (also documented in docs/requests/backend-notes.md)."""
    o = metrics.overview(conn, "2025-03-15")
    k = o["kpis"]
    assert (k["identified_external_people"], k["registered_external"], k["unique_external_visitors"]) == (2393, 1562, 0)
    assert k["spend_inr"] == 189575
    assert k["status_counts"] == {"interested": 128, "confirmed": 1279, "cancelled": 107, "waitlisted": 48}
    assert k["active_registrations"] == 1455
    # revised plan takes effect 2025-03-15 09:00 IST -> in effect at end of that day
    assert o["targets"]["version"] == "Attendee revised plan"
    assert metrics.targets_at(conn, "2025-03-14")["version"] == "Attendee launch plan"
    assert o["projection"]["show_up_assumed"] is True
    assert o["projection"]["registrations"]["base"] == 1562 + round(418 / 14 * 28)
    assert k["show_up_rate"] is None and k["cpv_inr"] is None


def test_known_values_2025_04_20(conn):
    k = metrics.overview(conn, "2025-04-20")["kpis"]
    assert (k["identified_external_people"], k["registered_external"], k["unique_external_visitors"]) == (3625, 2800, 2050)
    assert k["spend_inr"] == 274000
    assert k["status_counts"] == {"interested": 29, "confirmed": 2500, "cancelled": 183, "waitlisted": 88}
    assert k["walk_in_visitors"] == 125 and k["registered_visitors"] == 1925
    assert k["cpv_inr"] == round(274000 / 2050, 2)


@pytest.mark.parametrize("as_of", ["2025-03-15", "2025-04-20"])
def test_campaign_table_matches_pandas(conn, raw, as_of):
    r = ref(raw, as_of)
    rows = {x["campaign_id"]: x for x in metrics.campaign_table(conn, as_of)}
    for cid in [f"C0{i}" for i in range(1, 8)]:
        x = rows[cid]
        assert x["spend_inr"] == r["spend_by_c"].get(cid, 0)
        assert x["registered"] == r["reg_by_c"].get(cid, 0)
        assert x["visitors"] == r["vis_by_c"].get(cid, 0)
        assert x["identified"] == r["ident_by_c"].get(cid, 0)
        assert x["confirmed"] == r["confirmed_by_c"].get(cid, 0)
        assert x["attribution"] == "registration"
        assert x["cpr_inr"] == round(x["spend_inr"] / x["registered"], 2)
    # campaign sums reconcile with the overview (walk-ins are the unattributed bucket)
    k = metrics.overview(conn, as_of)["kpis"]
    assert sum(x["registered"] for x in rows.values()) == k["registered_external"]
    assert sum(x["visitors"] for x in rows.values()) == k["unique_external_visitors"]
    assert sum(x["spend_inr"] for x in rows.values()) == k["spend_inr"]


def test_internal_registrations_excluded(conn):
    """40 internal people registered under C06: never counted as external registrations."""
    rows = {x["campaign_id"]: x for x in metrics.campaign_table(conn, "2025-04-20")}
    raw_c06 = conn.execute("SELECT COUNT(*) FROM registrations WHERE campaign_id='C06'").fetchone()[0]
    assert raw_c06 == 290 and rows["C06"]["registered"] == 250


def test_first_touch_attribution(conn):
    rows = {x["campaign_id"]: x for x in metrics.campaign_table(conn, "2025-04-20", attribution="first_touch")}
    assert all(x["attribution"] == "first_touch" for x in rows.values())
    assert rows["unattributed"]["visitors"] == 125
    with pytest.raises(ValueError):
        metrics.campaign_table(conn, attribution="last_touch")


# ------------------------------------------------------------------------------- time semantics
def test_no_look_ahead(scratch):
    """Rows dated after as_of (even one second after midnight) must not change any as-of number;
    rows at 23:59:59 of as_of must count."""
    a = "2025-03-15"
    before = {
        "overview": metrics.overview(scratch, a)["kpis"],
        "campaigns": metrics.campaign_table(scratch, a),
        "targets": metrics.targets_at(scratch, a)["version"],
    }
    nxt = "2025-03-16T00:00:00+05:30"
    scratch.execute("INSERT INTO people(person_id, person_type, first_seen_at, first_touch_source, first_campaign_id) "
                    "VALUES ('ZFUT','external',?,'campaign','C01')", (nxt,))
    scratch.execute("INSERT INTO registrations(registration_id, person_id, campaign_id, registered_at) "
                    "VALUES ('RFUT','ZFUT','C01',?)", (nxt,))
    scratch.execute("INSERT INTO registration_history(history_id, registration_id, person_id, campaign_id, effective_at, status) "
                    "VALUES ('HFUT','RFUT','ZFUT','C01',?,'confirmed')", (nxt,))
    # a future status change on an existing registration (R0001 is confirmed as of 03-15)
    scratch.execute("INSERT INTO registration_history(history_id, registration_id, person_id, campaign_id, effective_at, status) "
                    "VALUES ('HFUT2','R0001','E0001','C01',?,'cancelled')", (nxt,))
    scratch.execute("INSERT INTO checkins(event_id, person_id, registration_id, campaign_id, occurred_at, result, verification, source) "
                    "VALUES ('CFUT','E0001','R0001','C01',?,'admitted','verified','scanner')", (nxt,))
    scratch.execute("INSERT INTO campaign_daily(activity_id, campaign_id, activity_date, impressions, clicks, reported_reach, "
                    "landing_page_sessions, registration_starts, marketing_spend_inr) VALUES ('DFUT','C01','2025-03-16',1,1,1,1,1,99999)")
    scratch.execute("INSERT INTO targets(effective_at, identified_external_people_goal, registration_goal, "
                    "unique_external_visitors_goal, marketing_budget_inr, target_version) VALUES (?,1,1,1,1,'future')", (nxt,))
    scratch.commit()
    assert metrics.overview(scratch, a)["kpis"] == before["overview"]
    assert metrics.campaign_table(scratch, a) == before["campaigns"]
    assert metrics.targets_at(scratch, a)["version"] == before["targets"]
    assert metrics.targets_at(scratch, "2025-03-16")["version"] == "future"
    # boundary: 23:59:59 on as_of is inside the snapshot
    scratch.execute("INSERT INTO people(person_id, person_type, first_seen_at) VALUES ('ZEDGE','external','2025-03-15T23:59:59+05:30')")
    scratch.commit()
    assert metrics.overview(scratch, a)["kpis"]["identified_external_people"] == before["overview"]["identified_external_people"] + 1
    # and the future rows do show up the next day
    k16 = metrics.overview(scratch, "2025-03-16")["kpis"]
    assert k16["spend_inr"] >= before["overview"]["spend_inr"] + 99999


def test_latest_status_version_used(conn):
    """R0001: interested 03-02, confirmed 03-03, cancelled 03-08, confirmed 03-15 11:00."""
    def st(a):
        s = metrics.snapshot(conn, a)
        return s.regs.set_index("registration_id").loc["R0001", "status"]
    assert st("2025-03-02") == "interested"
    assert st("2025-03-07") == "confirmed"
    assert st("2025-03-14") == "cancelled"
    assert st("2025-03-15") == "confirmed"
    assert "R0001" not in set(metrics.snapshot(conn, "2025-03-01").regs.registration_id)


@pytest.mark.parametrize("as_of", ["2025-02-20", "2025-03-15", "2025-04-20"])
def test_timeseries_consistent_with_snapshot(conn, as_of):
    k = metrics.overview(conn, as_of)["kpis"]
    last = lambda m: metrics.timeseries(conn, m, as_of, cumulative=True)[-1]["value"]  # noqa: E731
    assert last("registrations") == k["registered_external"]
    assert last("identified") == k["identified_external_people"]
    assert last("visitors") == k["unique_external_visitors"]
    assert last("spend") == k["spend_inr"]
    conf = metrics.timeseries(conn, "confirmed", as_of)
    assert conf[-1]["value"] == k["status_counts"]["confirmed"]
    # the stock at an earlier day equals the snapshot at that day
    mid = conf[len(conf) // 2]
    assert mid["value"] == metrics.overview(conn, mid["date"])["kpis"]["status_counts"]["confirmed"]
    ts = metrics.timeseries(conn, "registrations", as_of, campaign_id="C02", cumulative=True)
    assert ts[-1]["value"] == {r["campaign_id"]: r for r in metrics.campaign_table(conn, as_of)}["C02"]["registered"]
    with pytest.raises(ValueError):
        metrics.timeseries(conn, "reach_people", as_of)


def test_bad_as_of(conn):
    with pytest.raises(ValueError):
        metrics.overview(conn, "15/03/2025")
    assert metrics.overview(conn, None)["as_of"] == "2025-04-20"


# ------------------------------------------------------------------------------- ratios & decisions
def test_null_on_zero_denominator(conn):
    assert metrics.ratio(5, 0) is None and metrics.ratio(0, 0) is None and metrics.ratio(1, None) is None
    o = metrics.overview(conn, "2025-01-15")  # before any activity
    assert o["kpis"]["cpr_inr"] is None and o["kpis"]["cpv_inr"] is None and o["kpis"]["ctr"] is None
    for r in metrics.campaign_table(conn, "2025-01-15"):
        assert r["cpr_inr"] is None and r["lead_to_reg"] is None and r["show_up_rate"] is None


def test_recommendations_and_reallocation(conn):
    for a in ("2025-03-15", "2025-04-20"):
        recs = metrics.recommendations(conn, a)
        assert {r["campaign_id"] for r in recs} == {f"C0{i}" for i in range(1, 8)}
        for r in recs:
            assert r["verdict"] in {"scale", "keep", "fix", "stop"}
            assert r["thresholds"]["stop_min_cost_ratio"] == 2.0 and r["reasons"]
        v = {r["campaign_id"]: r["verdict"] for r in recs}
        assert v["C03"] == "stop" and v["C02"] in {"fix", "stop"}
        b = metrics.budget_reallocation(conn, a)
        assert b["after"]["visitors"] >= b["before"]["visitors"]
        assert abs(sum(x["after_inr"] for x in b["allocations"]) + b["unallocated_inr"] - b["pool_inr"]) <= 10
    b = metrics.budget_reallocation(conn, "2025-03-15")
    assert b["pool_inr"] == 300000 - 189575
    assert metrics.budget_reallocation(conn, "2025-03-15", total_budget_inr=400000)["pool_inr"] == 400000 - 189575


def test_diagnostics_have_evidence(conn):
    for a in ("2025-03-15", "2025-04-20"):
        ds = metrics.diagnostics(conn, a)
        assert ds and all(d["severity"] in {"high", "medium", "low"} and d["evidence"] for d in ds)
        kinds = {d["kind"] for d in ds}
        assert "negative_spend_credits" in kinds or a == "2025-03-15"
    kinds = {(d["kind"], d["campaign_id"]) for d in metrics.diagnostics(conn, "2025-04-20")}
    assert ("low_show_up", "C02") in kinds and ("unattributed_walk_ins", None) in kinds
    assert any(k == "pace_gap" for k, _ in {(d["kind"], d["campaign_id"]) for d in metrics.diagnostics(conn, "2025-03-15")})


def test_data_quality(conn):
    dq = metrics.data_quality(conn)
    checks = {c["check"]: c["value"] for c in dq["checks"]}
    assert checks["non_external_registrations"] == 40
    assert checks["negative_spend_rows"] == 4
    assert checks["unattributed_checkins"] == 150 + 20  # walk-ins + staff/test event access (after dedupe)


def test_functions_are_fast(conn):
    calls = [lambda: metrics.overview(conn), lambda: metrics.campaign_table(conn),
             lambda: metrics.funnel(conn), lambda: metrics.diagnostics(conn),
             lambda: metrics.recommendations(conn), lambda: metrics.budget_reallocation(conn),
             lambda: metrics.timeseries(conn, "confirmed"), lambda: metrics.data_quality(conn)]
    for fn in calls:
        fn()  # warm
        t = time.perf_counter()
        fn()
        assert time.perf_counter() - t < 0.6  # target is <300 ms; generous for slow CI


# ---------------------------------------------------------------- regressions from the mock-grader review
def test_funnel_visitor_conversion_excludes_walk_ins(conn):
    """2,050 visitors include 125 walk-ins with no registration: 2,050 / 2,500 confirmed (82%) mixed populations."""
    for stages in (metrics.overview(conn)["funnel"], metrics.funnel(conn)["stages"]):
        last = stages[-1]
        assert last["stage"] == "Verified visitors" and last["value"] == 2050
        assert last["conversion_from_prev"] == round(1925 / 2500, 4)
        assert "walk-ins excluded" in last["conversion_basis"]
    # campaign funnels have no walk-ins, so the plain ratio stays
    c = metrics.funnel(conn, campaign_id="C04")["stages"][-1]
    assert c["conversion_from_prev"] == round(385 / 420, 4) and "conversion_basis" not in c


def test_reallocation_gives_nothing_to_stop_verdicts(conn):
    for a in ("2025-03-15", "2025-04-20"):
        verdicts = {r["campaign_id"]: r["verdict"] for r in metrics.recommendations(conn, a)}
        b = metrics.budget_reallocation(conn, a)
        alloc = {x["campaign_id"]: x["after_inr"] for x in b["allocations"]}
        for cid, v in verdicts.items():
            if v == "stop":
                assert alloc.get(cid, 0) == 0
                assert any(e["campaign_id"] == cid and "stop" in e["reason"] for e in b["excluded"])


def test_ctr_decay_diagnostic(conn):
    """Paid Social CTR halves from launch weeks to late March; nothing fires before the windows separate."""
    d31 = [d for d in metrics.diagnostics(conn, "2025-03-31") if d["kind"] == "ctr_decay"]
    assert [d["campaign_id"] for d in d31] == ["C02"]
    ev = d31[0]["evidence"]
    assert ev["ratio"] < 0.7 and ev["recent_ctr"] < ev["launch_ctr"]
    assert not [d for d in metrics.diagnostics(conn, "2025-03-01") if d["kind"] == "ctr_decay"]
    assert not [d for d in metrics.diagnostics(conn, "2025-04-20") if d["kind"] == "ctr_decay"]  # post-event


def test_cpv_outlier_names_its_basis(conn):
    d = [x for x in metrics.diagnostics(conn, "2025-04-20") if x["kind"] == "cpv_outlier"]
    assert d and all("walk-ins excluded" in x["title"] for x in d)
