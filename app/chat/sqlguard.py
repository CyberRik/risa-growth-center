"""Read-only SQL execution for the copilot's `run_sql` tool.

Three independent layers, any one of which blocks writes:
1. a lexical validator (single statement, must start with SELECT/WITH, no write/DDL/PRAGMA keywords);
2. the connection is opened with the SQLite URI `mode=ro`;
3. an authorizer callback that only allows read/select/function actions.
Plus a wall-clock timeout (progress handler) and a row cap.
"""
from __future__ import annotations

import re
import sqlite3
import time

ROW_CAP = 200
TIMEOUT_S = 5.0

_FORBIDDEN = {
    "insert", "update", "delete", "drop", "alter", "create", "attach", "detach", "pragma",
    "vacuum", "reindex", "analyze", "truncate", "grant", "revoke", "begin", "commit", "rollback",
    "savepoint", "release", "load_extension", "upsert", "merge", "into",
}


class SQLGuardError(ValueError):
    pass


def _strip_strings_and_comments(sql: str) -> str:
    """Return the SQL with string literals and comments blanked (for keyword scanning)."""
    out = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c in ("'", '"', "`") or c == "[":
            close = "]" if c == "[" else c
            j = i + 1
            while j < n:
                if sql[j] == close:
                    if close != "]" and j + 1 < n and sql[j + 1] == close:  # escaped quote
                        j += 2
                        continue
                    break
                j += 1
            # identifiers in "double quotes"/[brackets]/`backticks` are kept as a neutral token
            out.append(" ''" if c == "'" else " ident ")
            i = j + 1
            continue
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j == -1 else j
            out.append(" ")
            continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j == -1 else j + 2
            out.append(" ")
            continue
        out.append(c)
        i += 1
    return "".join(out)


def validate_select(sql: str) -> str:
    """Validate that `sql` is a single read-only SELECT/WITH statement. Returns the cleaned SQL."""
    if not isinstance(sql, str) or not sql.strip():
        raise SQLGuardError("empty query")
    if len(sql) > 8000:
        raise SQLGuardError("query too long")
    cleaned = sql.strip()
    while cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    scan = _strip_strings_and_comments(cleaned)
    if ";" in scan:
        raise SQLGuardError("only a single statement is allowed")
    words = re.findall(r"[A-Za-z_]+", scan.lower())
    if not words or words[0] not in ("select", "with"):
        raise SQLGuardError("only SELECT (or WITH ... SELECT) queries are allowed")
    for m in re.finditer(r"[A-Za-z_]+", scan):
        w = m.group(0).lower()
        if w in _FORBIDDEN:
            raise SQLGuardError(f"forbidden keyword: {w.upper()}")
        if w == "replace" and not re.match(r"\s*\(", scan[m.end():]):
            raise SQLGuardError("forbidden keyword: REPLACE")
    return cleaned


_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_FUNCTION,
    getattr(sqlite3, "SQLITE_RECURSIVE", 33),
}


def _authorizer(action, arg1, arg2, dbname, source):
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in ("load_extension", "readfile", "writefile"):
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


# Helper views (TEMP, so they live only on this read-only connection; nothing is written to the app DB).
HELPER_VIEWS = {
    "v_verified_visits": (
        "SELECT c.event_id, c.person_id, c.registration_id, c.campaign_id, c.source, c.occurred_at, "
        "substr(c.occurred_at,1,10) AS ist_date, CAST(substr(c.occurred_at,12,2) AS INTEGER) AS ist_hour "
        "FROM checkins c JOIN people p ON p.person_id = c.person_id "
        "WHERE p.person_type = 'external' AND c.result = 'admitted' AND c.verification = 'verified'"
    ),
    "v_external_people": "SELECT * FROM people WHERE person_type = 'external'",
}
HELPER_VIEWS_DOC = (
    "v_verified_visits(event_id, person_id, registration_id, campaign_id, source, occurred_at, ist_date, ist_hour) = "
    "admitted+verified check-ins of EXTERNAL people (count DISTINCT person_id for visitors; filter occurred_at <= as_of); "
    "v_external_people = people with person_type='external'."
)


def open_readonly(db_path: str) -> sqlite3.Connection:
    p = str(db_path).replace("\\", "/")
    conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=TIMEOUT_S, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    for name, body in HELPER_VIEWS.items():
        try:
            conn.execute(f"CREATE TEMP VIEW IF NOT EXISTS {name} AS {body}")
        except sqlite3.DatabaseError:
            pass  # source tables missing (e.g. tiny test DB)
    return conn


def run_readonly(db_path: str, sql: str, row_cap: int = ROW_CAP, timeout_s: float = TIMEOUT_S) -> dict:
    """Execute a validated SELECT on a read-only connection. Returns {columns, rows, row_count, truncated}."""
    cleaned = validate_select(sql)
    conn = open_readonly(db_path)
    deadline = time.monotonic() + timeout_s

    def _progress():
        return 1 if time.monotonic() > deadline else 0

    try:
        conn.set_progress_handler(_progress, 10_000)
        conn.set_authorizer(_authorizer)
        try:
            cur = conn.execute(cleaned)
            rows = cur.fetchmany(row_cap + 1)
        except sqlite3.OperationalError as e:
            if "interrupted" in str(e).lower():
                raise SQLGuardError(f"query exceeded {timeout_s:.0f}s timeout") from None
            raise SQLGuardError(f"sqlite error: {e}") from None
        except sqlite3.DatabaseError as e:
            raise SQLGuardError(f"sqlite error: {e}") from None
        cols = [d[0] for d in (cur.description or [])]
        truncated = len(rows) > row_cap
        rows = rows[:row_cap]
        return {
            "columns": cols,
            "rows": [list(r) for r in rows],
            "row_count": len(rows),
            "truncated": truncated,
        }
    finally:
        conn.close()
