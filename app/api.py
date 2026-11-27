"""HTTP API (CONTRACT §5). All analytics read live from SQLite; all writes go through app.db helpers
(which append audit_log and trigger the HF backup)."""
from __future__ import annotations

import sqlite3
from typing import Iterator, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict

from app import db, etl, metrics

router = APIRouter(prefix="/api")


def get_db() -> Iterator[sqlite3.Connection]:
    conn = db.get_conn()
    try:
        yield conn
    finally:
        conn.close()


def _call(fn, *args, **kwargs):
    """Run a metrics/db function and map domain errors to HTTP errors."""
    try:
        return fn(*args, **kwargs)
    except db.NotFound as e:
        raise HTTPException(404, str(e).strip("'\""))
    except LookupError as e:
        raise HTTPException(404, str(e).strip("'\""))
    except (ValueError, db.ValidationError) as e:
        raise HTTPException(400, str(e))


AsOf = Query(None, description="YYYY-MM-DD, end of day IST; default = event.history_end")
Attribution = Query("registration", pattern="^(registration|first_touch)$")


# ------------------------------------------------------------------------------------------- read
@router.get("/health")
def health(conn: sqlite3.Connection = Depends(get_db)):
    return {"ok": True, "loaded": db.is_loaded(conn), "db_path": str(db.db_path().name)}


@router.get("/meta")
def meta(conn: sqlite3.Connection = Depends(get_db)):
    ev = metrics._event(conn)
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    dates = [q("SELECT MIN(activity_date) FROM campaign_daily"), q("SELECT MAX(activity_date) FROM campaign_daily"),
             q("SELECT MIN(substr(first_seen_at,1,10)) FROM people"), q("SELECT MAX(substr(occurred_at,1,10)) FROM checkins"),
             q("SELECT MAX(substr(occurred_at,1,10)) FROM lead_interactions")]
    dates = [d for d in dates if d]
    campaigns = db.rows(conn, "SELECT campaign_id, campaign_name, channel, owner_name, owner_id, status, "
                              "planned_budget_inr, planned_start_at, planned_end_at, notes, objective, target_audience, "
                              "updated_at FROM campaigns ORDER BY campaign_id")
    owners = db.rows(conn, "SELECT DISTINCT owner_id, owner_name FROM campaigns WHERE owner_name IS NOT NULL ORDER BY owner_name")
    return {
        "event": ev,
        "default_as_of": ev["history_end"],
        "min_date": min([ev["history_start"], *dates]),
        "max_date": max([ev["history_end"], *dates]),
        "campaigns": campaigns,
        "owners": owners,
        "statuses": {"campaign": list(db.CAMPAIGN_STATUSES), "task": list(db.TASK_STATUSES),
                     "task_priority": list(db.TASK_PRIORITIES), "registration": list(metrics.STATUSES)},
        "timeseries_metrics": list(metrics.TIMESERIES_METRICS),
        "attributions": ["registration", "first_touch"],
    }


@router.get("/overview")
def overview(as_of: str | None = AsOf, conn: sqlite3.Connection = Depends(get_db)):
    return _call(metrics.overview, conn, as_of)


@router.get("/funnel")
def funnel(as_of: str | None = AsOf, campaign_id: str | None = None, attribution: str = Attribution,
           conn: sqlite3.Connection = Depends(get_db)):
    return _call(metrics.funnel, conn, as_of, campaign_id=campaign_id or None, attribution=attribution)


@router.get("/campaigns")
def campaigns(as_of: str | None = AsOf, attribution: str = Attribution, conn: sqlite3.Connection = Depends(get_db)):
    return _call(metrics.campaign_table, conn, as_of, attribution=attribution)


@router.get("/timeseries")
def timeseries(metric: str = Query(...), as_of: str | None = AsOf, campaign_id: str | None = None,
               cumulative: bool = False, conn: sqlite3.Connection = Depends(get_db)):
    return _call(metrics.timeseries, conn, metric, as_of, campaign_id=campaign_id or None, cumulative=cumulative)


