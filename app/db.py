"""SQLite access layer: connection, schema and every app-side write.

All writes made by the HTTP API *and* by the copilot's confirm endpoint go through the helper
functions in this module, so validation, ``updated_at`` stamping, ``audit_log`` rows and the
HF backup trigger (``storage_sync.schedule_upload``) are identical for both paths.

Errors:
  * ``NotFound``         -> the API maps it to HTTP 404
  * ``ValidationError``  -> the API maps it to HTTP 400 (subclass of ``ValueError``)
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = ROOT / "var" / "app.db"
DEFAULT_XLSX = ROOT / "data" / "raw" / "attendee_dataset.xlsx"
IST = timezone(timedelta(hours=5, minutes=30), name="Asia/Kolkata")

ACTORS = {"user", "copilot", "system"}
CAMPAIGN_STATUSES = ("planned", "active", "paused", "stopped")
TASK_STATUSES = ("todo", "in_progress", "done", "blocked")
TASK_PRIORITIES = ("P0", "P1", "P2")
TASK_SOURCES = ("manual", "copilot")


class NotFound(LookupError):
    """Entity does not exist (HTTP 404)."""


class ValidationError(ValueError):
    """Bad input for a write (HTTP 400)."""


# --------------------------------------------------------------------------------------------
# Schema
# --------------------------------------------------------------------------------------------
# Source tables mirror the xlsx sheets (field guide names). Column order = sheet order.
# type: 'text' | 'ts' (ISO-8601 with +05:30) | 'date' (YYYY-MM-DD) | 'int' | 'bool'
SOURCE_TABLES: dict[str, dict[str, Any]] = {
    "event": {
        "sheet": "Event",
        "key": None,
        "columns": [
            ("event_name", "text"), ("history_start", "date"), ("history_end", "date"),
            ("event_starts_at", "ts"), ("event_ends_at", "ts"), ("timezone", "text"),
            ("currency", "text"), ("fictional", "bool"),
        ],
    },
    "targets": {
        "sheet": "Targets",
        "key": None,
        "columns": [
            ("effective_at", "ts"), ("identified_external_people_goal", "int"),
            ("registration_goal", "int"), ("unique_external_visitors_goal", "int"),
            ("marketing_budget_inr", "int"), ("target_version", "text"),
        ],
    },
    "campaigns": {
        "sheet": "Campaigns",
        "key": "campaign_id",
        "columns": [
            ("campaign_name", "text"), ("channel", "text"), ("target_audience", "text"),
            ("objective", "text"), ("owner_name", "text"), ("created_at", "ts"),
            ("planned_start_at", "ts"), ("planned_end_at", "ts"), ("campaign_id", "text"),
            ("owner_id", "text"),
        ],
    },
    "campaign_daily": {
        "sheet": "Daily Marketing",
        "key": "activity_id",
        "columns": [
            ("campaign_name", "text"), ("owner_name", "text"), ("activity_date", "date"),
            ("impressions", "int"), ("clicks", "int"), ("reported_reach", "int"),
            ("landing_page_sessions", "int"), ("registration_starts", "int"),
            ("marketing_spend_inr", "int"), ("platform", "text"), ("activity_id", "text"),
            ("campaign_id", "text"), ("owner_id", "text"),
        ],
    },
    "people": {
        "sheet": "People",
        "key": "person_id",
        "columns": [
            ("person_name", "text"), ("person_type", "text"), ("first_seen_at", "ts"),
            ("first_touch_source", "text"), ("first_campaign_name", "text"), ("owner_name", "text"),
            ("person_id", "text"), ("first_campaign_id", "text"), ("owner_id", "text"),
        ],
    },
    "lead_interactions": {
        "sheet": "Interest and Engagement",
        "key": "interaction_id",
        "columns": [
            ("person_name", "text"), ("campaign_name", "text"), ("owner_name", "text"),
            ("occurred_at", "ts"), ("event_type", "text"), ("detail", "text"),
            ("interaction_id", "text"), ("person_id", "text"), ("campaign_id", "text"),
            ("owner_id", "text"),
        ],
    },
    "registrations": {
        "sheet": "Registrations",
        "key": "registration_id",
        "columns": [
            ("person_name", "text"), ("campaign_name", "text"), ("owner_name", "text"),
            ("registered_at", "ts"), ("registration_id", "text"), ("person_id", "text"),
            ("campaign_id", "text"), ("owner_id", "text"),
        ],
    },
    "registration_history": {
        "sheet": "Registration History",
        "key": "history_id",
        "columns": [
            ("person_name", "text"), ("campaign_name", "text"), ("owner_name", "text"),
            ("effective_at", "ts"), ("status", "text"), ("history_id", "text"),
            ("registration_id", "text"), ("person_id", "text"), ("campaign_id", "text"),
            ("owner_id", "text"),
        ],
    },
    "checkins": {
        "sheet": "Check-ins",
        "key": "event_id",
        "columns": [
            ("person_name", "text"), ("campaign_name", "text"), ("owner_name", "text"),
            ("occurred_at", "ts"), ("result", "text"), ("verification", "text"),
            ("source", "text"), ("event_id", "text"), ("person_id", "text"),
            ("registration_id", "text"), ("campaign_id", "text"), ("owner_id", "text"),
        ],
    },
}

# App-owned columns appended to `campaigns` (not source data).
CAMPAIGN_APP_COLUMNS = [
    ("status", "TEXT DEFAULT 'active'"),
    ("planned_budget_inr", "INTEGER"),
    ("notes", "TEXT"),
    ("updated_at", "TEXT"),
]

_SQL_TYPE = {"text": "TEXT", "ts": "TEXT", "date": "TEXT", "int": "INTEGER", "bool": "INTEGER"}

INDEXES = [
    "CREATE INDEX IF NOT EXISTS ix_daily_date ON campaign_daily(activity_date)",
    "CREATE INDEX IF NOT EXISTS ix_daily_campaign ON campaign_daily(campaign_id)",
    "CREATE INDEX IF NOT EXISTS ix_people_seen ON people(first_seen_at)",
    "CREATE INDEX IF NOT EXISTS ix_li_person ON lead_interactions(person_id)",
    "CREATE INDEX IF NOT EXISTS ix_li_time ON lead_interactions(occurred_at)",
    "CREATE INDEX IF NOT EXISTS ix_reg_person ON registrations(person_id)",
    "CREATE INDEX IF NOT EXISTS ix_reg_time ON registrations(registered_at)",
    "CREATE INDEX IF NOT EXISTS ix_rh_reg ON registration_history(registration_id, effective_at)",
    "CREATE INDEX IF NOT EXISTS ix_ck_person ON checkins(person_id)",
    "CREATE INDEX IF NOT EXISTS ix_ck_time ON checkins(occurred_at)",
]

APP_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT,
    campaign_id TEXT,
    owner_name TEXT,
    due_date TEXT,
    status TEXT NOT NULL DEFAULT 'todo',
    priority TEXT NOT NULL DEFAULT 'P1',
    source TEXT NOT NULL DEFAULT 'manual',
    linked_insight TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    entity TEXT NOT NULL,
    entity_id TEXT,
    action TEXT NOT NULL,
    diff_json TEXT
);
CREATE TABLE IF NOT EXISTS etl_report (
    table_name TEXT PRIMARY KEY,
    rows_in INTEGER,
    rows_out INTEGER,
    duplicates_dropped INTEGER,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def source_table_ddl(table: str) -> str:
    spec = SOURCE_TABLES[table]
    cols = []
    for name, typ in spec["columns"]:
        col = f"{name} {_SQL_TYPE[typ]}"
        if name == spec["key"]:
            col += " PRIMARY KEY"
        cols.append(col)
    if table == "campaigns":
        cols += [f"{n} {t}" for n, t in CAMPAIGN_APP_COLUMNS]
    return f"CREATE TABLE IF NOT EXISTS {table} ({', '.join(cols)})"


def db_path() -> Path:
    return Path(os.environ.get("DB_PATH") or DEFAULT_DB_PATH)


def get_conn(path: str | os.PathLike | None = None) -> sqlite3.Connection:
    """Open a connection (Row factory, WAL, foreign keys on, usable across threads)."""
    p = Path(path) if path else db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.DatabaseError:
        pass
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create any missing tables/columns (idempotent; safe on every startup)."""
    for t in SOURCE_TABLES:
        conn.execute(source_table_ddl(t))
    conn.executescript(APP_SCHEMA)
    existing = {r[1] for r in conn.execute("PRAGMA table_info(campaigns)")}
    for name, typ in CAMPAIGN_APP_COLUMNS:
        if name not in existing:
            conn.execute(f"ALTER TABLE campaigns ADD COLUMN {name} {typ}")
    for ix in INDEXES:
        conn.execute(ix)
    conn.commit()


