"""Unit tests for the copilot's deterministic layers (no network, no LLM)."""
import sqlite3

import pytest

from app.chat.calc import CalcError, calculate
from app.chat.grounding import NumberPool, check_grounding, extract_mentions
from app.chat.sqlguard import SQLGuardError, run_readonly, validate_select


# ---------------------------------------------------------------- calculator
@pytest.mark.parametrize(
    "expr,expected",
    [
        ("1+2*3", 7),
        ("(52000 + 18000) / (130 + 45)", 400.0),
        ("round(123.456, 1)", 123.5),
        ("100 * (1 - 180000/300000)", 40.0),
        ("12.5% * 2000", 250.0),
        ("₹1200 / 4", 300.0),
        ("max(3, 9, 4) - min(3, 9, 4)", 6),
        ("avg([10, 20, 30])", 20.0),
        ("sum([1, 2, 3])", 6),
        ("-5 + 2", -3),
        ("10 % 3", 1),
        ("2 ** 10", 1024),
        ("sqrt(16)", 4.0),
    ],
)
def test_calculate_ok(expr, expected):
    assert calculate(expr) == pytest.approx(expected)


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os').system('echo hi')",
        "open('x')",
        "(1).__class__",
        "a + 1",
        "1/0",
        "2 ** 1000",
        "'abc' * 3",
        "[x for x in range(3)]",
        "lambda: 1",
        "",
        "1 if True else 2",
        "round(1.5, nd=1)",
    ],
)
def test_calculate_rejects(expr):
    with pytest.raises(CalcError):
        calculate(expr)


# ---------------------------------------------------------------- SQL guard
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "select campaign_id, sum(marketing_spend_inr) from campaign_daily group by 1;",
        "WITH x AS (SELECT 1 AS a) SELECT a FROM x",
        "SELECT replace(campaign_name, 'a', 'b') FROM campaigns",
        "SELECT 'drop table x; delete' AS s",  # keywords inside a string are fine
        "SELECT updated_at, created_at FROM tasks -- delete everything",
    ],
)
def test_validate_select_ok(sql):
    assert validate_select(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM tasks",
        "UPDATE campaigns SET status='stopped'",
        "SELECT 1; DROP TABLE tasks",
        "INSERT INTO tasks(title) VALUES ('x')",
        "PRAGMA table_info(tasks)",
        "ATTACH DATABASE 'x.db' AS y",
        "WITH x AS (SELECT 1) DELETE FROM tasks",
        "REPLACE INTO tasks(id) VALUES (1)",
        "SELECT * INTO backup FROM tasks",
        "SELECT load_extension('evil')",
        "",
        "   ",
        "/* hi */ VACUUM",
    ],
)
def test_validate_select_rejects(sql):
    with pytest.raises(SQLGuardError):
        validate_select(sql)


@pytest.fixture
def tiny_db(tmp_path):
    p = tmp_path / "t.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE t(a INTEGER, b TEXT)")
    c.executemany("INSERT INTO t VALUES (?, ?)", [(i, f"r{i}") for i in range(500)])
    c.commit()
    c.close()
    return str(p)


def test_run_readonly_row_cap(tiny_db):
    r = run_readonly(tiny_db, "SELECT a, b FROM t ORDER BY a", row_cap=50)
    assert r["columns"] == ["a", "b"]
    assert r["row_count"] == 50 and r["truncated"] is True
    r2 = run_readonly(tiny_db, "SELECT count(*) AS n FROM t")
    assert r2["rows"] == [[500]] and r2["truncated"] is False


def test_run_readonly_cannot_write_even_if_validator_bypassed(tiny_db):
    from app.chat import sqlguard

    conn = sqlguard.open_readonly(tiny_db)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM t")
    conn.close()
    assert run_readonly(tiny_db, "SELECT count(*) FROM t")["rows"] == [[500]]


def test_run_readonly_timeout(tiny_db):
    slow = (
        "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x < 100000000) "
        "SELECT count(*) FROM c"
    )
    with pytest.raises(SQLGuardError, match="timeout"):
        run_readonly(tiny_db, slow, timeout_s=0.3)


