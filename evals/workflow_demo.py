"""End-to-end workflow through the real HTTP API and the real LLM, on a fresh temp DB:
diagnosis -> recommendation -> proposed task -> POST /api/chat/confirm -> task visible in GET /api/tasks.

Writes evals/workflow_transcript.md.  Usage: python evals/workflow_demo.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evals.chat_eval import load_token  # noqa: E402

TURNS = [
    "Which campaign is the weakest on cost per verified visitor, and why?",
    "What should we do about it?",
    "OK, create a P1 task for its owner to act on that, due 2026-12-10.",
]


def main():
    load_token()
    with tempfile.TemporaryDirectory() as td:
        os.environ["DB_PATH"] = str(Path(td) / "demo.db")
        from fastapi.testclient import TestClient

        from app.main import app

        out = ["# Copilot workflow transcript (real LLM, real HTTP API, fresh DB)", ""]
        with TestClient(app) as c:
            msgs: list[dict] = []
            last = None
            for t in TURNS:
                msgs.append({"role": "user", "content": t})
                r = c.post("/api/chat", json={"messages": msgs, "as_of": None})
                r.raise_for_status()
                last = r.json()
                msgs.append({"role": "assistant", "content": last["reply"]})
                out += [f"## User: {t}", "", last["reply"], "",
                        "Tools: " + "; ".join(f"`{x['tool']}({json.dumps(x['args'], ensure_ascii=False)})` -> {x['summary']}" for x in last["tool_trace"]),
                        "", f"Grounding: `{json.dumps(last['grounding'], ensure_ascii=False)}`  Model: `{last['model']}`", ""]
            props = last["proposed_actions"]
            out += ["## Proposed actions (shown with a Confirm button)", "", "```json", json.dumps(props, indent=2, ensure_ascii=False), "```", ""]
            before = c.get("/api/tasks").json()
            out += [f"GET /api/tasks before confirm: {len(before)} tasks", ""]
            if not props:
                out.append("NO PROPOSAL - workflow failed")
            else:
                p = props[0]
                r = c.post("/api/chat/confirm", json={"action": {"type": p["type"], "payload": p["payload"]}})
                out += ["## POST /api/chat/confirm", "", f"HTTP {r.status_code}", "", "```json",
                        json.dumps(r.json(), indent=2, ensure_ascii=False)[:2000], "```", ""]
                tasks = c.get("/api/tasks").json()
                audit = c.get("/api/audit?limit=5").json()
                out += ["## GET /api/tasks after confirm", "", "```json", json.dumps(tasks, indent=2, ensure_ascii=False), "```", "",
                        "## GET /api/audit (latest)", "", "```json", json.dumps(audit[:2] if isinstance(audit, list) else audit, indent=2, ensure_ascii=False)[:1500], "```"]
                ok = any(t.get("source") == "copilot" for t in (tasks if isinstance(tasks, list) else tasks.get("tasks", [])))
                out += ["", f"**Result: {'PASS' if ok else 'FAIL'}** - task created only after confirm: {len(before) == 0 and ok}"]
        (ROOT / "evals" / "workflow_transcript.md").write_text("\n".join(out) + "\n", encoding="utf-8")
        print("\n".join(out[-3:]))


if __name__ == "__main__":
    main()
