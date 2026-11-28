"""Plan 2027 API: the live Bengaluru plan (app/plan_model.py) over HTTP.

GET  /api/plan/defaults -> {"spec": parameter defaults/bounds/groups, "plan": run_plan() with slide numbers}
POST /api/plan/run      -> run_plan(body.params); 400 with {"detail"} on bad parameters
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import plan_model

router = APIRouter(prefix="/api/plan", tags=["plan"])


class PlanRunBody(BaseModel):
    params: dict[str, Any] | None = None


@router.get("/defaults")
def plan_defaults():
    return {"spec": plan_model.param_spec(), "plan": plan_model.default_plan()}


@router.post("/run")
def plan_run(body: PlanRunBody | None = None):
    try:
        return plan_model.run_plan((body.params if body else None) or {})
    except plan_model.PlanParamError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