def test_run_readonly_sql_error_is_guard_error(tiny_db):
    with pytest.raises(SQLGuardError):
        run_readonly(tiny_db, "SELECT nope FROM t")


# ---------------------------------------------------------------- grounding checker
def _pool(*objs, text=""):
    p = NumberPool()
    for o in objs:
        p.add_obj(o)
    if text:
        p.add_text(text)
    return p


def test_grounding_accepts_rounded_and_formatted_numbers():
    pool = _pool({"spend_inr": 123456, "cpr_inr": 412.3456, "ctr": 0.034567, "registered": 2512})
    ans = "Spend is ₹1,23,456 (₹1.23 lakh), CPR ₹412.35 (~₹412), CTR 3.46%, registrations 2,512."
    g = check_grounding(ans, pool)
    assert g["unverified"] == [], g
    assert g["checked"] >= 5


def test_grounding_flags_invented_numbers():
    pool = _pool({"spend_inr": 123456, "registered": 2512})
    g = check_grounding("Spend is ₹1,23,456 and you will get 3,900 visitors at ₹77.5 each.", pool)
    assert "3,900" in g["unverified"]
    assert any("77.5" in u for u in g["unverified"])


def test_grounding_ignores_dates_ids_and_small_counts():
    pool = _pool({"x": 1})
    ans = (
        "As of 2025-03-15 (end of day IST), C01 and C02 lead. Event on 12-13 April 2025, doors 10:00.\n"
        "1. Top 3 campaigns over the trailing 14 days; 7-day trend; task P1; R0001."
    )
    g = check_grounding(ans, pool)
    assert g["unverified"] == [], g


def test_grounding_percent_vs_ratio_and_pct_field():
    pool = _pool({"show_up_rate": 0.6789, "budget_used_pct": 61.25})
    g = check_grounding("Show-up is 67.9% and 61.3% of budget is used (61%).", pool)
    assert g["unverified"] == [], g


def test_grounding_user_numbers_are_allowed():
    pool = _pool({"cpr_inr": 400.0}, text="what if the budget were 50000?")
    g = check_grounding("With a budget of ₹50,000 at a CPR of ₹400 ...", pool)
    assert g["unverified"] == []


def test_grounding_numbers_inside_tool_strings():
    pool = _pool({"evidence": "CPR ₹1,250 vs median ₹480"})
    assert check_grounding("CPR is ₹1,250 against a median of ₹480.", pool)["unverified"] == []


def test_extract_mentions_units():
    ms = {m.raw: m.value for m in extract_mentions("₹2.4 lakh, 3.2k sessions, 1.5 Cr, 45%")}
    assert ms["₹2.4 lakh"] == pytest.approx(240000)
    assert ms["3.2k"] == pytest.approx(3200)
    assert ms["1.5 Cr"] == pytest.approx(15000000)
    assert ms["45%"] == pytest.approx(45)


def test_grounding_unhedged_round_number_is_not_a_match():
    # a made-up "2,000" must not pass as 2,050; a hedged "about 2,000" may
    pool = _pool({"visitors": 2050})
    assert check_grounding("We had 2,000 visitors.", pool)["unverified"] == ["2,000"]
    assert check_grounding("We had about 2,000 visitors.", pool)["unverified"] == []


# ---------------------------------------------------------------- tools layer (no LLM)
@pytest.fixture
def app_db(tmp_path):
    from app import etl

    p = tmp_path / "app.db"
    etl.run_etl(db_path=str(p))
    return str(p)


def _ctx(app_db, as_of="2025-04-20"):
    from app import db
    from app.chat.tools import ToolContext

    return ToolContext(conn=db.get_conn(app_db), db_path=app_db, as_of=as_of)


