"""Load the attendee xlsx into SQLite source tables.

Rules (docs/CONTRACT.md §2-3):
  * one table per sheet, columns = field-guide names (headers are snake_cased, so "Activity Date"
    also works); unknown extra columns are ignored, missing non-key columns become NULL;
  * timestamps -> ISO-8601 text with +05:30 (naive values are taken to be IST, values with another
    offset are converted to IST); dates -> YYYY-MM-DD;
  * enum-like text columns are trimmed and lower-cased (e.g. 'Admitted ' -> 'admitted');
  * blank strings -> NULL (e.g. blank campaign_id on walk-in check-ins = unattributed);
  * exact repeated stable IDs are import copies and are kept once; if the same ID appears with
    different content, the first row is kept and the conflict is written to etl_report.notes;
  * counts for every table go to etl_report(table_name, rows_in, rows_out, duplicates_dropped, notes).

The workbook is parsed and validated completely *before* the DB is touched, then all tables are
replaced inside a single transaction, so a bad upload never leaves a half-loaded DB.

CLI:  python -m app.etl --xlsx data/raw/attendee_dataset.xlsx --db var/app.db
"""
from __future__ import annotations

import argparse
import math
import re
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from app import db

ENUM_COLUMNS = {"person_type", "first_touch_source", "event_type", "status", "result", "verification",
                "source", "channel"}
ID_COLUMNS = {"campaign_id", "owner_id", "person_id", "registration_id", "history_id", "event_id",
              "activity_id", "interaction_id", "first_campaign_id"}
REQUIRED = {  # columns without which a table is unusable
    "event": ["event_name", "history_start", "history_end", "event_starts_at"],
    "targets": ["effective_at", "registration_goal"],
    "campaigns": ["campaign_id"],
    "campaign_daily": ["activity_id", "campaign_id", "activity_date"],
    "people": ["person_id", "person_type", "first_seen_at"],
    "lead_interactions": ["interaction_id", "person_id", "occurred_at", "event_type"],
    "registrations": ["registration_id", "person_id", "registered_at"],
    "registration_history": ["history_id", "registration_id", "effective_at", "status"],
    "checkins": ["event_id", "person_id", "occurred_at", "result", "verification"],
}


class ETLError(ValueError):
    """The workbook cannot be loaded (missing sheet/column, unparseable values)."""


def _snake(s: Any) -> str:
    s = re.sub(r"[^0-9a-zA-Z]+", "_", str(s).strip()).strip("_").lower()
    return s


