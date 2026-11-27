"""Optional persistence of the SQLite DB to a private Hugging Face dataset repo (CONTRACT §6).

Active only when both env vars are set:
  HF_TOKEN        - token with write access
  DB_BACKUP_REPO  - e.g. "Rik0411/risa-growth-center-db" (created private if missing)

restore()          download the backup DB to DB_PATH at startup (only if the local DB is missing,
                   unless force=True).
schedule_upload()  debounced (~20 s) background upload after writes; many writes -> one upload.
Everything is a silent no-op without the env vars, and failures are logged, never raised.
"""
from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import tempfile
import threading
from pathlib import Path

log = logging.getLogger("storage_sync")

DEBOUNCE_SECONDS = float(os.environ.get("DB_BACKUP_DEBOUNCE", "20"))
REMOTE_NAME = "app.db"

_lock = threading.Lock()
_timer: threading.Timer | None = None
_repo_ready = False


def enabled() -> bool:
    return bool(os.environ.get("HF_TOKEN") and os.environ.get("DB_BACKUP_REPO"))


def _db_path() -> Path:
    from app import db
    return db.db_path()


def _api():
    from huggingface_hub import HfApi
    return HfApi(token=os.environ["HF_TOKEN"])


def _ensure_repo(api) -> None:
    global _repo_ready
    if not _repo_ready:
        api.create_repo(os.environ["DB_BACKUP_REPO"], repo_type="dataset", private=True, exist_ok=True)
        _repo_ready = True


def restore(force: bool = False) -> bool:
    """Download the backup DB if configured. Returns True when a file was restored."""
    if not enabled():
        return False
    target = _db_path()
    if target.exists() and not force:
        return False
    try:
        from huggingface_hub import hf_hub_download
        p = hf_hub_download(repo_id=os.environ["DB_BACKUP_REPO"], filename=REMOTE_NAME, repo_type="dataset",
                            token=os.environ["HF_TOKEN"], local_dir=tempfile.mkdtemp(prefix="dbrestore_"))
        target.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("-wal", "-shm"):
            Path(str(target) + suffix).unlink(missing_ok=True)
        shutil.copyfile(p, target)
        log.info("restored DB from HF backup")
        return True
    except Exception as e:  # noqa: BLE001 - missing file/repo on first run is normal
        log.info("no DB backup restored (%s)", type(e).__name__)
        return False


def upload_now() -> bool:
    """Snapshot the DB with the sqlite backup API (consistent under WAL) and upload it."""
    if not enabled():
        return False
    src = _db_path()
    if not src.exists():
        return False
    try:
        tmpdir = tempfile.mkdtemp(prefix="dbsnap_")
        snap = Path(tmpdir) / REMOTE_NAME
        s = sqlite3.connect(str(src))
        d = sqlite3.connect(str(snap))
        try:
            s.backup(d)
        finally:
            d.close()
            s.close()
        api = _api()
        _ensure_repo(api)
        api.upload_file(path_or_fileobj=str(snap), path_in_repo=REMOTE_NAME,
                        repo_id=os.environ["DB_BACKUP_REPO"], repo_type="dataset",
                        commit_message="app DB backup")
        shutil.rmtree(tmpdir, ignore_errors=True)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("DB backup upload failed: %s", type(e).__name__)
        return False


def _fire() -> None:
    global _timer
    with _lock:
        _timer = None
    upload_now()


def schedule_upload() -> None:
    """Debounce: (re)start a timer; the upload runs DEBOUNCE_SECONDS after the last write."""
    global _timer
    if not enabled():
        return
    with _lock:
        if _timer is not None:
            _timer.cancel()
        _timer = threading.Timer(DEBOUNCE_SECONDS, _fire)
        _timer.daemon = True
        _timer.start()


def flush() -> None:
    """Upload immediately if an upload is pending (call on shutdown)."""
    global _timer
    with _lock:
        pending = _timer is not None
        if _timer is not None:
            _timer.cancel()
            _timer = None
    if pending:
        upload_now()