def is_loaded(conn: sqlite3.Connection) -> bool:
    """True when the source tables exist and the event row is present."""
    try:
        return conn.execute("SELECT COUNT(*) FROM event").fetchone()[0] > 0
    except sqlite3.DatabaseError:
        return False


# --------------------------------------------------------------------------------------------
# Small utilities
# --------------------------------------------------------------------------------------------
def now_iso() -> str:
    return datetime.now(IST).replace(microsecond=0).isoformat()


def rows(conn: sqlite3.Connection, sql: str, params: Iterable = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, tuple(params))]


def row(conn: sqlite3.Connection, sql: str, params: Iterable = ()) -> dict | None:
    r = conn.execute(sql, tuple(params)).fetchone()
    return dict(r) if r else None


def _check_actor(actor: str) -> str:
    if actor not in ACTORS:
        raise ValidationError(f"actor must be one of {sorted(ACTORS)}")
    return actor


def _norm_date(value: Any, field: str) -> str:
    if value is None or value == "":
        raise ValidationError(f"{field} is required (YYYY-MM-DD)")
    s = str(value).strip()[:10]
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError as e:
        raise ValidationError(f"{field} must be YYYY-MM-DD, got {value!r}") from e


def _norm_ts(value: Any, field: str) -> str:
    """Accept 'YYYY-MM-DD' (-> 00:00 IST) or ISO datetime (naive = IST); return +05:30 ISO."""
    if value is None or value == "":
        raise ValidationError(f"{field} is required")
    s = str(value).strip().replace("Z", "+00:00")
    try:
        if len(s) == 10:
            d = datetime.fromisoformat(s + "T00:00:00")
        else:
            d = datetime.fromisoformat(s.replace(" ", "T", 1))
    except ValueError as e:
        raise ValidationError(f"{field} must be ISO date/datetime, got {value!r}") from e
    d = d.replace(tzinfo=IST) if d.tzinfo is None else d.astimezone(IST)
    return d.replace(microsecond=0).isoformat()


