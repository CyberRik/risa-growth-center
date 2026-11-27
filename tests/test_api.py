"""HTTP API: routes respond, writes are audited, edits change analytics immediately, reset/upload work."""
from __future__ import annotations

import io

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import db


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    p = tmp_path_factory.mktemp("apidb") / "api.db"
    mp.setenv("DB_PATH", str(p))
    mp.delenv("HF_TOKEN", raising=False)
    mp.delenv("DB_BACKUP_REPO", raising=False)
    from app.main import app
    with TestClient(app) as c:  # lifespan runs the ETL into the empty DB
        yield c
    mp.undo()


def kpis(client, as_of="2025-03-15"):
    return client.get("/api/overview", params={"as_of": as_of}).json()["kpis"]


def test_read_routes(client):
    for url, params in [
        ("/api/health", {}), ("/api/meta", {}), ("/api/overview", {"as_of": "2025-03-15"}),
        ("/api/funnel", {"campaign_id": "C02"}), ("/api/funnel", {"attribution": "first_touch"}),
        ("/api/campaigns", {"attribution": "first_touch"}),
        ("/api/timeseries", {"metric": "registrations", "cumulative": "true"}),
        ("/api/diagnostics", {}), ("/api/recommendations", {"as_of": "2025-03-15"}),
        ("/api/budget-reallocation", {"total_budget_inr": 320000}), ("/api/data-quality", {}),
        ("/api/targets", {}), ("/api/daily", {"campaign_id": "C01", "limit": 5}), ("/api/tasks", {}),
        ("/api/audit", {"limit": 5}),
    ]:
        r = client.get(url, params=params)
        assert r.status_code == 200, (url, r.text)
    assert client.get("/api/health").json()["loaded"] is True
    m = client.get("/api/meta").json()
    assert m["default_as_of"] == "2025-04-20" and len(m["campaigns"]) == 7
    assert len(client.get("/api/daily", params={"campaign_id": "C01", "limit": 5}).json()) == 5


def test_errors_are_4xx_with_detail(client):
    for url, params, code in [
        ("/api/overview", {"as_of": "yesterday"}, 400),
        ("/api/timeseries", {"metric": "nope"}, 400),
        ("/api/funnel", {"campaign_id": "C99"}, 404),
        ("/api/campaigns", {"attribution": "last_touch"}, 422),
    ]:
        r = client.get(url, params=params)
        assert r.status_code == code and "detail" in r.json(), (url, r.text)
    assert client.patch("/api/tasks/999999", json={"status": "done"}).status_code == 404
    assert client.patch("/api/campaigns/C01", json={"status": "flying"}).status_code == 422
    assert client.post("/api/tasks", json={"title": "x", "campaign_id": "C99"}).status_code == 400


def test_tasks_crud_and_audit(client):
    n0 = len(client.get("/api/audit", params={"limit": 5000}).json())
    t = client.post("/api/tasks", json={"title": "Reminder push", "campaign_id": "C02", "due_date": "2025-04-05",
                                        "priority": "P0"}).json()
    assert t["status"] == "todo" and t["source"] == "manual"
    t2 = client.patch(f"/api/tasks/{t['id']}", json={"status": "done"}).json()
    assert t2["status"] == "done"
    assert any(x["id"] == t["id"] for x in client.get("/api/tasks", params={"campaign_id": "C02"}).json())
    assert client.delete(f"/api/tasks/{t['id']}").status_code == 200
    log = client.get("/api/audit", params={"limit": 5000}).json()
    assert len(log) == n0 + 3
    assert [x["action"] for x in log[:3]] == ["delete", "update", "create"]
    assert log[1]["diff"]["status"] == {"from": "todo", "to": "done"}


def test_edit_daily_changes_analytics(client):
    before = kpis(client)
    before_14 = kpis(client, "2025-03-14")["spend_inr"]
    camp_before = {r["campaign_id"]: r for r in client.get("/api/campaigns", params={"as_of": "2025-03-15"}).json()}
    r = client.post("/api/daily", json={"campaign_id": "C02", "activity_date": "2025-03-15",
                                        "marketing_spend_inr": 10000, "impressions": 5000, "clicks": 50})
    assert r.status_code == 201
    aid = r.json()["activity_id"]
    after = kpis(client)
    assert after["spend_inr"] == before["spend_inr"] + 10000
    assert after["anonymous_events"]["impressions"] == before["anonymous_events"]["impressions"] + 5000
    camp_after = {x["campaign_id"]: x for x in client.get("/api/campaigns", params={"as_of": "2025-03-15"}).json()}
    assert camp_after["C02"]["spend_inr"] == camp_before["C02"]["spend_inr"] + 10000
    assert camp_after["C02"]["cpr_inr"] > camp_before["C02"]["cpr_inr"]
    # not visible the day before (as-of correct)
    assert kpis(client, "2025-03-14")["spend_inr"] == before_14
    client.patch(f"/api/daily/{aid}", json={"marketing_spend_inr": -500})
    assert kpis(client)["spend_inr"] == before["spend_inr"] - 500
    assert client.delete(f"/api/daily/{aid}").status_code == 200
    assert kpis(client)["spend_inr"] == before["spend_inr"]


