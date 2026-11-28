"""Independent ground truth for the copilot evals.

Re-implements the contract metric definitions in plain SQL straight from the source tables, so the
eval does not just trust `app.metrics` (and doubles as a cross-check of it).
"""
from __future__ import annotations

import sqlite3


def _end(as_of: str) -> str:
    return f"{as_of}T23:59:59+05:30"


def q1(conn, sql, params=()):
    r = conn.execute(sql, params).fetchone()
    return r[0] if r else None


def ratio(a, b):
    return None if not b else a / b


def history_end(conn) -> str:
    return q1(conn, "SELECT history_end FROM event")


def identified(conn, as_of, campaign_id=None):
    sql = "SELECT count(DISTINCT person_id) FROM people WHERE person_type='external' AND first_seen_at <= ?"
    p = [_end(as_of)]
    if campaign_id:
        sql += " AND first_campaign_id = ?"
        p.append(campaign_id)
    return q1(conn, sql, p)


def registered(conn, as_of, campaign_id=None):
    sql = ("SELECT count(DISTINCT r.person_id) FROM registrations r JOIN people p ON p.person_id=r.person_id "
           "WHERE p.person_type='external' AND r.registered_at <= ?")
    p = [_end(as_of)]
    if campaign_id:
        sql += " AND r.campaign_id = ?"
        p.append(campaign_id)
    return q1(conn, sql, p)


def status_counts(conn, as_of, external_only=True):
    sql = f"""
    WITH latest AS (
      SELECT h.registration_id, h.status, h.person_id,
             ROW_NUMBER() OVER (PARTITION BY h.registration_id ORDER BY h.effective_at DESC, h.history_id DESC) rn
      FROM registration_history h WHERE h.effective_at <= ?)
    SELECT l.status, count(*) FROM latest l JOIN people p ON p.person_id=l.person_id
    WHERE rn=1 {"AND p.person_type='external'" if external_only else ""} GROUP BY l.status"""
    d = {k: 0 for k in ("interested", "confirmed", "cancelled", "waitlisted")}
    for s, n in conn.execute(sql, [_end(as_of)]):
        d[s] = n
    d["active"] = d["interested"] + d["confirmed"] + d["waitlisted"]
    return d


def visitors(conn, as_of, campaign_id=None, by="registration"):
    base = ("SELECT count(DISTINCT c.person_id) FROM checkins c JOIN people p ON p.person_id=c.person_id "
            "WHERE p.person_type='external' AND c.result='admitted' AND c.verification='verified' AND c.occurred_at <= ?")
    p = [_end(as_of)]
    if campaign_id:
        if by == "registration":
            base += " AND c.registration_id IN (SELECT registration_id FROM registrations WHERE campaign_id=?)"
        else:
            base += " AND p.first_campaign_id = ?"
        p.append(campaign_id)
    return q1(conn, base, p)


def registered_who_attended(conn, as_of):
    return q1(conn, """
      SELECT count(DISTINCT r.person_id) FROM registrations r JOIN people p ON p.person_id=r.person_id
      WHERE p.person_type='external' AND r.registered_at <= ? AND r.person_id IN (
        SELECT person_id FROM checkins WHERE result='admitted' AND verification='verified' AND occurred_at <= ?)""",
              [_end(as_of), _end(as_of)])


def spend(conn, as_of, campaign_id=None, start=None):
    sql = "SELECT COALESCE(sum(marketing_spend_inr),0) FROM campaign_daily WHERE activity_date <= ?"
    p = [as_of]
    if campaign_id:
        sql += " AND campaign_id = ?"
        p.append(campaign_id)
    if start:
        sql += " AND activity_date >= ?"
        p.append(start)
    return q1(conn, sql, p)


def daily_sum(conn, col, as_of, campaign_id=None):
    sql = f"SELECT COALESCE(sum({col}),0) FROM campaign_daily WHERE activity_date <= ?"
    p = [as_of]
    if campaign_id:
        sql += " AND campaign_id = ?"
        p.append(campaign_id)
    return q1(conn, sql, p)


def targets(conn, as_of):
    r = conn.execute(
        "SELECT * FROM targets WHERE effective_at <= ? ORDER BY effective_at DESC LIMIT 1", [_end(as_of)]
    ).fetchone()
    if not r:
        return None
    cols = [d[0] for d in conn.execute("SELECT * FROM targets LIMIT 0").description]
    return dict(zip(cols, r))


def cpr(conn, as_of, cid):
    return ratio(spend(conn, as_of, cid), registered(conn, as_of, cid))


def cpv(conn, as_of, cid):
    return ratio(spend(conn, as_of, cid), visitors(conn, as_of, cid))


def ctr(conn, as_of, cid=None):
    return ratio(daily_sum(conn, "clicks", as_of, cid), daily_sum(conn, "impressions", as_of, cid))


def campaign_ids(conn):
    return [r[0] for r in conn.execute("SELECT campaign_id FROM campaigns ORDER BY campaign_id")]


def peak_checkin_hour(conn, day="2025-04-12"):
    rows = conn.execute("""
      SELECT substr(c.occurred_at, 12, 2) AS hh, count(DISTINCT c.person_id) n
      FROM checkins c JOIN people p ON p.person_id=c.person_id
      WHERE p.person_type='external' AND c.result='admitted' AND c.verification='verified'
        AND substr(c.occurred_at,1,10)=? GROUP BY hh ORDER BY n DESC, hh LIMIT 2""", [day]).fetchall()
    return rows


def conn_for(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def plan(params=None):
    """Plan 2027 what-if ground truth: the strategy model itself (app/plan_model.run_plan), not the DB."""
    from app.plan_model import run_plan

    return run_plan(params)