def _to_int(value: Any, field: str, *, allow_none: bool = False, non_negative: bool = False) -> int | None:
    if value is None or value == "":
        if allow_none:
            return None
        raise ValidationError(f"{field} is required")
    try:
        f = float(value)
    except (TypeError, ValueError) as e:
        raise ValidationError(f"{field} must be a whole number") from e
    if f != int(f):
        raise ValidationError(f"{field} must be a whole number")
    if non_negative and f < 0:
        raise ValidationError(f"{field} must be >= 0")
    return int(f)


def write_audit(conn: sqlite3.Connection, actor: str, entity: str, entity_id: Any, action: str,
                diff: Any = None, *, commit: bool = False) -> int:
    """Append one audit_log row. Callers normally commit together with their write."""
    cur = conn.execute(
        "INSERT INTO audit_log(at, actor, entity, entity_id, action, diff_json) VALUES (?,?,?,?,?,?)",
        (now_iso(), _check_actor(actor), entity, None if entity_id is None else str(entity_id), action,
         json.dumps(diff, default=str, ensure_ascii=False) if diff is not None else None),
    )
    if commit:
        conn.commit()
        _notify()
    return cur.lastrowid


def _notify() -> None:
    """Tell storage_sync that the DB changed (debounced upload; no-op without env vars)."""
    try:
        from app import storage_sync
        storage_sync.schedule_upload()
    except Exception:  # never let backup problems break a write
        pass