@router.get("/diagnostics")
def diagnostics(as_of: str | None = AsOf, conn: sqlite3.Connection = Depends(get_db)):
    return _call(metrics.diagnostics, conn, as_of)


@router.get("/recommendations")
def recommendations(as_of: str | None = AsOf, conn: sqlite3.Connection = Depends(get_db)):
    return _call(metrics.recommendations, conn, as_of)


@router.get("/budget-reallocation")
def budget_reallocation(as_of: str | None = AsOf, total_budget_inr: int | None = Query(None, ge=0),
                        conn: sqlite3.Connection = Depends(get_db)):
    return _call(metrics.budget_reallocation, conn, as_of, total_budget_inr=total_budget_inr)


@router.get("/data-quality")
def data_quality(conn: sqlite3.Connection = Depends(get_db)):
    return _call(metrics.data_quality, conn)


# ------------------------------------------------------------------------------------- campaigns
class CampaignCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    campaign_name: str
    channel: str
    campaign_id: str | None = None
    target_audience: str | None = None
    objective: str | None = None
    owner_name: str | None = None
    owner_id: str | None = None
    planned_start_at: str | None = None
    planned_end_at: str | None = None
    status: Literal["planned", "active", "paused", "stopped"] | None = None
    planned_budget_inr: int | None = None
    notes: str | None = None


class CampaignPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["planned", "active", "paused", "stopped"] | None = None
    planned_budget_inr: int | None = None
    owner_name: str | None = None
    owner_id: str | None = None
    notes: str | None = None
    planned_start_at: str | None = None
    planned_end_at: str | None = None
    campaign_name: str | None = None
    channel: str | None = None
    target_audience: str | None = None
    objective: str | None = None


@router.post("/campaigns", status_code=201)
def create_campaign(body: CampaignCreate, conn: sqlite3.Connection = Depends(get_db)):
    return _call(db.create_campaign, conn, body.model_dump(exclude_none=True), "user")


@router.patch("/campaigns/{campaign_id}")
def patch_campaign(campaign_id: str, body: CampaignPatch, conn: sqlite3.Connection = Depends(get_db)):
    # exclude_unset keeps explicit nulls (e.g. clearing planned_budget_inr)
    return _call(db.update_campaign, conn, campaign_id, body.model_dump(exclude_unset=True), "user")


# ----------------------------------------------------------------------------------------- tasks
class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    description: str | None = None
    campaign_id: str | None = None
    owner_name: str | None = None
    due_date: str | None = None
    status: Literal["todo", "in_progress", "done", "blocked"] = "todo"
    priority: Literal["P0", "P1", "P2"] = "P1"
    source: Literal["manual", "copilot"] = "manual"
    linked_insight: str | None = None


class TaskPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = None
    description: str | None = None
    campaign_id: str | None = None
    owner_name: str | None = None
    due_date: str | None = None
    status: Literal["todo", "in_progress", "done", "blocked"] | None = None
    priority: Literal["P0", "P1", "P2"] | None = None
    linked_insight: str | None = None


@router.get("/tasks")
def list_tasks(status: str | None = None, campaign_id: str | None = None, conn: sqlite3.Connection = Depends(get_db)):
    return db.list_tasks(conn, status=status or None, campaign_id=campaign_id or None)


@router.post("/tasks", status_code=201)
def create_task(body: TaskCreate, conn: sqlite3.Connection = Depends(get_db)):
    return _call(db.create_task, conn, body.model_dump(exclude_none=True), "user")


@router.patch("/tasks/{task_id}")
def patch_task(task_id: int, body: TaskPatch, conn: sqlite3.Connection = Depends(get_db)):
    return _call(db.update_task, conn, task_id, body.model_dump(exclude_unset=True), "user")


@router.delete("/tasks/{task_id}")
def delete_task(task_id: int, conn: sqlite3.Connection = Depends(get_db)):
    return _call(db.delete_task, conn, task_id, "user")


