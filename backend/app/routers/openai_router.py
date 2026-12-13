from __future__ import annotations

import asyncio
import json
import secrets
import threading
import time
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..auth import get_user_by_api_key, is_user_admin
from ..config import settings
from ..database import SessionLocal, get_db
from ..models import CompressedModel, User
from ..rate_limit import rate_limiter
from ..schemas import ChatCompletionRequest
from ..services.billing_service import cost_for_tokens, count_tokens, deduct_usage
from ..services.cpu_swarm import get_online_swarm_summary
from ..services.inference_engine import (
    evaluate_model_ram_routing,
    run_chat_completion_stream,
    run_chat_completion_sync,
)

router = APIRouter(prefix="/v1", tags=["openai-compatible"])

QUOTA_EXHAUSTED_MESSAGE = (
    "Compute Quota Reached (0/25 Credits) — Request More Credits / Join Priority List"
)

# Per-user asyncio.Semaphore(1) enforcing max 1 concurrent CPU inference per user
_sem_lock = threading.Lock()
_user_semaphores: dict[int, asyncio.Semaphore] = {}


def _get_user_semaphore(user_id: int) -> asyncio.Semaphore:
    with _sem_lock:
        sem = _user_semaphores.get(user_id)
        if sem is None:
            sem = asyncio.Semaphore(1)
            _user_semaphores[user_id] = sem
        return sem


def _model_identifier(m: CompressedModel) -> str:
    return f"{m.hf_repo_id}:{m.quant_type}"


def _resolve_user_model(db: Session, user_id: int, requested_model: str) -> CompressedModel:
    req = requested_model.strip()
    ready_models = (
        db.query(CompressedModel)
        .filter(CompressedModel.user_id == user_id, CompressedModel.status == "READY")
        .order_by(CompressedModel.created_at.desc())
        .all()
    )
    if not ready_models:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": {
                    "message": "No READY compressed models found in your workspace. Compress a Hugging Face model in /dashboard first.",
                    "type": "model_not_found",
                }
            },
        )

    for m in ready_models:
        full_id = _model_identifier(m)
        if (
            req == full_id
            or req.lower() == full_id.lower()
            or req == m.hf_repo_id
            or req.lower() == m.hf_repo_id.lower()
            or req == str(m.id)
        ):
            return m

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={
            "error": {
                "message": f"Model '{req}' not found or not READY. Available: {[_model_identifier(x) for x in ready_models]}",
                "type": "model_not_found",
            }
        },
    )


@router.get("/models")
def list_openai_models(
    user: User = Depends(get_user_by_api_key),
    db: Session = Depends(get_db),
):
    ready_models = (
        db.query(CompressedModel)
        .filter(CompressedModel.user_id == user.id, CompressedModel.status == "READY")
        .order_by(CompressedModel.created_at.desc())
        .all()
    )
    data = []
    for m in ready_models:
        created_ts = int(m.created_at.timestamp()) if m.created_at else int(time.time())
        data.append(
            {
                "id": _model_identifier(m),
                "object": "model",
                "created": created_ts,
                "owned_by": f"zerogpu-user-{user.id}",
                "permission": [],
                "root": m.hf_repo_id,
                "parent": None,
                "zerogpu": {
                    "db_id": m.id,
                    "quant_type": m.quant_type,
                    "compressed_size_mb": m.compressed_size_mb,
                    "tokens_per_sec": m.tokens_per_sec,
                    "backend": "pure-cpu",
                },
            }
        )
    return {"object": "list", "data": data}