def _commit(conn: sqlite3.Connection) -> None:
    conn.commit()
    _notify()


def _campaign_exists(conn, campaign_id: str | None) -> None:
    if campaign_id and not conn.execute("SELECT 1 FROM campaigns WHERE campaign_id=?", (campaign_id,)).fetchone():
        raise ValidationError(f"unknown campaign_id {campaign_id!r}")


def _diff(before: dict, after: dict) -> dict:
    return {k: {"from": before.get(k), "to": v} for k, v in after.items() if before.get(k) != v}


# --------------------------------------------------------------------------------------------
# Tasks
# --------------------------------------------------------------------------------------------
TASK_FIELDS = ("title", "description", "campaign_id", "owner_name", "due_date", "status", "priority",
               "source", "linked_insight")


def _clean_task(conn, data: dict, partial: bool) -> dict:
    out: dict[str, Any] = {}
    for k in TASK_FIELDS:
        if k in data:
            out[k] = data[k]
    if not partial and not (out.get("title") or "").strip():
        raise ValidationError("title is required")
    if "title" in out:
        if not str(out["title"] or "").strip():
            raise ValidationError("title cannot be empty")
        out["title"] = str(out["title"]).strip()
    if "status" in out and out["status"] not in TASK_STATUSES:
        raise ValidationError(f"status must be one of {TASK_STATUSES}")
    if "priority" in out and out["priority"] not in TASK_PRIORITIES:
        raise ValidationError(f"priority must be one of {TASK_PRIORITIES}")
    if "source" in out and out["source"] not in TASK_SOURCES:
        raise ValidationError(f"source must be one of {TASK_SOURCES}")
    if out.get("due_date"):
        out["due_date"] = _norm_date(out["due_date"], "due_date")
    elif "due_date" in out:
        out["due_date"] = None
    if out.get("campaign_id") == "":
        out["campaign_id"] = None
    if out.get("campaign_id"):
        _campaign_exists(conn, out["campaign_id"])
    return out


def get_task(conn, task_id: int) -> dict:
    t = row(conn, "SELECT * FROM tasks WHERE id=?", (task_id,))
    if not t:
        raise NotFound(f"task {task_id} not found")
    return t


def list_tasks(conn, status: str | None = None, campaign_id: str | None = None) -> list[dict]:
    sql, params = "SELECT * FROM tasks WHERE 1=1", []
    if status:
        sql += " AND status=?"
        params.append(status)
    if campaign_id:
        sql += " AND campaign_id=?"
        params.append(campaign_id)
    sql += " ORDER BY CASE status WHEN 'done' THEN 1 ELSE 0 END, priority, due_date IS NULL, due_date, id"
    return rows(conn, sql, params)


