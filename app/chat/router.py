"""HTTP endpoints for the copilot: POST /api/chat and POST /api/chat/confirm."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from app.chat import agent
from app.chat.tools import ToolError, describe_action, validate_action

log = logging.getLogger("app.chat")
router = APIRouter()


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="allow")
    role: str
    content: str = ""
    tool_trace: list[dict] | None = None


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(default_factory=list)
    as_of: str | None = None


class ActionIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    id: str | None = None


class ConfirmRequest(BaseModel):
    action: ActionIn


@router.post("/api/chat")
async def chat_endpoint(req: ChatRequest):
    if not req.messages:
        raise HTTPException(400, detail="messages must not be empty")
    msgs = [m.model_dump() for m in req.messages]
    as_of = req.as_of or None
    if as_of and (len(as_of) != 10 or as_of[4] != "-" or as_of[7] != "-"):
        raise HTTPException(400, detail="as_of must be YYYY-MM-DD")
    try:
        return await run_in_threadpool(agent.chat, msgs, as_of)
    except Exception as e:  # pragma: no cover - last resort, keep the UI alive
        log.exception("chat failed")
        raise HTTPException(500, detail=f"copilot error: {type(e).__name__}") from e


def execute_action(conn, atype: str, payload: dict) -> dict:
    """Run a confirmed action through the backend's write helpers (audit_log actor='copilot')."""
    from app import db

    clean = validate_action(conn, atype, payload)
    if atype == "create_task":
        data = {k: v for k, v in clean.items() if v is not None}
        data["source"] = "copilot"
        result = db.create_task(conn, data, actor="copilot")
        entity = "task"
    elif atype == "update_campaign":
        changes = {k: v for k, v in clean.items() if k != "campaign_id"}
        result = db.update_campaign(conn, clean["campaign_id"], changes, actor="copilot")
        entity = "campaign"
    else:
        result = db.add_campaign_note(conn, clean["campaign_id"], clean["note"], actor="copilot")
        entity = "campaign"
    return {"ok": True, "type": atype, "entity": entity, "summary": describe_action(conn, atype, clean), "result": result}


@router.post("/api/chat/confirm")
def confirm_endpoint(req: ConfirmRequest):
    from app import db

    conn = db.get_conn()
    try:
        return execute_action(conn, req.action.type, req.action.payload)
    except ToolError as e:
        raise HTTPException(400, detail=str(e)) from e
    except getattr(db, "NotFound", LookupError) as e:
        raise HTTPException(404, detail=str(e)) from e
    except ValueError as e:  # db.ValidationError subclasses ValueError
        raise HTTPException(400, detail=str(e)) from e
    finally:
        conn.close()