def _is_blank(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and math.isnan(v):
        return True
    try:
        if v is pd.NaT or (not isinstance(v, (str, bytes)) and pd.isna(v)):
            return True
    except (TypeError, ValueError):
        pass
    return isinstance(v, str) and v.strip() == ""


def to_ts(v: Any) -> str | None:
    """Normalise any datetime-ish value to 'YYYY-MM-DDTHH:MM:SS+05:30' (naive = IST)."""
    if _is_blank(v):
        return None
    if isinstance(v, str):
        s = v.strip().replace("Z", "+00:00")
        try:
            v = pd.Timestamp(s)
        except (ValueError, TypeError) as e:
            raise ETLError(f"cannot parse timestamp {v!r}") from e
    elif isinstance(v, (datetime, date)):
        v = pd.Timestamp(v)
    elif isinstance(v, (int, float)):  # Excel serial number
        v = pd.Timestamp("1899-12-30") + pd.to_timedelta(float(v), unit="D")
    if not isinstance(v, pd.Timestamp):
        raise ETLError(f"cannot parse timestamp {v!r}")
    py = v.to_pydatetime()
    py = py.replace(tzinfo=db.IST) if py.tzinfo is None else py.astimezone(db.IST)
    return py.replace(microsecond=0).isoformat()


def to_date(v: Any) -> str | None:
    """Normalise to 'YYYY-MM-DD'. A timestamp with an offset is first converted to IST."""
    if _is_blank(v):
        return None
    if isinstance(v, str) and len(v.strip()) == 10:
        try:
            return date.fromisoformat(v.strip()).isoformat()
        except ValueError:
            pass
    ts = to_ts(v)
    return ts[:10] if ts else None


def to_int(v: Any) -> int | None:
    if _is_blank(v):
        return None
    if isinstance(v, str):
        v = v.strip().replace(",", "")
    try:
        f = float(v)
    except (TypeError, ValueError) as e:
        raise ETLError(f"cannot parse number {v!r}") from e
    return int(round(f))


def to_bool(v: Any) -> int | None:
    if _is_blank(v):
        return None
    if isinstance(v, str):
        return 1 if v.strip().lower() in {"true", "1", "yes", "y", "t"} else 0
    return 1 if bool(v) else 0


def to_text(v: Any, col: str) -> str | None:
    if _is_blank(v):
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    if col in ENUM_COLUMNS:
        s = s.lower()
    return s or None


_CONVERT = {"ts": to_ts, "date": to_date, "int": to_int, "bool": to_bool}


def _find_sheet(sheets: dict[str, pd.DataFrame], wanted: str, table: str) -> pd.DataFrame:
    norm = {_snake(k): k for k in sheets}
    for cand in (_snake(wanted), _snake(table)):
        if cand in norm:
            return sheets[norm[cand]]
    raise ETLError(f"sheet {wanted!r} not found (have: {list(sheets)})")


def parse_workbook(xlsx: str | Path | bytes) -> dict[str, dict[str, Any]]:
    """Read + clean every source sheet. Returns {table: {"rows": [tuple...], "report": {...}}}.
    Raises ETLError on structural problems."""
    try:
        src = xlsx if not isinstance(xlsx, (bytes, bytearray)) else __import__("io").BytesIO(xlsx)
        sheets = pd.read_excel(src, sheet_name=None, dtype=object)
    except ETLError:
        raise
    except Exception as e:  # noqa: BLE001 - openpyxl raises many types
        raise ETLError(f"cannot read workbook: {e}") from e

    out: dict[str, dict[str, Any]] = {}
    for table, spec in db.SOURCE_TABLES.items():
        df = _find_sheet(sheets, spec["sheet"], table)
        df = df.rename(columns={c: _snake(c) for c in df.columns})
        df = df.loc[:, ~df.columns.duplicated()]
        missing = [c for c in REQUIRED[table] if c not in df.columns]
        if missing:
            raise ETLError(f"sheet {spec['sheet']!r} is missing required column(s) {missing}")
        # drop fully empty rows (trailing blank lines in Excel)
        df = df.dropna(how="all")
        rows_in = len(df)
        cols = [c for c, _ in spec["columns"]]
        clean_rows: list[tuple] = []
        for rec in df.to_dict("records"):
            vals = []
            for c, typ in spec["columns"]:
                v = rec.get(c)
                try:
                    vals.append(_CONVERT[typ](v) if typ in _CONVERT else to_text(v, c))
                except ETLError as e:
                    raise ETLError(f"{spec['sheet']}.{c}: {e}") from e
            clean_rows.append(tuple(vals))

        notes: list[str] = []
        key = spec["key"]
        dropped = 0
        if key:
            ki = cols.index(key)
            seen: dict[Any, tuple] = {}
            kept: list[tuple] = []
            conflicts: list[str] = []
            no_key = 0
            for r in clean_rows:
                k = r[ki]
                if k is None:
                    no_key += 1
                    continue
                if k in seen:
                    dropped += 1
                    if seen[k] != r:
                        conflicts.append(str(k))
                    continue
                seen[k] = r
                kept.append(r)
            if no_key:
                notes.append(f"{no_key} row(s) without {key} skipped")
            if conflicts:
                notes.append(f"{len(conflicts)} repeated {key}(s) had different content; first row kept: "
                             + ", ".join(conflicts[:10]))
            if dropped:
                notes.append(f"{dropped - len(conflicts)} exact import copies of {key} dropped")
            clean_rows = kept
        elif table == "targets":
            uniq = list(dict.fromkeys(clean_rows))
            dropped = len(clean_rows) - len(uniq)
            if dropped:
                notes.append(f"{dropped} exact duplicate target rows dropped")
            clean_rows = uniq
        if table == "event" and len(clean_rows) != 1:
            if not clean_rows:
                raise ETLError("Event sheet has no rows")
            notes.append(f"{len(clean_rows)} event rows; first used")
            clean_rows = clean_rows[:1]
        if table == "checkins":
            ci = cols.index("campaign_id")
            blank = sum(1 for r in clean_rows if r[ci] is None)
            if blank:
                notes.append(f"{blank} check-in rows with blank campaign_id (unattributed walk-in/event access)")
        if table == "campaign_daily":
            si = cols.index("marketing_spend_inr")
            neg = [r for r in clean_rows if (r[si] or 0) < 0]
            if neg:
                notes.append(f"{len(neg)} rows with negative spend (vendor credits) totalling "
                             f"{sum(r[si] for r in neg)} INR")
            for c in ("impressions", "clicks", "reported_reach", "landing_page_sessions",
                      "registration_starts", "marketing_spend_inr"):
                i = cols.index(c)
                nulls = sum(1 for r in clean_rows if r[i] is None)
                if nulls:
                    notes.append(f"{nulls} blank {c} treated as 0")
                    clean_rows = [r[:i] + (0,) + r[i + 1:] if r[i] is None else r for r in clean_rows]
        if table == "people":
            fi = cols.index("first_campaign_id")
            ti = cols.index("person_type")
            blank = sum(1 for r in clean_rows if r[fi] is None and r[ti] == "external")
            if blank:
                notes.append(f"{blank} external people without first_campaign_id (walk-ins)")
        out[table] = {
            "columns": cols,
            "rows": clean_rows,
            "report": {"table_name": table, "rows_in": rows_in, "rows_out": len(clean_rows),
                       "duplicates_dropped": dropped, "notes": "; ".join(notes) or None},
        }
    return out


def load_into(conn: sqlite3.Connection, parsed: dict[str, dict[str, Any]], *,
              keep_app_data: bool = False, actor: str = "system", source_name: str = "") -> list[dict]:
    """Replace all source tables with `parsed` in one transaction.

    keep_app_data=False (reset): tasks are wiped and campaign app columns reset.
    keep_app_data=True  (upload): tasks are kept and campaign status/budget/notes are carried over
    for campaign_ids that still exist. audit_log is always kept (a 'reload' row is appended).
    """
    db.ensure_schema(conn)
    saved_campaign_app: dict[str, dict] = {}
    app_created: list[dict] = []
    if keep_app_data:
        try:
            for r in conn.execute("SELECT campaign_id, status, planned_budget_inr, notes, updated_at FROM campaigns"):
                saved_campaign_app[r["campaign_id"]] = dict(r)
            app_ids = {r[0] for r in conn.execute(
                "SELECT entity_id FROM audit_log WHERE entity='campaign' AND action='create'")}
            app_created = [dict(r) for r in conn.execute("SELECT * FROM campaigns") if r["campaign_id"] in app_ids]
        except sqlite3.DatabaseError:
            pass
    try:
        conn.execute("BEGIN")
        for table in db.SOURCE_TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
            conn.execute(db.source_table_ddl(table))
            cols = parsed[table]["columns"]
            conn.executemany(
                f"INSERT INTO {table}({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                parsed[table]["rows"],
            )
        conn.execute("UPDATE campaigns SET status='active' WHERE status IS NULL")
        new_ids = {r[0] for r in conn.execute("SELECT campaign_id FROM campaigns")}
        for camp in app_created:  # campaigns added in the app survive an upload
            if camp["campaign_id"] not in new_ids:
                cols = list(camp)
                conn.execute(f"INSERT INTO campaigns({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                             [camp[c] for c in cols])
        for cid, app in saved_campaign_app.items():
            conn.execute("UPDATE campaigns SET status=?, planned_budget_inr=?, notes=?, updated_at=? WHERE campaign_id=?",
                         (app["status"] or "active", app["planned_budget_inr"], app["notes"], app["updated_at"], cid))
        if not keep_app_data:
            conn.execute("DELETE FROM tasks")
        conn.execute("DELETE FROM etl_report")
        reports = [parsed[t]["report"] for t in db.SOURCE_TABLES]
        conn.executemany(
            "INSERT INTO etl_report(table_name, rows_in, rows_out, duplicates_dropped, notes) VALUES "
            "(:table_name,:rows_in,:rows_out,:duplicates_dropped,:notes)", reports)
        conn.execute("INSERT OR REPLACE INTO app_meta(key, value) VALUES ('source_file', ?)", (source_name,))
        conn.execute("INSERT OR REPLACE INTO app_meta(key, value) VALUES ('loaded_at', ?)", (db.now_iso(),))
        db.write_audit(conn, actor, "dataset", source_name or None, "upload" if keep_app_data else "reset",
                       {"tables": {r["table_name"]: r["rows_out"] for r in reports}})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    for ix in db.INDEXES:
        conn.execute(ix)
    conn.commit()
    db._notify()
    return reports


def run_etl(xlsx: str | Path | bytes | None = None, conn: sqlite3.Connection | None = None, *,
            db_path: str | Path | None = None, keep_app_data: bool = False, actor: str = "system",
            source_name: str | None = None) -> list[dict]:
    """Parse `xlsx` (path or bytes; default = data/raw/attendee_dataset.xlsx) and load it.
    Uses `conn` if given, else opens `db_path` (default DB_PATH). Returns the etl_report rows."""
    xlsx = xlsx if xlsx is not None else db.DEFAULT_XLSX
    parsed = parse_workbook(xlsx)  # raises before touching the DB
    own = conn is None
    conn = conn or db.get_conn(db_path)
    try:
        name = source_name or (Path(xlsx).name if not isinstance(xlsx, (bytes, bytearray)) else "upload.xlsx")
        return load_into(conn, parsed, keep_app_data=keep_app_data, actor=actor, source_name=name)
    finally:
        if own:
            conn.close()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Load the attendee xlsx into SQLite")
    ap.add_argument("--xlsx", default=str(db.DEFAULT_XLSX))
    ap.add_argument("--db", default=None, help="SQLite path (default: $DB_PATH or var/app.db)")
    ap.add_argument("--keep-app-data", action="store_true", help="keep tasks/campaign app fields")
    a = ap.parse_args(argv)
    reports = run_etl(a.xlsx, db_path=a.db, keep_app_data=a.keep_app_data)
    for r in reports:
        print(f"{r['table_name']:<22} in={r['rows_in']:<6} out={r['rows_out']:<6} "
              f"dupes={r['duplicates_dropped']:<3} {r['notes'] or ''}")


if __name__ == "__main__":
    main()