def create_task(conn, data: dict, actor: str = "user") -> dict:
    """Create a task. data: title (required), description, campaign_id, owner_name, due_date,
    status (default todo), priority (default P1), source (default 'copilot' if actor is copilot else
    'manual'), linked_insight."""
    _check_actor(actor)
    d = _clean_task(conn, data, partial=False)
    d.setdefault("status", "todo")
    d.setdefault("priority", "P1")
    d.setdefault("source", "copilot" if actor == "copilot" else "manual")
    ts = now_iso()
    d["created_at"] = d["updated_at"] = ts
    cols = list(d)
    cur = conn.execute(f"INSERT INTO tasks({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                       [d[c] for c in cols])
    tid = cur.lastrowid
    write_audit(conn, actor, "task", tid, "create", d)
    _commit(conn)
    return get_task(conn, tid)


def update_task(conn, task_id: int, changes: dict, actor: str = "user") -> dict:
    _check_actor(actor)
    before = get_task(conn, task_id)
    d = _clean_task(conn, changes, partial=True)
    if not d:
        raise ValidationError("no editable fields supplied")
    d["updated_at"] = now_iso()
    conn.execute(f"UPDATE tasks SET {', '.join(f'{k}=?' for k in d)} WHERE id=?", [*d.values(), task_id])
    write_audit(conn, actor, "task", task_id, "update", _diff(before, d))
    _commit(conn)
    return get_task(conn, task_id)


def delete_task(conn, task_id: int, actor: str = "user") -> dict:
    _check_actor(actor)
    before = get_task(conn, task_id)
    conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    write_audit(conn, actor, "task", task_id, "delete", before)
    _commit(conn)
    return {"deleted": True, "id": task_id}


# --------------------------------------------------------------------------------------------
# Campaigns
# --------------------------------------------------------------------------------------------
CAMPAIGN_EDITABLE = ("status", "planned_budget_inr", "owner_name", "owner_id", "notes", "planned_end_at",
                     "planned_start_at", "campaign_name", "channel", "target_audience", "objective")


def get_campaign(conn, campaign_id: str) -> dict:
    c = row(conn, "SELECT * FROM campaigns WHERE campaign_id=?", (campaign_id,))
    if not c:
        raise NotFound(f"campaign {campaign_id} not found")
    return c


def _clean_campaign(data: dict) -> dict:
    out = {k: data[k] for k in CAMPAIGN_EDITABLE if k in data}
    if "status" in out and out["status"] not in CAMPAIGN_STATUSES:
        raise ValidationError(f"status must be one of {CAMPAIGN_STATUSES}")
    if "planned_budget_inr" in out:
        out["planned_budget_inr"] = _to_int(out["planned_budget_inr"], "planned_budget_inr",
                                            allow_none=True, non_negative=True)
    for k in ("planned_end_at", "planned_start_at"):
        if out.get(k):
            out[k] = _norm_ts(out[k], k)
    if "campaign_name" in out and not str(out["campaign_name"] or "").strip():
        raise ValidationError("campaign_name cannot be empty")
    return out


def update_campaign(conn, campaign_id: str, changes: dict, actor: str = "user") -> dict:
    """Edit campaign fields. App-owned: status, planned_budget_inr, notes. Plan fields:
    owner_name, planned_end_at, etc. Unknown keys are rejected."""
    _check_actor(actor)
    before = get_campaign(conn, campaign_id)
    unknown = set(changes) - set(CAMPAIGN_EDITABLE)
    if unknown:
        raise ValidationError(f"fields not editable: {sorted(unknown)}")
    d = _clean_campaign(changes)
    if not d:
        raise ValidationError("no editable fields supplied")
    d["updated_at"] = now_iso()
    conn.execute(f"UPDATE campaigns SET {', '.join(f'{k}=?' for k in d)} WHERE campaign_id=?",
                 [*d.values(), campaign_id])
    write_audit(conn, actor, "campaign", campaign_id, "update", _diff(before, d))
    _commit(conn)
    return get_campaign(conn, campaign_id)


def add_campaign_note(conn, campaign_id: str, note: str, actor: str = "user") -> dict:
    """Append a dated line to campaigns.notes (used by the copilot's add_note action)."""
    if not (note or "").strip():
        raise ValidationError("note cannot be empty")
    c = get_campaign(conn, campaign_id)
    line = f"[{now_iso()[:16].replace('T', ' ')} {actor}] {note.strip()}"
    notes = (c.get("notes") + "\n" + line) if c.get("notes") else line
    conn.execute("UPDATE campaigns SET notes=?, updated_at=? WHERE campaign_id=?", (notes, now_iso(), campaign_id))
    write_audit(conn, actor, "campaign", campaign_id, "add_note", {"note": note.strip()})
    _commit(conn)
    return get_campaign(conn, campaign_id)


def create_campaign(conn, data: dict, actor: str = "user") -> dict:
    """Add a new (app-created) campaign. Required: campaign_name, channel. campaign_id is generated
    (C08, C09, ...) unless supplied. Default status 'planned'."""
    _check_actor(actor)
    name = str(data.get("campaign_name") or "").strip()
    if not name:
        raise ValidationError("campaign_name is required")
    if not str(data.get("channel") or "").strip():
        raise ValidationError("channel is required")
    cid = str(data.get("campaign_id") or "").strip()
    if cid:
        if conn.execute("SELECT 1 FROM campaigns WHERE campaign_id=?", (cid,)).fetchone():
            raise ValidationError(f"campaign_id {cid} already exists")
    else:
        n = 1
        for (existing,) in conn.execute("SELECT campaign_id FROM campaigns"):
            if existing and existing[0] == "C" and existing[1:].isdigit():
                n = max(n, int(existing[1:]) + 1)
        cid = f"C{n:02d}"
    d = _clean_campaign({k: v for k, v in data.items() if k in CAMPAIGN_EDITABLE})
    d.update(campaign_id=cid, campaign_name=name, channel=str(data["channel"]).strip(),
             created_at=now_iso(), updated_at=now_iso())
    d.setdefault("status", "planned")
    cols = list(d)
    conn.execute(f"INSERT INTO campaigns({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                 [d[c] for c in cols])
    write_audit(conn, actor, "campaign", cid, "create", d)
    _commit(conn)
    return get_campaign(conn, cid)


# --------------------------------------------------------------------------------------------
# Daily marketing rows
# --------------------------------------------------------------------------------------------
DAILY_NUMERIC = ("impressions", "clicks", "reported_reach", "landing_page_sessions", "registration_starts")


def get_daily(conn, activity_id: str) -> dict:
    r = row(conn, "SELECT * FROM campaign_daily WHERE activity_id=?", (activity_id,))
    if not r:
        raise NotFound(f"daily row {activity_id} not found")
    return r


def list_daily(conn, campaign_id: str | None = None, start: str | None = None, end: str | None = None,
               limit: int = 500) -> list[dict]:
    sql, params = "SELECT * FROM campaign_daily WHERE 1=1", []
    if campaign_id:
        sql += " AND campaign_id=?"
        params.append(campaign_id)
    if start:
        sql += " AND activity_date>=?"
        params.append(_norm_date(start, "start"))
    if end:
        sql += " AND activity_date<=?"
        params.append(_norm_date(end, "end"))
    sql += " ORDER BY activity_date DESC, campaign_id LIMIT ?"
    params.append(max(1, min(int(limit or 500), 10000)))
    return rows(conn, sql, params)


def add_daily_row(conn, data: dict, actor: str = "user") -> dict:
    """Add a campaign_daily row. Required: campaign_id, activity_date. Counts default 0, spend may be
    negative (vendor credit). activity_id generated as 'APP-<campaign>-<yyyymmdd>-<n>' unless given;
    platform defaults to 'manual entry (app)' so app rows are distinguishable from source rows."""
    _check_actor(actor)
    cid = data.get("campaign_id")
    if not cid:
        raise ValidationError("campaign_id is required")
    camp = get_campaign(conn, cid) if conn.execute(
        "SELECT 1 FROM campaigns WHERE campaign_id=?", (cid,)).fetchone() else None
    if camp is None:
        raise ValidationError(f"unknown campaign_id {cid!r}")
    d: dict[str, Any] = {"campaign_id": cid, "activity_date": _norm_date(data.get("activity_date"), "activity_date")}
    for k in DAILY_NUMERIC:
        d[k] = _to_int(data.get(k, 0) or 0, k, non_negative=True)
    d["marketing_spend_inr"] = _to_int(data.get("marketing_spend_inr", 0) or 0, "marketing_spend_inr")
    d["platform"] = data.get("platform") or "manual entry (app)"
    d["campaign_name"] = camp["campaign_name"]
    d["owner_name"] = camp.get("owner_name")
    d["owner_id"] = camp.get("owner_id")
    aid = str(data.get("activity_id") or "").strip()
    if not aid:
        base = f"APP-{cid}-{d['activity_date'].replace('-', '')}"
        n = 1
        while conn.execute("SELECT 1 FROM campaign_daily WHERE activity_id=?", (f"{base}-{n}",)).fetchone():
            n += 1
        aid = f"{base}-{n}"
    elif conn.execute("SELECT 1 FROM campaign_daily WHERE activity_id=?", (aid,)).fetchone():
        raise ValidationError(f"activity_id {aid} already exists")
    d["activity_id"] = aid
    cols = list(d)
    conn.execute(f"INSERT INTO campaign_daily({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                 [d[c] for c in cols])
    write_audit(conn, actor, "campaign_daily", aid, "create", d)
    _commit(conn)
    return get_daily(conn, aid)


def update_daily_row(conn, activity_id: str, changes: dict, actor: str = "user") -> dict:
    _check_actor(actor)
    before = get_daily(conn, activity_id)
    allowed = set(DAILY_NUMERIC) | {"marketing_spend_inr", "activity_date", "platform"}
    unknown = set(changes) - allowed
    if unknown:
        raise ValidationError(f"fields not editable: {sorted(unknown)}")
    d: dict[str, Any] = {}
    for k, v in changes.items():
        if k in DAILY_NUMERIC:
            d[k] = _to_int(v, k, non_negative=True)
        elif k == "marketing_spend_inr":
            d[k] = _to_int(v, k)
        elif k == "activity_date":
            d[k] = _norm_date(v, k)
        else:
            d[k] = v
    if not d:
        raise ValidationError("no editable fields supplied")
    conn.execute(f"UPDATE campaign_daily SET {', '.join(f'{k}=?' for k in d)} WHERE activity_id=?",
                 [*d.values(), activity_id])
    write_audit(conn, actor, "campaign_daily", activity_id, "update", _diff(before, d))
    _commit(conn)
    return get_daily(conn, activity_id)


def delete_daily_row(conn, activity_id: str, actor: str = "user") -> dict:
    _check_actor(actor)
    before = get_daily(conn, activity_id)
    conn.execute("DELETE FROM campaign_daily WHERE activity_id=?", (activity_id,))
    write_audit(conn, actor, "campaign_daily", activity_id, "delete", before)
    _commit(conn)
    return {"deleted": True, "activity_id": activity_id}


# --------------------------------------------------------------------------------------------
# Targets
# --------------------------------------------------------------------------------------------
TARGET_FIELDS = ("identified_external_people_goal", "registration_goal", "unique_external_visitors_goal",
                 "marketing_budget_inr")


def list_targets(conn) -> list[dict]:
    return rows(conn, "SELECT rowid AS id, * FROM targets ORDER BY effective_at, rowid")


def add_target_version(conn, data: dict, actor: str = "user") -> dict:
    """Append a new full targets version. Missing goal fields are copied from the latest existing
    version. effective_at defaults to end of the dataset's history_end day (so the new version is
    in effect at the default as_of); pass an explicit effective_at for an earlier/later date."""
    _check_actor(actor)
    latest = row(conn, "SELECT * FROM targets ORDER BY effective_at DESC, rowid DESC LIMIT 1") or {}
    d: dict[str, Any] = {}
    for k in TARGET_FIELDS:
        v = data.get(k, latest.get(k))
        d[k] = _to_int(v, k, non_negative=True)
    if data.get("effective_at"):
        d["effective_at"] = _norm_ts(data["effective_at"], "effective_at")
    else:
        ev = row(conn, "SELECT history_end FROM event LIMIT 1") or {}
        d["effective_at"] = f"{ev.get('history_end') or now_iso()[:10]}T23:59:00+05:30"
    d["target_version"] = (data.get("target_version") or "").strip() or f"App revision {now_iso()[:16]}"
    cols = list(d)
    cur = conn.execute(f"INSERT INTO targets({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                       [d[c] for c in cols])
    write_audit(conn, actor, "targets", cur.lastrowid, "create", d)
    _commit(conn)
    return row(conn, "SELECT rowid AS id, * FROM targets WHERE rowid=?", (cur.lastrowid,))


# --------------------------------------------------------------------------------------------
# Audit
# --------------------------------------------------------------------------------------------
def list_audit(conn, limit: int = 100) -> list[dict]:
    out = rows(conn, "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (max(1, min(int(limit or 100), 5000)),))
    for r in out:
        try:
            r["diff"] = json.loads(r["diff_json"]) if r.get("diff_json") else None
        except ValueError:
            r["diff"] = None
    return out
