"""Agent loop + HTTP endpoints with a scripted fake LLM (no network)."""
import json
from types import SimpleNamespace as NS

import pytest


def _msg(content="", calls=None):
    tcs = None
    if calls:
        tcs = [NS(id=f"c{i}", function=NS(name=n, arguments=json.dumps(a))) for i, (n, a) in enumerate(calls)]
    return NS(content=content, tool_calls=tcs)


class FakeClient:
    """Returns scripted messages in order; an Exception item is raised instead (to test fallbacks)."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def chat_completion(self, **kw):
        self.calls.append(kw)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return NS(choices=[NS(message=item)])


@pytest.fixture(scope="module")
def base_db(tmp_path_factory):
    from app import etl

    p = tmp_path_factory.mktemp("db") / "app.db"
    etl.run_etl(db_path=str(p))
    return p


@pytest.fixture
def db_path(base_db, tmp_path, monkeypatch):
    import shutil

    p = tmp_path / "app.db"
    shutil.copy(base_db, p)
    monkeypatch.setenv("DB_PATH", str(p))
    return str(p)


def _chat(db_path, script, text="What is total spend?", as_of=None):
    from app.chat import agent

    fc = FakeClient(script)
    out = agent.chat([{"role": "user", "content": text}], as_of, db_path=db_path, client=fc)
    return out, fc


def test_grounded_answer_passes(db_path):
    out, fc = _chat(db_path, [
        _msg(calls=[("get_overview", {})]),
        _msg("**Answer** - Spend is ₹2,74,000 as of 2025-04-20 [overview.kpis.spend_inr]."),
    ])
    assert out["grounding"]["unverified"] == [] and out["grounding"]["retried"] is False
    assert [t["tool"] for t in out["tool_trace"]] == ["get_overview"]
    assert out["as_of"] == "2025-04-20"
    assert "tools" in fc.calls[0] and "2025-04-20" in fc.calls[0]["messages"][0]["content"]


def test_invented_number_triggers_retry_then_clean(db_path):
    out, fc = _chat(db_path, [
        _msg(calls=[("get_overview", {})]),
        _msg("Spend is ₹3,10,000 [overview.kpis.spend_inr]."),
        _msg("Spend is ₹2,74,000 [overview.kpis.spend_inr]."),
    ])
    assert out["grounding"]["retried"] is True
    assert out["grounding"]["first_pass"]["unverified"] == ["₹3,10,000"]
    assert out["grounding"]["unverified"] == []
    assert "Grounding check" not in out["reply"]
    assert "do not appear in any tool result" in fc.calls[2]["messages"][-1]["content"]


def test_persistent_invented_number_is_flagged(db_path):
    out, _ = _chat(db_path, [
        _msg(calls=[("get_overview", {})]),
        _msg("We will reach 4,321 visitors."),
        _msg("We will reach 4,321 visitors."),
    ])
    assert out["grounding"]["unverified"] == ["4,321"]
    assert "Grounding check" in out["reply"]


def test_citing_a_tool_that_was_not_called_is_caught(db_path):
    out, fc = _chat(db_path, [
        _msg("The query returned 0 rows [run_sql]."),
        _msg(calls=[("run_sql", {"query": "SELECT count(DISTINCT person_id) AS n FROM lead_interactions WHERE event_type='opted_out'"})]),
        _msg("229 people opted out [run_sql]."),
    ], text="How many people opted out?")
    assert out["grounding"]["first_pass"]["uncalled_citations"] == ["run_sql"]
    assert out["grounding"]["uncalled_citations"] == [] and "229" in out["reply"]


def test_model_fallback_on_error(db_path, monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "first/model")
    out, fc = _chat(db_path, [RuntimeError("400 bad request"), _msg("Hello.")])
    assert out["model"] == "openai/gpt-oss-120b"
    assert [c["model"] for c in fc.calls] == ["first/model", "openai/gpt-oss-120b"]


def test_all_models_down_returns_honest_message(db_path):
    out, _ = _chat(db_path, [RuntimeError("400")] * 3)
    assert "unavailable" in out["reply"].lower()


def test_follow_up_gets_previous_tool_context(db_path):
    from app.chat import agent

    first, _ = _chat(db_path, [
        _msg(calls=[("get_campaign_table", {"campaign_id": "C01", "fields": ["cpr_inr"]})]),
        _msg("Campus Ambassadors CPR is ₹80.77 [campaign_table C01.cpr_inr]."),
    ], text="CPR of Campus Ambassadors?")
    fc = FakeClient([_msg("ok")])
    agent.chat([
        {"role": "user", "content": "CPR of Campus Ambassadors?"},
        {"role": "assistant", "content": first["reply"]},
        {"role": "user", "content": "and for paid social?"},
    ], None, db_path=db_path, client=fc)
    sent = fc.calls[0]["messages"]
    assert "tools used in this turn: get_campaign_table" in sent[2]["content"]


def test_http_chat_and_confirm_workflow(db_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.chat import agent
    from app.main import app

    script = [
        _msg(calls=[("get_campaign_table", {"campaign_id": "C03"})]),
        _msg(calls=[("propose_action", {"type": "create_task", "payload": {
            "title": "Cut Creator Partners spend", "campaign_id": "C03", "due_date": "2026-12-10", "priority": "P0"},
            "rationale": "CPV ₹337.14 vs portfolio"})]),
        _msg("Proposed a P0 task for Nisha Rao. Click **Confirm** to create it."),
    ]
    monkeypatch.setattr(agent, "_client", lambda: FakeClient(script))
    with TestClient(app) as c:
        r = c.post("/api/chat", json={"messages": [{"role": "user", "content": "create a task to fix creators"}]})
        assert r.status_code == 200, r.text
        body = r.json()
        assert set(body) >= {"reply", "tool_trace", "proposed_actions", "model", "grounding"}
        (prop,) = body["proposed_actions"]
        assert prop["payload"]["owner_name"] == "Nisha Rao"
        import sqlite3

        ro = sqlite3.connect(db_path)
        assert ro.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0  # nothing written before Confirm
        ro.close()
        r = c.post("/api/chat/confirm", json={"action": {"type": prop["type"], "payload": prop["payload"]}})
        assert r.status_code == 200, r.text
        tid = r.json()["result"]["id"]
        from app import db

        conn = db.get_conn(db_path)
        t = conn.execute("SELECT title, source, owner_name FROM tasks WHERE id=?", (tid,)).fetchone()
        a = conn.execute("SELECT actor, entity, action FROM audit_log WHERE entity='task' AND entity_id=?", (str(tid),)).fetchone()
        conn.close()
        assert tuple(t) == ("Cut Creator Partners spend", "copilot", "Nisha Rao")
        assert tuple(a) == ("copilot", "task", "create")
        bad = c.post("/api/chat/confirm", json={"action": {"type": "update_campaign", "payload": {"campaign_id": "C99", "status": "paused"}}})
        assert bad.status_code == 400


def test_refusal_without_tools_is_verified(db_path):
    out, fc = _chat(db_path, [
        _msg("The data cannot answer this."),
        _msg(calls=[("get_schema", {})]),
        _msg("The data cannot answer this: there is no ticketing table."),
    ], text="What was ticket revenue?")
    assert out["grounding"]["retried"] is True
    assert [t["tool"] for t in out["tool_trace"]] == ["get_schema"]
    assert any("Automatic check: you said the data cannot answer" in m["content"] for m in fc.calls[1]["messages"])


def test_claimed_action_without_tool_call_is_forced_through_propose_action(db_path):
    out, fc = _chat(db_path, [
        _msg("The note has been added to Organic Search."),
        _msg(calls=[("propose_action", {"type": "add_note", "payload": {"campaign_id": "C06", "note": "refresh SEO"},
                                        "rationale": "user asked"})]),
        _msg("I proposed a note on Organic Search (C06). Click **Confirm** to save it."),
    ], text="Add a note on Organic Search: refresh SEO")
    assert out["proposed_actions"] and out["proposed_actions"][0]["type"] == "add_note"
    assert "Confirm" in out["reply"]
    import sqlite3

    c = sqlite3.connect(db_path)
    assert c.execute("SELECT notes FROM campaigns WHERE campaign_id='C06'").fetchone()[0] is None
    c.close()


def test_asking_permission_in_text_is_turned_into_a_proposal(db_path):
    out, fc = _chat(db_path, [
        _msg(calls=[("get_campaign_table", {"campaign_id": "C03"})]),
        _msg("Creator Partners has the worst CPV. Shall I proceed with creating a task?"),
        _msg(calls=[("propose_action", {"type": "create_task", "payload": {"title": "Cut creator spend", "campaign_id": "C03"},
                                        "rationale": "worst CPV"})]),
        _msg("Proposed a task for Nisha Rao (C03). Click **Confirm** to create it."),
    ], text="Which campaign has the worst cost per verified visitor, and what should we do about it? Propose a task.")
    assert out["grounding"]["retried"] is True
    assert out["proposed_actions"][0]["payload"]["campaign_id"] == "C03"
    assert "Shall I" not in out["reply"]
