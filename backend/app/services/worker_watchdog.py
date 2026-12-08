"""
ZeroGPU Pure-CPU 7-Day Retention & Orphan Watchdog Service
(/backend/app/services/worker_watchdog.py)
- Deletes .gguf artifacts older than MODEL_RETENTION_DAYS (default 7 days) and marks DB rows EXPIRED.
- Cleans up stale temporary quantization folders in /data/models/.tmp (> 1 hour old).
- Recovers interrupted COMPRESSING/QUEUED jobs on container restart.
"""

from __future__ import annotations

import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..config import settings
from ..database import SessionLocal
from ..models import CompressedModel, RevokedToken
from .inference_engine import model_cache

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def recover_stale_jobs_on_boot() -> int:
    db = SessionLocal()
    recovered = 0
    try:
        rows = (
            db.query(CompressedModel)
            .filter(CompressedModel.status.in_(("COMPRESSING", "QUEUED")))
            .all()
        )
        now = time.time()
        for r in rows:
            created_ts = r.created_at.timestamp() if r.created_at else now
            if now - created_ts > 1800:
                r.status = "FAILED"
                r.error_log = "Container restarted while compression was in progress."
                recovered += 1
        db.commit()
    finally:
        db.close()
    return recovered


def cleanup_old_temp_dirs() -> int:
    removed = 0
    for base in (Path("/data/models/.tmp"), PROJECT_ROOT / "data" / "models" / ".tmp"):
        if not base.exists():
            continue
        now = time.time()
        for child in base.iterdir():
            try:
                if now - child.stat().st_mtime > 3600:
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
                    removed += 1
            except Exception:
                pass
    return removed


def purge_expired_models_and_tokens() -> int:
    """Delete .gguf files older than MODEL_RETENTION_DAYS (7 days) and mark DB rows EXPIRED."""
    retention_days = max(1, int(settings.MODEL_RETENTION_DAYS or 7))
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    expired_count = 0
    db = SessionLocal()
    try:
        expired_models = (
            db.query(CompressedModel)
            .filter(
                CompressedModel.created_at < cutoff,
                CompressedModel.status != "EXPIRED",
            )
            .all()
        )
        for rec in expired_models:
            if rec.file_path:
                model_cache.evict(rec.file_path)
                try:
                    Path(rec.file_path).unlink(missing_ok=True)
                except Exception:
                    pass
                rec.file_path = None
            rec.status = "EXPIRED"
            expired_count += 1

        token_cutoff = datetime.now(timezone.utc) - timedelta(days=2)
        db.query(RevokedToken).filter(RevokedToken.revoked_at < token_cutoff).delete()
        db.commit()
    except Exception as exc:
        db.rollback()
        print(f"[zerogpu-watchdog] Cleanup error: {exc}", flush=True)
    finally:
        db.close()
    return expired_count
