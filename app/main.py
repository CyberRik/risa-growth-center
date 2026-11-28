"""FastAPI app: API routes, optional copilot router, static frontend with index.html fallback.

Startup: storage_sync.restore() (HF backup, no-op without env) -> ensure schema -> run the ETL from
data/raw/attendee_dataset.xlsx if the DB has no data yet.
Run: uvicorn app.main:app --port 7860
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import db, etl, storage_sync
from app.api import router as api_router

log = logging.getLogger("app")
STATIC_DIR = Path(__file__).resolve().parent / "static"


def init_db() -> None:
    storage_sync.restore()
    conn = db.get_conn()
    try:
        db.ensure_schema(conn)
        if not db.is_loaded(conn):
            log.info("no data in DB: running ETL from %s", db.DEFAULT_XLSX)
            etl.run_etl(db.DEFAULT_XLSX, conn, actor="system")
    finally:
        conn.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield
    storage_sync.flush()


app = FastAPI(title="RISA Growth Center", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(api_router)
app.include_router(__import__("app.plan_api", fromlist=["router"]).router)  # Plan 2027 (live strategy model)

try:  # copilot (owned by the copilot agent)
    from app.chat.router import router as chat_router
    app.include_router(chat_router)
except Exception as e:  # noqa: BLE001 - never let a broken copilot module take the dashboard down
    log.warning("copilot router not loaded: %s", e)


@app.exception_handler(StarletteHTTPException)
async def spa_fallback(request: Request, exc: StarletteHTTPException):
    """Unknown non-API GET paths serve index.html (client-side routing); API errors stay JSON."""
    path = request.url.path
    if (exc.status_code == 404 and request.method == "GET" and not path.startswith("/api")
            and (STATIC_DIR / "index.html").exists()):
        return FileResponse(STATIC_DIR / "index.html")
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True, check_dir=False), name="static")