def test_calculate_flags_inputs_not_in_tool_outputs(app_db):
    import json

    from app.chat.tools import run_tool

    ctx = _ctx(app_db)
    run_tool(ctx, "get_targets", {"as_of": "2025-03-15"})  # registration_goal 3200
    out = json.loads(run_tool(ctx, "calculate", {"expressions": {"ok": "1562 / 3200 * 100", "bad": "1562 / 2000 * 100"}}))
    assert "ungrounded_inputs" in out["bad"] and "2000" in out["bad"]["ungrounded_inputs"]
    assert "1562" in out["ok"].get("ungrounded_inputs", ["1562"])  # 1562 was not fetched in this ctx either
    run_tool(ctx, "get_overview", {"as_of": "2025-03-15"})  # registered_external 1562
    out = json.loads(run_tool(ctx, "calculate", {"expressions": {"ok": "1562 / 3200 * 100"}}))
    assert "ungrounded_inputs" not in out["ok"]
    assert ctx.pool.matches(__import__("app.chat.grounding", fromlist=["Mention"]).Mention("48.8%", 48.8, 0.05, percent=True))


def test_propose_action_never_writes(app_db):
    import json

    from app.chat.tools import run_tool

    ctx = _ctx(app_db)
    out = json.loads(run_tool(ctx, "propose_action", {
        "type": "create_task", "payload": {"title": "Fix landing page", "campaign_id": "Paid Social", "due_date": "2026-12-05"},
        "rationale": "CTR 0.76x portfolio"}))
    assert "NOT EXECUTED" in out["status"]
    assert ctx.proposals[0]["payload"]["campaign_id"] == "C02"
    assert ctx.proposals[0]["payload"]["owner_name"] == "Arjun Verma"  # defaults to campaign owner
    assert ctx.conn.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0
    bad = json.loads(run_tool(ctx, "propose_action", {"type": "update_campaign", "payload": {"campaign_id": "C02", "status": "deleted"}}))
    assert "error" in bad


def test_confirm_executes_with_copilot_audit(app_db):
    from app import db
    from app.chat.router import execute_action

    conn = db.get_conn(app_db)
    r = execute_action(conn, "create_task", {"title": "Reminder push", "campaign_id": "C02", "priority": "P0"})
    assert r["ok"] and r["result"]["source"] == "copilot"
    execute_action(conn, "update_campaign", {"campaign_id": "C07", "status": "paused"})
    execute_action(conn, "add_note", {"campaign_id": "C06", "note": "refresh SEO pages"})
    assert conn.execute("SELECT status FROM campaigns WHERE campaign_id='C07'").fetchone()[0] == "paused"
    assert "refresh SEO pages" in conn.execute("SELECT notes FROM campaigns WHERE campaign_id='C06'").fetchone()[0]
    assert conn.execute("SELECT count(*) FROM audit_log WHERE actor='copilot'").fetchone()[0] == 3
    conn.close()


def test_run_sql_tool_is_read_only_and_has_views(app_db):
    import json

    from app.chat.tools import run_tool

    ctx = _ctx(app_db)
    assert "error" in json.loads(run_tool(ctx, "run_sql", {"query": "DELETE FROM tasks"}))
    r = json.loads(run_tool(ctx, "run_sql", {"query": "SELECT count(DISTINCT person_id) FROM v_verified_visits"}))
    assert r["rows"][0][0] > 0


def test_citation_check():
    from app.chat.grounding import cited_tools, uncalled_citations

    ans = "Spend ₹93,000 [campaign_table C02.spend_inr]; goal 3,200 [targets.registration_goal]; 0 rows [run_sql]."
    assert cited_tools(ans) == {"get_campaign_table", "get_targets", "run_sql"}
    assert uncalled_citations(ans, {"get_campaign_table", "get_overview"}) == ["run_sql"]
    assert uncalled_citations("no citations here", set()) == []


def test_unrequested_campaign_change_is_refused():
    """'Who owns it and what is its verdict?' used to come back with a proposal to pause the campaign."""
    import sqlite3

    from app.chat.tools import ToolContext, run_tool

    ctx = ToolContext(conn=sqlite3.connect(":memory:"), db_path=":memory:", as_of="2025-03-15",
                      last_user="Who owns it and what is its verdict?")
    out = run_tool(ctx, "propose_action", {"type": "update_campaign", "payload": {"campaign_id": "C03", "status": "paused"}})
    assert "did not ask to change a campaign" in out and not ctx.proposals