@router.post("/chat/completions")
async def create_chat_completion(
    payload: ChatCompletionRequest,
    user: User = Depends(get_user_by_api_key),
    db: Session = Depends(get_db),
):
    # Enforce 10 requests/minute per user
    rate_limiter.check(f"chat_completions:{user.id}", max_requests=10, window_seconds=60)

    if user.plan_status == "PENDING_APPROVAL":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account awaiting admin approval.",
        )

    if int(user.compute_credits or 0) <= 0 and not is_user_admin(user, db):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=QUOTA_EXHAUSTED_MESSAGE,
        )

    target_model = _resolve_user_model(db, user.id, payload.model)
    if not target_model.file_path:
        raise HTTPException(status_code=500, detail="Model GGUF path missing")

    messages_dicts: list[dict[str, str]] = []
    if payload.system and payload.system.strip():
        messages_dicts.append({"role": "system", "content": payload.system.strip()})
    for msg in payload.messages:
        messages_dicts.append({"role": msg.role, "content": msg.content})

    if not messages_dicts:
        raise HTTPException(status_code=400, detail="messages array cannot be empty")

    prompt_text = "\n".join(f"{m['role']}: {m['content']}" for m in messages_dicts)
    prompt_tokens = max(1, count_tokens(prompt_text) + 3 * len(messages_dicts))

    est_min_tokens = prompt_tokens + 16
    if user.free_daily_tokens_remaining < est_min_tokens:
        shortfall = est_min_tokens - user.free_daily_tokens_remaining
        needed_usd = cost_for_tokens(shortfall)
        if user.credit_balance_usd < needed_usd:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={
                    "error": {
                        "message": "Insufficient token quota or USD credit balance.",
                        "type": "insufficient_quota",
                    }
                },
            )

    # Restore .gguf from Cloudflare R2 / S3 if container restarted statelessly
    from ..services.storage_sync import ensure_local_gguf_from_r2

    await asyncio.to_thread(ensure_local_gguf_from_r2, target_model.file_path, user.id)

    # Zero-GPU Local-Only Mode: bypasses all cloud / remote GPU routing
    if settings.ZEROGPU_LOCAL_ONLY:
        swarm_rpc_arg = ""
        swarm_free_ram_mb = 0.0
    else:
        # Pre-flight Pure-CPU RAM & Distributed RPC Swarm Admission Check (raises clean HTTP 400 if insufficient)
        swarm_info = get_online_swarm_summary(db)
        swarm_rpc_arg = str(swarm_info.get("rpc_arg") or "")
        swarm_free_ram_mb = float(swarm_info.get("free_ram_mb") or 0.0)
    evaluate_model_ram_routing(
        file_path=target_model.file_path,
        swarm_rpc_arg=swarm_rpc_arg,
        swarm_free_ram_mb=swarm_free_ram_mb,
    )

    # Deduct 1 compute credit on heavy inference sessions (max_tokens >= 512 or prompt >= 512 tokens)
    is_heavy_session = payload.max_tokens >= 512 or prompt_tokens >= 512
    if is_heavy_session and not is_user_admin(user, db):
        db.query(User).filter(User.id == user.id, User.compute_credits >= 1).update(
            {User.compute_credits: User.compute_credits - 1},
            synchronize_session=False,
        )
        db.commit()
        db.refresh(user)

    user_sem = _get_user_semaphore(user.id)
    if user_sem.locked():
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="1 concurrent pure-CPU inference stream is already active for your account. Please wait for it to finish.",
        )

    completion_id = f"chatcmpl-zg-{secrets.token_hex(10)}"
    created_ts = int(time.time())
    model_name = _model_identifier(target_model)
    file_path = target_model.file_path
    model_db_id = target_model.id
    user_id = user.id

    if not payload.stream:
        async with user_sem:
            assistant_text, latency_ms = await asyncio.to_thread(
                run_chat_completion_sync,
                file_path,
                messages_dicts,
                payload.temperature,
                payload.max_tokens,
                swarm_rpc_arg,
                swarm_free_ram_mb,
            )
        completion_tokens = max(1, count_tokens(assistant_text)) if assistant_text else 0
        total_tokens = prompt_tokens + completion_tokens
        tok_per_sec = round((completion_tokens / max(latency_ms / 1000.0, 0.001)), 2)

        try:
            billing_res = deduct_usage(
                db=db,
                user=user,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                model_id=model_db_id,
                latency_ms=latency_ms,
            )
        except ValueError as exc:
            raise HTTPException(status_code=402, detail=str(exc))

        return {
            "id": completion_id,
            "object": "chat.completion",
            "created": created_ts,
            "model": model_name,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": assistant_text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
            },
            "x_zerogpu": {
                "backend": "pure-cpu-rpc" if swarm_rpc_arg else "pure-cpu-mmap",
                "latency_ms": round(latency_ms, 1),
                "tokens_per_sec": tok_per_sec,
                "cost_usd": round(billing_res["cost_usd"], 6),
                "free_tokens_used": billing_res["free_used"],
            },
        }

    # Acquire semaphore before returning StreamingResponse and release cleanly in finally
    await user_sem.acquire()

    async def sse_generator():
        try:
            loop = asyncio.get_running_loop()
            q: asyncio.Queue = asyncio.Queue()
            t_start = time.perf_counter()

            def _producer():
                try:
                    for delta_text in run_chat_completion_stream(
                        file_path,
                        messages_dicts,
                        payload.temperature,
                        payload.max_tokens,
                        swarm_rpc_arg,
                        swarm_free_ram_mb,
                    ):
                        loop.call_soon_threadsafe(q.put_nowait, ("token", delta_text))
                    loop.call_soon_threadsafe(q.put_nowait, ("eof", None))
                except Exception as err:
                    loop.call_soon_threadsafe(q.put_nowait, ("err", str(err)))

            threading.Thread(target=_producer, daemon=True).start()

            init_chunk = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created_ts,
                "model": model_name,
                "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}],
            }
            yield f"data: {json.dumps(init_chunk)}\n\n"

            collected_pieces: list[str] = []
            while True:
                kind, val = await q.get()
                if kind == "token":
                    collected_pieces.append(val)
                    chunk_obj = {
                        "id": completion_id,
                        "object": "chat.completion.chunk",
                        "created": created_ts,
                        "model": model_name,
                        "choices": [
                            {"index": 0, "delta": {"content": val}, "finish_reason": None}
                        ],
                    }
                    yield f"data: {json.dumps(chunk_obj)}\n\n"
                elif kind == "err":
                    err_chunk = {
                        "error": {"message": val, "type": "server_error"},
                    }
                    yield f"data: {json.dumps(err_chunk)}\n\n"
                    break
                elif kind == "eof":
                    break

            latency_ms = (time.perf_counter() - t_start) * 1000.0
            full_output = "".join(collected_pieces)
            completion_tokens = max(1, count_tokens(full_output)) if full_output else 0
            total_tokens = prompt_tokens + completion_tokens
            tok_per_sec = round((completion_tokens / max(latency_ms / 1000.0, 0.001)), 2)

            cost_usd = 0.0
            free_used = 0
            stream_db = SessionLocal()
            try:
                u_row = stream_db.query(User).filter(User.id == user_id).first()
                if u_row:
                    res = deduct_usage(
                        db=stream_db,
                        user=u_row,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        model_id=model_db_id,
                        latency_ms=latency_ms,
                    )
                    cost_usd = res["cost_usd"]
                    free_used = res["free_used"]
            except Exception:
                stream_db.rollback()
            finally:
                stream_db.close()

            final_chunk = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created_ts,
                "model": model_name,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                },
                "x_zerogpu": {
                    "backend": "pure-cpu-rpc" if swarm_rpc_arg else "pure-cpu-mmap",
                    "latency_ms": round(latency_ms, 1),
                    "tokens_per_sec": tok_per_sec,
                    "cost_usd": round(cost_usd, 6),
                    "free_tokens_used": free_used,
                },
            }
            yield f"data: {json.dumps(final_chunk)}\n\n"
            yield "data: [DONE]\n\n"
        finally:
            user_sem.release()

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