# --------------------------------------------------------------------------------------- targets
class TargetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    effective_at: str | None = None
    identified_external_people_goal: int | None = None
    registration_goal: int | None = None
    unique_external_visitors_goal: int | None = None
    marketing_budget_inr: int | None = None
    target_version: str | None = None


@router.get("/targets")
def list_targets(as_of: str | None = AsOf, conn: sqlite3.Connection = Depends(get_db)):
    versions = db.list_targets(conn)
    current = _call(metrics.targets_at, conn, as_of)
    for v in versions:
        v["in_effect"] = v["id"] == current.get("id")
    return versions


@router.post("/targets", status_code=201)
def create_target(body: TargetCreate, conn: sqlite3.Connection = Depends(get_db)):
    return _call(db.add_target_version, conn, body.model_dump(exclude_none=True), "user")


# ---------------------------------------------------------------------------------- daily rows
class DailyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    campaign_id: str
    activity_date: str
    impressions: int = 0
    clicks: int = 0
    reported_reach: int = 0
    landing_page_sessions: int = 0
    registration_starts: int = 0
    marketing_spend_inr: int = 0
    platform: str | None = None
    activity_id: str | None = None


class DailyPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    activity_date: str | None = None
    impressions: int | None = None
    clicks: int | None = None
    reported_reach: int | None = None
    landing_page_sessions: int | None = None
    registration_starts: int | None = None
    marketing_spend_inr: int | None = None
    platform: str | None = None


@router.get("/daily")
def list_daily(campaign_id: str | None = None, start: str | None = None, end: str | None = None,
               limit: int = Query(500, ge=1, le=10000), conn: sqlite3.Connection = Depends(get_db)):
    return _call(db.list_daily, conn, campaign_id=campaign_id or None, start=start or None, end=end or None, limit=limit)


@router.post("/daily", status_code=201)
def create_daily(body: DailyCreate, conn: sqlite3.Connection = Depends(get_db)):
    return _call(db.add_daily_row, conn, body.model_dump(exclude_none=True), "user")


@router.patch("/daily/{activity_id}")
def patch_daily(activity_id: str, body: DailyPatch, conn: sqlite3.Connection = Depends(get_db)):
    return _call(db.update_daily_row, conn, activity_id, body.model_dump(exclude_none=True), "user")


@router.delete("/daily/{activity_id}")
def delete_daily(activity_id: str, conn: sqlite3.Connection = Depends(get_db)):
    return _call(db.delete_daily_row, conn, activity_id, "user")


# ----------------------------------------------------------------------------------- audit/admin
@router.get("/audit")
def audit(limit: int = Query(100, ge=1, le=5000), conn: sqlite3.Connection = Depends(get_db)):
    return db.list_audit(conn, limit)


@router.post("/admin/reset")
def admin_reset(conn: sqlite3.Connection = Depends(get_db)):
    """Reload the original xlsx; wipes tasks and campaign app fields (audit_log is kept)."""
    try:
        report = etl.run_etl(db.DEFAULT_XLSX, conn, keep_app_data=False, actor="user")
    except etl.ETLError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "source": db.DEFAULT_XLSX.name, "etl_report": report}


@router.post("/admin/upload")
async def admin_upload(file: UploadFile = File(...), conn: sqlite3.Connection = Depends(get_db)):
    """Replace source data with an uploaded xlsx (same sheets). Validated fully before the DB changes;
    tasks and campaign status/budget/notes are kept for campaign_ids that still exist."""
    name = (file.filename or "upload.xlsx")
    if not name.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(400, "upload an .xlsx workbook with the same sheets as the source dataset")
    data = await file.read()
    if not data:
        raise HTTPException(400, "empty file")
    try:
        report = etl.run_etl(data, conn, keep_app_data=True, actor="user", source_name=name)
    except etl.ETLError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "source": name, "etl_report": report}