def test_campaign_status_changes_decisions(client):
    r = client.patch("/api/campaigns/C04", json={"status": "paused", "planned_budget_inr": 40000, "notes": "test"})
    assert r.status_code == 200 and r.json()["status"] == "paused"
    b = client.get("/api/budget-reallocation", params={"as_of": "2025-03-15"}).json()
    assert {"campaign_id": "C04", "reason": "status 'paused'"} in b["excluded"]
    assert next(x for x in b["allocations"] if x["campaign_id"] == "C04")["after_inr"] == 0
    rows = {x["campaign_id"]: x for x in client.get("/api/campaigns").json()}
    assert rows["C04"]["status"] == "paused" and rows["C04"]["planned_budget_inr"] == 40000
    client.patch("/api/campaigns/C04", json={"status": "active", "planned_budget_inr": None})
    new = client.post("/api/campaigns", json={"campaign_name": "Metro Posters", "channel": "ooh"}).json()
    assert new["campaign_id"] == "C08" and new["status"] == "planned"
    assert any(x["campaign_id"] == "C08" for x in client.get("/api/campaigns").json())


def test_new_target_version_changes_progress(client):
    o = client.get("/api/overview").json()
    r = client.post("/api/targets", json={"registration_goal": 4000, "target_version": "stretch"})
    assert r.status_code == 201
    o2 = client.get("/api/overview").json()
    assert o2["targets"]["version"] == "stretch" and o2["targets"]["registration_goal"] == 4000
    assert o2["progress"]["registration_pct"] < o["progress"]["registration_pct"]
    # unchanged fields carried over from the previous version
    assert o2["targets"]["marketing_budget_inr"] == o["targets"]["marketing_budget_inr"]
    # an earlier as_of still sees the old plan
    assert client.get("/api/overview", params={"as_of": "2025-03-15"}).json()["targets"]["version"] == "Attendee revised plan"


def test_upload_and_reset(client):
    sheets = pd.read_excel(db.DEFAULT_XLSX, sheet_name=None)
    dm = sheets["Daily Marketing"]
    dm.loc[dm.activity_id == "AD-C01-0125", "marketing_spend_inr"] += 7000
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as w:
        for name, df in sheets.items():
            df.to_excel(w, sheet_name=name, index=False)
    client.post("/api/tasks", json={"title": "survives upload"})
    base = kpis(client, "2025-04-20")["spend_inr"]
    r = client.post("/api/admin/upload", files={"file": ("changed.xlsx", buf.getvalue(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200, r.text
    assert kpis(client, "2025-04-20")["spend_inr"] == base + 7000
    assert any(t["title"] == "survives upload" for t in client.get("/api/tasks").json())
    assert any(x["campaign_id"] == "C08" for x in client.get("/api/campaigns").json())  # app campaign kept
    bad = client.post("/api/admin/upload", files={"file": ("bad.xlsx", b"not a workbook", "application/octet-stream")})
    assert bad.status_code == 400
    assert kpis(client, "2025-04-20")["spend_inr"] == base + 7000  # DB untouched by the bad upload
    r = client.post("/api/admin/reset")
    assert r.status_code == 200
    assert kpis(client, "2025-04-20")["spend_inr"] == 274000
    assert client.get("/api/tasks").json() == []
    assert len(client.get("/api/targets").json()) == 2
    assert {x["status"] for x in client.get("/api/campaigns").json() if x["campaign_id"] != "unattributed"} == {"active"}
    assert client.get("/api/audit", params={"limit": 1}).json()[0]["action"] == "reset"


def test_static_and_spa_fallback(client):
    r = client.get("/")
    assert r.status_code == 200
    assert client.get("/some/client/route").status_code == 200
    assert client.get("/api/does-not-exist").status_code == 404


def test_campaign_notes_returned_by_gets(client):
    client.patch("/api/campaigns/C05", json={"notes": "call top referrers"})
    meta = {c["campaign_id"]: c for c in client.get("/api/meta").json()["campaigns"]}
    rows = {c["campaign_id"]: c for c in client.get("/api/campaigns").json()}
    for c in (meta["C05"], rows["C05"]):
        assert c["notes"] == "call top referrers"
        assert c["objective"] and c["target_audience"]
        assert c["planned_start_at"].endswith("+05:30") and c["planned_end_at"] and c["updated_at"]
    assert rows["unattributed"]["notes"] is None
