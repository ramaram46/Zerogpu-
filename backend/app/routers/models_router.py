from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import sys
import time
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..auth import bearer_scheme, get_current_user, get_user_by_api_key, is_user_admin
from ..config import settings
from ..database import get_db
from ..models import CompressedModel, PlatformSetting, UsageLog, User
from ..rate_limit import rate_limiter
from ..schemas import CompressRequest, ExportHfRequest
from ..services.compression_worker import CompressionQueueItem, job_broker
from ..services.cpu_swarm import get_online_swarm_summary
from ..services.inference_engine import model_cache
from ..services.storage_sync import (
    delete_gguf_from_r2,
    ensure_local_gguf_from_r2,
    is_r2_configured,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

router = APIRouter(prefix="/api/models", tags=["models"])

_HF_REPO_RE = re.compile(
    r"^[a-zA-Z0-9_-]{1,64}/[a-zA-Z0-9._-]{1,96}$"
)

QUOTA_EXHAUSTED_MESSAGE = (
    "Compute Quota Reached (0/25 Credits) — Request More Credits / Join Priority List"
)

DOWNLOAD_TICKET_TTL_SECONDS = 300


def _sign_download_ticket(user_id: int, model_id: int, exp_ts: int) -> str:
    payload = f"dl:{user_id}:{model_id}:{exp_ts}"
    sig = hmac.new(
        settings.JWT_SECRET_KEY.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{user_id}.{model_id}.{exp_ts}.{sig}"


def _verify_download_ticket(ticket: str, expected_model_id: int) -> Optional[int]:
    try:
        parts = ticket.strip().split(".")
        if len(parts) != 4:
            return None
        uid = int(parts[0])
        mid = int(parts[1])
        exp_ts = int(parts[2])
        sig = parts[3]
        if mid != expected_model_id or exp_ts < int(time.time()):
            return None
        expected_sig = _sign_download_ticket(uid, mid, exp_ts).rsplit(".", 1)[1]
        if not hmac.compare_digest(sig, expected_sig):
            return None
        return uid
    except Exception:
        return None


def _resolve_safe_gguf_path(raw_file_path: str) -> Path:
    resolved = Path(raw_file_path).resolve()
    if resolved.suffix.lower() != ".gguf":
        raise HTTPException(status_code=400, detail="Artifact is not a .gguf file.")
    allowed_roots = [
        Path(settings.MODELS_DIR).resolve(),
        Path("/data/models").resolve(),
        Path("/tmp/zerogpu_models").resolve(),
        (PROJECT_ROOT / "data" / "models").resolve(),
        (PROJECT_ROOT / "engine" / "models").resolve(),
    ]
    if not any(
        resolved == root or root in resolved.parents for root in allowed_roots
    ):
        raise HTTPException(status_code=403, detail="Artifact path outside allowed storage directory.")
    return resolved


def format_model_out(m: CompressedModel) -> dict:
    size_saved_pct = None
    if m.original_size_mb and m.compressed_size_mb and m.original_size_mb > 0:
        size_saved_pct = round(
            max(0.0, (1.0 - (m.compressed_size_mb / m.original_size_mb)) * 100.0), 1
        )
    gguf_filename = Path(m.file_path).name if m.file_path else None
    return {
        "id": m.id,
        "hf_repo_id": m.hf_repo_id,
        "openai_model_id": f"{m.hf_repo_id}:{m.quant_type}",
        "quant_type": m.quant_type,
        "file_path": m.file_path,
        "gguf_filename": gguf_filename,
        "original_size_mb": m.original_size_mb,
        "compressed_size_mb": m.compressed_size_mb,
        "file_size_mb": m.compressed_size_mb,
        "size_saved_pct": size_saved_pct,
        "tokens_per_sec": m.tokens_per_sec,
        "prompt_per_sec": m.prompt_per_sec,
        "ram_mb": m.ram_mb,
        "cost_savings_pct": m.cost_savings_pct,
        "status": m.status,
        "error_log": m.error_log,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


@router.get("")
def list_models(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    models = (
        db.query(CompressedModel)
        .filter(CompressedModel.user_id == current_user.id)
        .order_by(CompressedModel.created_at.desc(), CompressedModel.id.desc())
        .all()
    )

    ready_models = [m for m in models if m.status == "READY"]
    active_count = len(ready_models)

    tok_row = (
        db.query(
            func.coalesce(
                func.sum(UsageLog.prompt_tokens + UsageLog.completion_tokens), 0
            ),
            func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
        )
        .filter(UsageLog.user_id == current_user.id)
        .first()
    )
    total_tokens = int(tok_row[0] or 0) if tok_row else 0

    speeds = [
        m.tokens_per_sec
        for m in ready_models
        if m.tokens_per_sec and m.tokens_per_sec > 0
    ]
    avg_speed = round(sum(speeds) / len(speeds), 2) if speeds else 0.0

    return {
        "kpis": {
            "active_models_deployed": active_count,
            "total_tokens_served": total_tokens,
            "avg_speed_tok_s": avg_speed,
        },
        "compute_credits": int(current_user.compute_credits or 0),
        "plan_status": current_user.plan_status,
        "queue_depth": job_broker.queue_depth(),
        "r2_storage_configured": is_r2_configured(),
        "swarm_summary": get_online_swarm_summary(db),
        "models": [format_model_out(m) for m in models],
    }


@router.get("/popular")
def list_popular_models():
    """
    Return pre-configured popular open-source models ready for one-click compression.
    All are pure-CPU friendly, coding-capable, and under ~10GB quantized.
    """
    return {
        "popular_models": [
            {
                "hf_repo_id": "Qwen/Qwen2.5-Coder-3B-Instruct",
                "quant_type": "Q4_K_M",
                "label": "Qwen2.5-Coder 3B",
                "hint": "3B · Best coding · ~4GB RAM · Default",
                "is_default": True,
                "category": "coding",
                "params_b": 3,
                "estimated_ram_gb": 4,
                "tokens_per_sec_est": 30,
                "iq_retention_pct": 92,
            },
            {
                "hf_repo_id": "Qwen/Qwen2.5-Coder-7B-Instruct",
                "quant_type": "Q4_K_M",
                "label": "Qwen2.5-Coder 7B",
                "hint": "7B · Stronger coding · ~7GB RAM",
                "is_default": False,
                "category": "coding",
                "params_b": 7,
                "estimated_ram_gb": 7,
                "tokens_per_sec_est": 18,
                "iq_retention_pct": 93,
            },
            {
                "hf_repo_id": "deepseek-ai/deepseek-coder-6.7b-instruct",
                "quant_type": "Q4_K_M",
                "label": "DeepSeek-Coder 6.7B",
                "hint": "6.7B · Classic coding model · ~6GB RAM",
                "is_default": False,
                "category": "coding",
                "params_b": 6.7,
                "estimated_ram_gb": 6,
                "tokens_per_sec_est": 20,
                "iq_retention_pct": 91,
            },
            {
                "hf_repo_id": "codellama/CodeLlama-7b-Instruct-hf",
                "quant_type": "Q4_K_M",
                "label": "CodeLlama 7B",
                "hint": "7B · Meta's coding model · ~7GB RAM",
                "is_default": False,
                "category": "coding",
                "params_b": 7,
                "estimated_ram_gb": 7,
                "tokens_per_sec_est": 17,
                "iq_retention_pct": 90,
            },
            {
                "hf_repo_id": "microsoft/Phi-3-mini-4k-instruct",
                "quant_type": "Q4_K_M",
                "label": "Phi-3 Mini 4K",
                "hint": "3.8B · Microsoft's small model · ~3.5GB RAM",
                "is_default": False,
                "category": "general",
                "params_b": 3.8,
                "estimated_ram_gb": 3.5,
                "tokens_per_sec_est": 35,
                "iq_retention_pct": 88,
            },
        ],
        "default_model": "Qwen/Qwen2.5-Coder-3B-Instruct",
        "default_quant": "Q4_K_M",
    }


@router.post("/compress", status_code=status.HTTP_202_ACCEPTED)
async def start_compression(
    payload: CompressRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.plan_status == "PENDING_APPROVAL":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is awaiting admin approval before running CPU compression jobs.",
        )

    pause_row = db.query(PlatformSetting).filter(PlatformSetting.key == "pause_compressions").first()
    if pause_row and (pause_row.value or "").strip().lower() in ("1", "true", "yes") and not is_user_admin(current_user, db):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="New model compressions are temporarily paused by the administrator.",
        )

    if int(current_user.compute_credits or 0) <= 0 and not is_user_admin(current_user, db):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=QUOTA_EXHAUSTED_MESSAGE,
        )

    repo_clean = payload.hf_repo_id.strip()
    if ".." in repo_clean or not _HF_REPO_RE.match(repo_clean):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Hugging Face Repo ID. Expected format 'org/model-name' (e.g. Qwen/Qwen2.5-0.5B-Instruct).",
        )

    rate_limiter.check(f"compress:{current_user.id}", max_requests=10, window_seconds=3600)

    active_jobs = (
        db.query(CompressedModel)
        .filter(
            CompressedModel.user_id == current_user.id,
            CompressedModel.status.in_(("QUEUED", "COMPRESSING")),
        )
        .count()
    )
    if active_jobs >= 3 and not is_user_admin(current_user, db):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="You already have 3 queued/active compression jobs. Please wait for completion.",
        )

    stored_count = (
        db.query(CompressedModel)
        .filter(CompressedModel.user_id == current_user.id)
        .count()
    )
    if stored_count >= 10 and not is_user_admin(current_user, db):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Model storage limit (10 models) reached. Delete an unused model first.",
        )

    effective_hf_token = (
        (payload.hf_token or "").strip() or settings.HF_TOKEN.strip() or None
    )
    swarm_ram_mb = float(get_online_swarm_summary(db).get("free_ram_mb") or 0.0)
    quant_upper = payload.quant_type.upper()

    from engine.compressor import validate_hf_repo

    try:
        repo_meta = await asyncio.to_thread(
            validate_hf_repo,
            repo_clean,
            effective_hf_token,
            quant_upper,
            swarm_ram_mb,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except (TimeoutError, ConnectionError) as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=str(exc),
        )

    if not is_user_admin(current_user, db):
        deducted = (
            db.query(User)
            .filter(User.id == current_user.id, User.compute_credits >= 1)
            .update(
                {User.compute_credits: User.compute_credits - 1},
                synchronize_session=False,
            )
        )
        if deducted == 0:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=QUOTA_EXHAUSTED_MESSAGE,
            )

    initial_status = "QUEUED" if job_broker.is_busy() else "COMPRESSING"
    rec = CompressedModel(
        user_id=current_user.id,
        hf_repo_id=repo_meta["repo_id"],
        quant_type=quant_upper,
        original_size_mb=repo_meta.get("estimated_download_mb") or None,
        status=initial_status,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    db.refresh(current_user)

    job_broker.enqueue(
        CompressionQueueItem(
            model_id=rec.id,
            user_id=current_user.id,
            hf_repo_id=rec.hf_repo_id,
            quant_type=rec.quant_type,
            hf_token=effective_hf_token,
        )
    )

    return {
        "model": format_model_out(rec),
        "compute_credits": int(current_user.compute_credits or 0),
    }


@router.post("/{model_id}/download-ticket")
def create_model_download_ticket(
    model_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Issue a 5-minute HMAC-signed single-artifact URL so native browser streaming downloads work without buffering in JS RAM."""
    rec = (
        db.query(CompressedModel)
        .filter(
            CompressedModel.id == model_id,
            CompressedModel.user_id == current_user.id,
        )
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Model not found")
    if rec.status != "READY" or not rec.file_path:
        raise HTTPException(status_code=400, detail="Model GGUF artifact is not READY yet.")

    exp_ts = int(time.time()) + DOWNLOAD_TICKET_TTL_SECONDS
    ticket = _sign_download_ticket(current_user.id, rec.id, exp_ts)
    filename = Path(rec.file_path).name
    return {
        "download_url": f"/api/models/{rec.id}/download?ticket={ticket}",
        "filename": filename,
        "expires_in": DOWNLOAD_TICKET_TTL_SECONDS,
    }


@router.get("/{model_id}/download")
async def download_model_gguf(
    model_id: int,
    ticket: Optional[str] = Query(default=None),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
):
    """Stream a quantized .gguf artifact directly to disk (supports ?ticket= for browsers or Bearer token for curl/CLI)."""
    owner_user_id: Optional[int] = None
    if ticket:
        owner_user_id = _verify_download_ticket(ticket, model_id)
        if owner_user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired download ticket.",
            )
    elif credentials and credentials.credentials:
        auth_user = get_user_by_api_key(credentials=credentials, db=db)
        owner_user_id = auth_user.id
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to download .gguf artifact.",
        )

    rec = (
        db.query(CompressedModel)
        .filter(
            CompressedModel.id == model_id,
            CompressedModel.user_id == owner_user_id,
        )
        .first()
    )
    if not rec or rec.status != "READY" or not rec.file_path:
        raise HTTPException(status_code=404, detail="Quantized .gguf artifact not found.")

    safe_path = _resolve_safe_gguf_path(rec.file_path)
    if not safe_path.exists():
        await asyncio.to_thread(ensure_local_gguf_from_r2, safe_path, owner_user_id)

    if not safe_path.exists() or not safe_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Quantized .gguf file is no longer on local disk (purged after 7-day retention or container restart).",
        )

    return FileResponse(
        path=str(safe_path),
        media_type="application/octet-stream",
        filename=safe_path.name,
    )


@router.post("/{model_id}/export-hf")
async def export_gguf_to_huggingface(
    model_id: int,
    payload: ExportHfRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export a quantized .gguf artifact + pure-CPU README model card directly to Hugging Face Hub using an in-memory HF_TOKEN."""
    rate_limiter.check(f"export_hf:{current_user.id}", max_requests=6, window_seconds=3600)

    target_repo = payload.target_repo_id.strip()
    if ".." in target_repo or not _HF_REPO_RE.match(target_repo):
        raise HTTPException(
            status_code=400,
            detail="Invalid target Hugging Face Repo ID. Expected 'username/model-gguf'.",
        )

    clean_token = payload.hf_token.strip()
    if not clean_token.startswith("hf_"):
        raise HTTPException(
            status_code=400,
            detail="Enter a valid Hugging Face write token starting with 'hf_'.",
        )

    rec = (
        db.query(CompressedModel)
        .filter(
            CompressedModel.id == model_id,
            CompressedModel.user_id == current_user.id,
        )
        .first()
    )
    if not rec or rec.status != "READY" or not rec.file_path:
        raise HTTPException(status_code=404, detail="READY .gguf model not found.")

    safe_path = _resolve_safe_gguf_path(rec.file_path)
    if not safe_path.exists():
        await asyncio.to_thread(ensure_local_gguf_from_r2, safe_path, current_user.id)
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Quantized .gguf file missing on disk.")

    def _push_sync() -> str:
        from huggingface_hub import HfApi

        api = HfApi(token=clean_token)
        api.create_repo(
            repo_id=target_repo,
            repo_type="model",
            private=bool(payload.private),
            exist_ok=True,
        )
        api.upload_file(
            path_or_fileobj=str(safe_path),
            path_in_repo=safe_path.name,
            repo_id=target_repo,
            repo_type="model",
            commit_message=f"Upload {rec.quant_type} pure-CPU GGUF quantized via ZeroGPU",
        )
        readme_md = (
            f"---\n"
            f"base_model: {rec.hf_repo_id}\n"
            f"tags:\n"
            f"  - gguf\n"
            f"  - llama.cpp\n"
            f"  - pure-cpu\n"
            f"  - zerogpu\n"
            f"---\n\n"
            f"# {target_repo} ({rec.quant_type} Pure-CPU GGUF)\n\n"
            f"- **Source Checkpoint**: `{rec.hf_repo_id}`\n"
            f"- **Quantization Preset**: `{rec.quant_type}`\n"
            f"- **Artifact**: `{safe_path.name}` ({rec.compressed_size_mb or 0:.2f} MB)\n"
            f"- **Pure-CPU Throughput**: `{rec.tokens_per_sec or 0:.2f} tok/s` (OpenBLAS + SIMD, 0% GPU)\n"
        )
        api.upload_file(
            path_or_fileobj=readme_md.encode("utf-8"),
            path_in_repo="README.md",
            repo_id=target_repo,
            repo_type="model",
            commit_message="Add pure-CPU GGUF model card",
        )
        return f"https://huggingface.co/{target_repo}"

    try:
        hub_url = await asyncio.to_thread(_push_sync)
    except Exception as exc:
        safe_err = re.sub(r"hf_[A-Za-z0-9]{8,}", "hf_***REDACTED***", str(exc))
        raise HTTPException(
            status_code=400,
            detail=f"Hugging Face export failed: {safe_err[:300]}",
        )

    return {
        "status": "exported",
        "repo_id": target_repo,
        "filename": safe_path.name,
        "hub_url": hub_url,
    }


def _build_sse_response(rec: CompressedModel) -> StreamingResponse:
    initial_status = rec.status
    initial_payload = format_model_out(rec)
    model_id = rec.id

    async def event_generator():
        existing_logs = job_broker.get_logs(model_id)
        if not existing_logs and initial_status in ("READY", "FAILED"):
            msg = (
                f"[ZeroGPU] Ready: {initial_payload.get('file_path')} "
                f"({initial_payload.get('compressed_size_mb') or 0:.2f} MB, "
                f"{initial_payload.get('tokens_per_sec') or 0:.2f} tok/s)"
                if initial_status == "READY"
                else f"[ERROR] {initial_payload.get('error_log') or 'Compression failed'}"
            )
            yield f"data: {json.dumps({'type': 'log', 'ts': 'saved', 'message': msg})}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'status': initial_status, 'model': initial_payload})}\n\n"
            return

        async for evt in job_broker.subscribe(model_id):
            yield f"data: {json.dumps(evt)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{model_id}/logs")
async def get_or_stream_model_logs(
    model_id: int,
    request: Request,
    stream: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rec = (
        db.query(CompressedModel)
        .filter(
            CompressedModel.id == model_id,
            CompressedModel.user_id == current_user.id,
        )
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Model not found")

    accept_hdr = (request.headers.get("accept") or "").lower()
    if stream or "text/event-stream" in accept_hdr:
        return _build_sse_response(rec)

    logs = job_broker.get_logs(rec.id)
    if not logs and rec.status == "READY":
        logs = [
            {
                "ts": "saved",
                "type": "log",
                "message": (
                    f"[ZeroGPU] Pure-CPU quantized artifact ready ({rec.compressed_size_mb or 0:.2f} MB, "
                    f"{rec.tokens_per_sec or 0:.2f} tok/s)"
                ),
            }
        ]
    elif not logs and rec.status == "FAILED" and rec.error_log:
        logs = [{"ts": "saved", "type": "error", "message": rec.error_log}]

    return {
        "id": rec.id,
        "status": rec.status,
        "logs": logs,
        "model": format_model_out(rec),
    }


@router.get("/{model_id}/events")
async def stream_model_events(
    model_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rec = (
        db.query(CompressedModel)
        .filter(
            CompressedModel.id == model_id,
            CompressedModel.user_id == current_user.id,
        )
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Model not found")
    return _build_sse_response(rec)


@router.delete("/{model_id}")
def delete_model(
    model_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rec = (
        db.query(CompressedModel)
        .filter(
            CompressedModel.id == model_id,
            CompressedModel.user_id == current_user.id,
        )
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Model not found")

    if rec.file_path:
        model_cache.evict(rec.file_path)
        delete_gguf_from_r2(rec.file_path, current_user.id)
        try:
            Path(rec.file_path).unlink(missing_ok=True)
        except Exception:
            pass

    db.query(UsageLog).filter(UsageLog.model_id == rec.id).update({"model_id": None})
    db.delete(rec)
    db.commit()
    job_broker.reset(model_id)
    return {"status": "deleted", "id": model_id}
