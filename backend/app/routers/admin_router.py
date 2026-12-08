"""
ZeroGPU Bank-Grade Admin Command Center (/backend/app/routers/admin_router.py)
4-Layer Zero-Trust Security:
  1. Valid non-revoked JWT Bearer or HttpOnly cookie session
  2. Strict constant-time match against env-locked ADMIN_EMAIL (zerogpu@gmail.com)
  3. Stealth HTTP 404 Not Found for ALL unauthorized / non-admin probes (zero scanner detection)
  4. Secondary 6-digit ADMIN_PIN verified via hmac.compare_digest into a 2-hour
     HttpOnly, Secure, SameSite=Strict cookie (`zg_admin_pin`), with 30-min IP lockout after 5 failures
  + Immutable AdminAuditLogs recording every administrative action.
"""

from __future__ import annotations

import csv
import hmac
import io
import json
import math
import re
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import psutil
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import (
    ADMIN_PIN_COOKIE_NAME,
    ADMIN_PIN_TTL_SECONDS,
    check_ip_brute_force_lock,
    clear_failed_auth_attempts,
    create_admin_pin_cookie_token,
    record_failed_auth_attempt,
    require_admin_user,
    require_stealth_admin_identity,
    verify_admin_pin_cookie_token,
    write_admin_audit_log,
)
from ..config import settings
from ..database import get_db
from ..models import (
    AdminAuditLog,
    ApiKey,
    CompressedModel,
    CpuSwarmNode,
    CreditRequest,
    InviteCode,
    PasswordResetToken,
    PaymentTransaction,
    PlatformSetting,
    TrialClaim,
    UpiPaymentProof,
    UsageLog,
    User,
)
from ..rate_limit import get_client_ip
from ..security.anti_abuse import get_registration_mode
from ..services.compression_worker import job_broker
from ..services.cpu_swarm import (
    get_online_swarm_summary,
    probe_rpc_node,
    refresh_swarm_health,
    validate_rpc_host_port,
)
from ..services.email_service import (
    send_pro_trial_welcome_email,
    send_ticket_reply_email,
)
from ..services.inference_engine import model_cache
from ..services.storage_sync import delete_gguf_from_r2, is_r2_configured
from ..services.worker_watchdog import (
    cleanup_old_temp_dirs,
    purge_expired_models_and_tokens,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])

_UPI_VPA_RE = re.compile(r"^[A-Za-z0-9._-]{2,64}@[A-Za-z0-9]{2,32}$")
_HTTPS_TEMPLATE_RE = re.compile(
    r"^https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?(?:/[^\s<>\"']*)?$"
)


class AdminPinUnlockRequest(BaseModel):
    pin: str = Field(..., min_length=6, max_length=6, pattern="^[0-9]{6}$")


class UpdatePlatformSettingsRequest(BaseModel):
    registration_mode: Optional[str] = Field(
        default=None,
        pattern="^(open|pro_trial_open|approval|approval_required|invite_only)$",
    )
    pause_compressions: Optional[bool] = None
    trial_credit_cap: Optional[int] = Field(default=None, ge=1, le=25)
    enable_payments: Optional[bool] = None
    free_daily_tokens: Optional[int] = Field(default=None, ge=0, le=100_000_000)
    fampay_upi_id: Optional[str] = Field(default=None, max_length=100)
    fampay_payee_name: Optional[str] = Field(default=None, max_length=60)
    usd_to_inr_rate: Optional[float] = Field(default=None, ge=1.0, le=500.0)
    custom_gateway_name: Optional[str] = Field(default=None, max_length=40)
    custom_checkout_url: Optional[str] = Field(default=None, max_length=450)
    custom_webhook_secret: Optional[str] = Field(default=None, max_length=128)
    rotate_custom_webhook_secret: Optional[bool] = None


class CreateInviteCodeRequest(BaseModel):
    credits: int = Field(default=25, ge=1, le=250)
    note: Optional[str] = Field(default=None, max_length=120)
    count: int = Field(default=1, ge=1, le=20)


class AdjustUserBalanceRequest(BaseModel):
    add_credits: int = Field(default=0, ge=-1000, le=1000)
    set_credits: Optional[int] = Field(default=None, ge=0, le=10000)
    add_tokens: int = Field(default=0, ge=-10_000_000, le=10_000_000)
    add_usd: float = Field(default=0.0, ge=-10_000.0, le=10_000.0)


class DecisionRequest(BaseModel):
    action: str = Field(..., pattern="^(approve|reject|deny)$")
    grant_credits: int = Field(default=25, ge=0, le=250)
    reply_message: Optional[str] = Field(default=None, max_length=1000)


class CreateSwarmNodeRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    host_port: str = Field(..., min_length=6, max_length=160)
    cpu_cores: int = Field(default=4, ge=1, le=1024)
    free_ram_mb: int = Field(default=8192, ge=256, le=4_194_304)


def _upsert_setting(db: Session, key: str, value: str) -> None:
    row = db.query(PlatformSetting).filter(PlatformSetting.key == key).first()
    if row:
        row.value = value
    else:
        db.add(PlatformSetting(key=key, value=value))


def _get_bool_setting(db: Session, key: str, default: bool = False) -> bool:
    row = db.query(PlatformSetting).filter(PlatformSetting.key == key).first()
    if not row or row.value is None:
        return default
    return row.value.strip().lower() in ("1", "true", "yes")


def _get_int_setting(db: Session, key: str, default: int) -> int:
    row = db.query(PlatformSetting).filter(PlatformSetting.key == key).first()
    if not row or not row.value:
        return default
    try:
        return int(row.value.strip())
    except ValueError:
        return default


def log_admin_action(
    db: Session,
    admin_user: User,
    action: str,
    request: Optional[Request] = None,
    target_id: Optional[str] = None,
    details: Optional[dict] = None,
) -> None:
    ip = get_client_ip(request) if request is not None else None
    write_admin_audit_log(
        db,
        actor_email=admin_user.email,
        action=action,
        ip_address=ip,
        target_id=str(target_id) if target_id is not None else None,
        details=json.dumps(details, default=str) if details else None,
    )


def sync_runtime_settings_from_db(db: Session) -> None:
    rows = db.query(PlatformSetting).all()
    kv = {r.key: r.value for r in rows}
    if "enable_payments" in kv:
        settings.ENABLE_PAYMENTS = kv["enable_payments"].lower() == "true"
    if "trial_credit_cap" in kv:
        try:
            settings.TRIAL_CREDIT_CAP = min(25, max(1, int(kv["trial_credit_cap"])))
        except ValueError:
            pass
    if "free_daily_tokens" in kv:
        try:
            settings.FREE_DAILY_TOKENS = int(kv["free_daily_tokens"])
        except ValueError:
            pass
    if "fampay_upi_id" in kv:
        settings.FAMPAY_UPI_ID = kv["fampay_upi_id"]
    if "fampay_payee_name" in kv:
        settings.FAMPAY_PAYEE_NAME = kv["fampay_payee_name"]
    if "usd_to_inr_rate" in kv:
        try:
            val = float(kv["usd_to_inr_rate"])
            if math.isfinite(val) and 1.0 <= val <= 500.0:
                settings.USD_TO_INR_RATE = val
        except ValueError:
            pass
    if "custom_gateway_name" in kv:
        settings.CUSTOM_GATEWAY_NAME = kv["custom_gateway_name"]
    if "custom_checkout_url" in kv:
        settings.CUSTOM_CHECKOUT_URL = kv["custom_checkout_url"]
    if "custom_webhook_secret" in kv and len(kv["custom_webhook_secret"]) >= 16:
        settings.CUSTOM_WEBHOOK_SECRET = kv["custom_webhook_secret"]
    elif len(settings.CUSTOM_WEBHOOK_SECRET.strip()) < 16:
        generated = f"zg_whsec_{secrets.token_hex(20)}"
        settings.CUSTOM_WEBHOOK_SECRET = generated
        _upsert_setting(db, "custom_webhook_secret", generated)
        db.commit()


def _collect_system_telemetry(db: Session) -> dict:
    vm = psutil.virtual_memory()
    cpu_pct = round(psutil.cpu_percent(interval=0.05), 1)
    models_dir = Path("/data/models") if Path("/data/models").exists() else Path(settings.MODELS_DIR)
    models_dir.mkdir(parents=True, exist_ok=True)
    disk = shutil.disk_usage(models_dir)
    gguf_bytes = 0
    gguf_files = 0
    for f in models_dir.rglob("*.gguf"):
        try:
            gguf_bytes += f.stat().st_size
            gguf_files += 1
        except OSError:
            pass
    swarm_summary = get_online_swarm_summary(db)
    return {
        "cpu_load_percent": cpu_pct,
        "cpu_cores_local": psutil.cpu_count(logical=True) or 1,
        "ram_total_mb": round(vm.total / (1024 * 1024), 1),
        "ram_used_mb": round(vm.used / (1024 * 1024), 1),
        "ram_available_mb": round(vm.available / (1024 * 1024), 1),
        "disk_path": str(models_dir),
        "disk_total_gb": round(disk.total / (1024**3), 2),
        "disk_used_gb": round(disk.used / (1024**3), 2),
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "models_gguf_count": gguf_files,
        "models_gguf_mb": round(gguf_bytes / (1024 * 1024), 2),
        "active_worker_queue_count": job_broker.queue_depth() + (1 if job_broker.is_busy() else 0),
        "online_rpc_swarm_nodes": int(swarm_summary.get("online_nodes") or 0),
        "swarm_summary": swarm_summary,
    }


# ------------------------------------------------------------------------------
# Layer 1-3: Stealth Identity Check + Secondary 6-Digit PIN Session Unlock
# ------------------------------------------------------------------------------
@router.get("/session-status")
def admin_session_status(
    request: Request,
    admin_user: User = Depends(require_stealth_admin_identity),
):
    if not settings.REQUIRE_ADMIN_PIN:
        unlocked = True
    else:
        pin_cookie = request.cookies.get(ADMIN_PIN_COOKIE_NAME)
        unlocked = verify_admin_pin_cookie_token(pin_cookie, admin_user.id)
    return {
        "authorized_identity": True,
        "admin_email": admin_user.email,
        "pin_unlocked": unlocked,
        "pin_ttl_seconds": ADMIN_PIN_TTL_SECONDS,
    }


@router.post("/unlock-pin")
@router.post("/pin")
def unlock_admin_pin(
    payload: AdminPinUnlockRequest,
    request: Request,
    response: Response,
    admin_user: User = Depends(require_stealth_admin_identity),
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    check_ip_brute_force_lock(ip)

    expected_pin = (settings.ADMIN_PIN or "").strip()
    submitted_pin = payload.pin.strip()

    if len(expected_pin) != 6 or not hmac.compare_digest(
        submitted_pin.encode("utf-8"), expected_pin.encode("utf-8")
    ):
        record_failed_auth_attempt(
            db, ip, actor_email=admin_user.email, kind="admin_pin"
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid 6-digit Admin PIN.",
        )

    clear_failed_auth_attempts(ip)
    cookie_token = create_admin_pin_cookie_token(admin_user.id)
    response.set_cookie(
        key=ADMIN_PIN_COOKIE_NAME,
        value=cookie_token,
        max_age=ADMIN_PIN_TTL_SECONDS,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/",
    )
    log_admin_action(db, admin_user, "ADMIN_PIN_UNLOCKED", request=request)
    return {"status": "unlocked", "expires_in": ADMIN_PIN_TTL_SECONDS}


@router.post("/lock-pin")
def lock_admin_pin(
    request: Request,
    response: Response,
    admin_user: User = Depends(require_stealth_admin_identity),
    db: Session = Depends(get_db),
):
    response.delete_cookie(
        key=ADMIN_PIN_COOKIE_NAME,
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )
    log_admin_action(db, admin_user, "ADMIN_PIN_LOCKED", request=request)
    return {"status": "locked"}


# ------------------------------------------------------------------------------
# Layer 4: Full PIN-Unlocked Admin Command Center Endpoints
# ------------------------------------------------------------------------------
@router.get("/health")
def get_admin_system_health(
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    return _collect_system_telemetry(db)


@router.post("/purge")
def emergency_disk_purge(
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    """Safely evict orphaned/expired .gguf artifacts & temp dirs without deleting user DB accounts."""
    temp_removed = cleanup_old_temp_dirs()
    expired_purged = purge_expired_models_and_tokens()

    models_dir = Path("/data/models") if Path("/data/models").exists() else Path(settings.MODELS_DIR)
    active_paths = {
        str(Path(p).resolve())
        for (p,) in db.query(CompressedModel.file_path)
        .filter(CompressedModel.file_path.isnot(None), CompressedModel.status == "READY")
        .all()
        if p
    }
    orphan_removed = 0
    freed_bytes = 0
    if models_dir.exists():
        for gguf in models_dir.rglob("*.gguf"):
            try:
                resolved = str(gguf.resolve())
                if resolved not in active_paths:
                    sz = gguf.stat().st_size
                    model_cache.evict(str(gguf))
                    gguf.unlink(missing_ok=True)
                    orphan_removed += 1
                    freed_bytes += sz
            except OSError:
                pass

    details = {
        "expired_models_marked": expired_purged,
        "orphan_gguf_deleted": orphan_removed,
        "temp_dirs_cleaned": temp_removed,
        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
    }
    log_admin_action(db, admin_user, "EMERGENCY_DISK_PURGE", request=request, details=details)
    return {"status": "purged", **details}


@router.get("/audit-logs")
def list_admin_audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(AdminAuditLog)
        .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
        .limit(limit)
        .all()
    )
    return {
        "logs": [
            {
                "id": r.id,
                "admin_email": r.actor_email,
                "actor_email": r.actor_email,
                "action": r.action,
                "target_id": r.target_id,
                "ip_address": r.ip_address,
                "details": r.details,
                "timestamp": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.get("/overview")
def get_admin_overview(
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    users = db.query(User).order_by(User.id.desc()).all()
    user_email_map = {u.id: u.email for u in users}

    model_counts = dict(
        db.query(CompressedModel.user_id, func.count(CompressedModel.id))
        .group_by(CompressedModel.user_id)
        .all()
    )
    usage_agg = {
        uid: {"calls": int(calls or 0), "tokens": int(tokens or 0)}
        for uid, calls, tokens in db.query(
            UsageLog.user_id,
            func.count(UsageLog.id),
            func.coalesce(
                func.sum(UsageLog.prompt_tokens + UsageLog.completion_tokens), 0
            ),
        )
        .group_by(UsageLog.user_id)
        .all()
    }

    total_models = db.query(func.count(CompressedModel.id)).scalar() or 0
    ready_models = (
        db.query(func.count(CompressedModel.id))
        .filter(CompressedModel.status == "READY")
        .scalar()
        or 0
    )
    active_pro_trials = (
        db.query(func.count(User.id))
        .filter(User.plan_status == "pro_trial")
        .scalar()
        or 0
    )
    pending_approvals = (
        db.query(func.count(User.id))
        .filter(User.plan_status == "PENDING_APPROVAL")
        .scalar()
        or 0
    )
    total_api_calls = db.query(func.count(UsageLog.id)).scalar() or 0
    total_tokens_served = (
        db.query(
            func.coalesce(
                func.sum(UsageLog.prompt_tokens + UsageLog.completion_tokens), 0
            )
        ).scalar()
        or 0
    )
    total_revenue_usd = float(
        db.query(func.coalesce(func.sum(PaymentTransaction.amount_usd), 0.0))
        .filter(PaymentTransaction.status == "completed")
        .scalar()
        or 0.0
    )

    telemetry = _collect_system_telemetry(db)

    credit_requests = (
        db.query(CreditRequest)
        .order_by(CreditRequest.created_at.desc(), CreditRequest.id.desc())
        .limit(50)
        .all()
    )
    invite_codes = (
        db.query(InviteCode)
        .order_by(InviteCode.created_at.desc(), InviteCode.id.desc())
        .limit(50)
        .all()
    )
    swarm_nodes = db.query(CpuSwarmNode).order_by(CpuSwarmNode.id.asc()).all()
    recent_models = (
        db.query(CompressedModel)
        .order_by(CompressedModel.created_at.desc(), CompressedModel.id.desc())
        .limit(50)
        .all()
    )
    recent_audit_logs = (
        db.query(AdminAuditLog)
        .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
        .limit(30)
        .all()
    )

    pending_upi_rows = (
        db.query(PaymentTransaction, UpiPaymentProof)
        .outerjoin(
            UpiPaymentProof, UpiPaymentProof.transaction_id == PaymentTransaction.id
        )
        .filter(PaymentTransaction.status == "pending_verification")
        .order_by(PaymentTransaction.created_at.desc())
        .limit(30)
        .all()
    )

    return {
        "kpis": {
            "total_users": len(users),
            "active_pro_trials": int(active_pro_trials),
            "pending_approvals": int(pending_approvals),
            "pending_credit_requests": sum(
                1 for cr in credit_requests if cr.status == "PENDING"
            ),
            "total_models": int(total_models),
            "ready_models": int(ready_models),
            "total_api_calls": int(total_api_calls),
            "total_tokens_served": int(total_tokens_served),
            "total_revenue_usd": round(total_revenue_usd, 2),
            "disk_free_gb": telemetry["disk_free_gb"],
            "cpu_load_percent": telemetry["cpu_load_percent"],
            "ram_available_mb": telemetry["ram_available_mb"],
            "active_worker_queue_count": telemetry["active_worker_queue_count"],
        },
        "telemetry": telemetry,
        "settings": {
            "registration_mode": get_registration_mode(db),
            "pause_compressions": _get_bool_setting(db, "pause_compressions", False),
            "trial_credit_cap": _get_int_setting(
                db, "trial_credit_cap", min(25, max(1, int(settings.TRIAL_CREDIT_CAP or 25)))
            ),
            "admin_email": settings.ADMIN_EMAIL,
            "r2_storage_configured": is_r2_configured(),
            "private_mesh_enforced": not settings.ALLOW_PUBLIC_RPC_NODES,
            "enable_payments": settings.ENABLE_PAYMENTS,
            "free_daily_tokens": settings.FREE_DAILY_TOKENS,
            "fampay_upi_id": settings.FAMPAY_UPI_ID,
            "fampay_payee_name": settings.FAMPAY_PAYEE_NAME,
            "usd_to_inr_rate": settings.USD_TO_INR_RATE,
            "custom_gateway_name": settings.CUSTOM_GATEWAY_NAME,
            "custom_checkout_url": settings.CUSTOM_CHECKOUT_URL,
            "custom_webhook_secret": settings.CUSTOM_WEBHOOK_SECRET,
        },
        "swarm": {
            "summary": telemetry["swarm_summary"],
            "nodes": [
                {
                    "id": n.id,
                    "name": n.name,
                    "host_port": n.host_port,
                    "cpu_cores": n.cpu_cores,
                    "free_ram_mb": n.free_ram_mb,
                    "is_online": n.is_online,
                    "latency_ms": n.latency_ms,
                    "last_checked_at": (
                        n.last_checked_at.isoformat() if n.last_checked_at else None
                    ),
                }
                for n in swarm_nodes
            ],
        },
        "credit_requests": [
            {
                "id": cr.id,
                "user_id": cr.user_id,
                "email": cr.email,
                "full_name": cr.full_name,
                "reason": cr.reason,
                "requested_credits": cr.requested_credits,
                "status": cr.status,
                "admin_reply": cr.admin_reply,
                "created_at": cr.created_at.isoformat() if cr.created_at else None,
            }
            for cr in credit_requests
        ],
        "invite_codes": [
            {
                "id": ic.id,
                "code": ic.code,
                "credits": ic.credits,
                "note": ic.note,
                "is_used": ic.is_used,
                "used_by_email": (
                    user_email_map.get(ic.used_by_user_id)
                    if ic.used_by_user_id
                    else None
                ),
                "created_at": ic.created_at.isoformat() if ic.created_at else None,
            }
            for ic in invite_codes
        ],
        "models": [
            {
                "id": m.id,
                "user_id": m.user_id,
                "user_email": user_email_map.get(m.user_id),
                "hf_repo_id": m.hf_repo_id,
                "quant_type": m.quant_type,
                "status": m.status,
                "compressed_size_mb": m.compressed_size_mb,
                "tokens_per_sec": m.tokens_per_sec,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in recent_models
        ],
        "audit_logs": [
            {
                "id": r.id,
                "admin_email": r.actor_email,
                "action": r.action,
                "target_id": r.target_id,
                "ip_address": r.ip_address,
                "timestamp": r.created_at.isoformat() if r.created_at else None,
            }
            for r in recent_audit_logs
        ],
        "pending_upi_verifications": [
            {
                "transaction_id": tx.id,
                "order_id": tx.provider_session_id,
                "user_email": user_email_map.get(tx.user_id, f"user#{tx.user_id}"),
                "amount_usd": tx.amount_usd,
                "amount_inr": proof.amount_inr if proof else 0.0,
                "utr_number": proof.utr_number if proof else "",
                "created_at": tx.created_at.isoformat() if tx.created_at else None,
            }
            for tx, proof in pending_upi_rows
        ],
        "users": [
            {
                "id": u.id,
                "email": u.email,
                "canonical_email": u.canonical_email,
                "full_name": u.full_name,
                "plan_status": u.plan_status,
                "is_banned": bool(u.is_banned),
                "compute_credits": int(u.compute_credits or 0),
                "build_use_case": u.build_use_case,
                "signup_ip": u.signup_ip,
                "credit_balance_usd": round(u.credit_balance_usd, 4),
                "free_daily_tokens_remaining": u.free_daily_tokens_remaining,
                "models_count": int(model_counts.get(u.id, 0)),
                "api_calls": usage_agg.get(u.id, {"calls": 0})["calls"],
                "tokens_served": usage_agg.get(u.id, {"tokens": 0})["tokens"],
                "created_at": u.created_at.isoformat() if u.created_at else None,
            }
            for u in users
        ],
    }


@router.get("/settings")
def get_platform_settings(
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    return {
        "registration_mode": get_registration_mode(db),
        "pause_compressions": _get_bool_setting(db, "pause_compressions", False),
        "trial_credit_cap": _get_int_setting(db, "trial_credit_cap", 25),
        "enable_payments": settings.ENABLE_PAYMENTS,
    }


@router.post("/settings")
def update_platform_settings(
    payload: UpdatePlatformSettingsRequest,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    changed: dict = {}
    if payload.registration_mode is not None:
        normalized_mode = {
            "open": "pro_trial_open",
            "pro_trial_open": "pro_trial_open",
            "approval": "approval_required",
            "approval_required": "approval_required",
            "invite_only": "invite_only",
        }[payload.registration_mode]
        _upsert_setting(db, "registration_mode", normalized_mode)
        changed["registration_mode"] = normalized_mode

    if payload.pause_compressions is not None:
        val = "true" if payload.pause_compressions else "false"
        _upsert_setting(db, "pause_compressions", val)
        changed["pause_compressions"] = payload.pause_compressions

    if payload.trial_credit_cap is not None:
        cap = min(25, max(1, int(payload.trial_credit_cap)))
        settings.TRIAL_CREDIT_CAP = cap
        _upsert_setting(db, "trial_credit_cap", str(cap))
        changed["trial_credit_cap"] = cap

    if payload.enable_payments is not None:
        settings.ENABLE_PAYMENTS = bool(payload.enable_payments)
        _upsert_setting(
            db, "enable_payments", "true" if settings.ENABLE_PAYMENTS else "false"
        )
        changed["enable_payments"] = settings.ENABLE_PAYMENTS

    if payload.free_daily_tokens is not None:
        settings.FREE_DAILY_TOKENS = int(payload.free_daily_tokens)
        _upsert_setting(db, "free_daily_tokens", str(settings.FREE_DAILY_TOKENS))

    if payload.fampay_upi_id is not None:
        vpa = payload.fampay_upi_id.strip()
        if vpa and not _UPI_VPA_RE.match(vpa):
            raise HTTPException(
                status_code=400, detail="Invalid UPI VPA format (e.g. zerogpu@fam)"
            )
        settings.FAMPAY_UPI_ID = vpa
        _upsert_setting(db, "fampay_upi_id", vpa)

    if payload.fampay_payee_name is not None:
        name = payload.fampay_payee_name.strip() or "ZeroGPU"
        settings.FAMPAY_PAYEE_NAME = name
        _upsert_setting(db, "fampay_payee_name", name)

    if payload.usd_to_inr_rate is not None:
        settings.USD_TO_INR_RATE = round(float(payload.usd_to_inr_rate), 2)
        _upsert_setting(db, "usd_to_inr_rate", str(settings.USD_TO_INR_RATE))

    if payload.custom_gateway_name is not None:
        gw = payload.custom_gateway_name.strip()
        settings.CUSTOM_GATEWAY_NAME = gw
        _upsert_setting(db, "custom_gateway_name", gw)

    if payload.custom_checkout_url is not None:
        curl = payload.custom_checkout_url.strip()
        if curl and not _HTTPS_TEMPLATE_RE.match(curl):
            raise HTTPException(
                status_code=400,
                detail="Custom checkout URL must start with https://",
            )
        settings.CUSTOM_CHECKOUT_URL = curl
        _upsert_setting(db, "custom_checkout_url", curl)

    if payload.rotate_custom_webhook_secret:
        new_sec = f"zg_whsec_{secrets.token_hex(20)}"
        settings.CUSTOM_WEBHOOK_SECRET = new_sec
        _upsert_setting(db, "custom_webhook_secret", new_sec)
        changed["rotated_webhook_secret"] = True

    db.commit()
    log_admin_action(db, admin_user, "UPDATE_SETTINGS", request=request, details=changed)
    return {
        "status": "updated",
        "registration_mode": get_registration_mode(db),
        "pause_compressions": _get_bool_setting(db, "pause_compressions", False),
        "trial_credit_cap": _get_int_setting(db, "trial_credit_cap", 25),
        "enable_payments": settings.ENABLE_PAYMENTS,
    }


@router.get("/users")
def list_users_paginated(
    search: Optional[str] = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1, le=10000),
    limit: int = Query(default=50, ge=1, le=200),
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    q = db.query(User)
    if search and search.strip():
        term = f"%{search.strip()}%"
        q = q.filter(
            or_(
                User.email.ilike(term),
                User.canonical_email.ilike(term),
                User.signup_ip.ilike(term),
                User.full_name.ilike(term),
            )
        )
    total = q.count()
    rows = q.order_by(User.id.desc()).offset((page - 1) * limit).limit(limit).all()
    return {
        "total": total,
        "page": page,
        "limit": limit,
        "users": [
            {
                "id": u.id,
                "email": u.email,
                "canonical_email": u.canonical_email,
                "full_name": u.full_name,
                "plan_status": u.plan_status,
                "is_banned": bool(u.is_banned),
                "compute_credits": int(u.compute_credits or 0),
                "signup_ip": u.signup_ip,
                "created_at": u.created_at.isoformat() if u.created_at else None,
            }
            for u in rows
        ],
    }


@router.post("/invites", status_code=status.HTTP_201_CREATED)
@router.post("/invite-codes", status_code=status.HTTP_201_CREATED)
def generate_invite_codes(
    payload: CreateInviteCodeRequest,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    created = []
    for _ in range(payload.count):
        code = f"ZG-{secrets.token_hex(3).upper()}-{secrets.token_hex(3).upper()}"
        row = InviteCode(
            code=code,
            credits=payload.credits,
            note=(payload.note or "").strip() or None,
            is_used=False,
        )
        db.add(row)
        created.append(code)
    db.commit()
    log_admin_action(
        db,
        admin_user,
        "GENERATE_INVITE_CODES",
        request=request,
        details={"count": payload.count, "credits": payload.credits},
    )
    return {"status": "created", "codes": created}


@router.delete("/invites/{code_id}")
@router.delete("/invite-codes/{code_id}")
def delete_invite_code(
    code_id: int,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    row = db.query(InviteCode).filter(InviteCode.id == code_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Invite code not found")
    db.delete(row)
    db.commit()
    log_admin_action(db, admin_user, "DELETE_INVITE_CODE", request=request, target_id=str(code_id))
    return {"status": "deleted", "id": code_id}


@router.get("/tickets")
def list_support_tickets(
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    rows = db.query(CreditRequest).order_by(CreditRequest.created_at.desc()).limit(100).all()
    return {
        "tickets": [
            {
                "id": cr.id,
                "user_id": cr.user_id,
                "email": cr.email,
                "full_name": cr.full_name,
                "reason": cr.reason,
                "requested_credits": cr.requested_credits,
                "status": cr.status,
                "admin_reply": cr.admin_reply,
                "created_at": cr.created_at.isoformat() if cr.created_at else None,
            }
            for cr in rows
        ]
    }


@router.post("/tickets/{ticket_id}/reply")
@router.post("/credit-requests/{ticket_id}/decision")
def decide_credit_request(
    ticket_id: int,
    payload: DecisionRequest,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    ticket = db.query(CreditRequest).filter(CreditRequest.id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Credit request not found")
    if ticket.status != "PENDING":
        raise HTTPException(status_code=409, detail="Credit request already processed")

    ticket.reviewed_at = datetime.now(timezone.utc)
    reply_clean = (payload.reply_message or "").strip() or None
    ticket.admin_reply = reply_clean
    granted = 0

    if payload.action == "approve":
        granted = max(1, int(payload.grant_credits or 25))
        ticket.status = "APPROVED"
        db.query(User).filter(User.id == ticket.user_id).update(
            {
                User.compute_credits: User.compute_credits + granted,
                User.plan_status: "pro_trial",
            },
            synchronize_session=False,
        )
    else:
        ticket.status = "REJECTED"
    db.commit()

    if reply_clean or granted > 0:
        default_msg = (
            f"Your request for additional compute credits has been approved (+{granted} credits)."
            if payload.action == "approve"
            else "Your compute credit request was reviewed."
        )
        send_ticket_reply_email(
            to_email=ticket.email,
            full_name=ticket.full_name,
            reply_message=reply_clean or default_msg,
            granted_credits=granted,
        )

    log_admin_action(
        db,
        admin_user,
        f"TICKET_{ticket.status}",
        request=request,
        target_id=str(ticket_id),
        details={"granted_credits": granted},
    )
    return {"status": ticket.status, "ticket_id": ticket.id, "granted_credits": granted}


@router.post("/users/{user_id}/approve")
def approve_pending_user(
    user_id: int,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    cap = _get_int_setting(db, "trial_credit_cap", 25)
    target.plan_status = "pro_trial"
    target.compute_credits = max(cap, int(target.compute_credits or 0))
    if target.trial_activated_at is None:
        target.trial_activated_at = datetime.now(timezone.utc)
    db.commit()

    send_pro_trial_welcome_email(
        to_email=target.email,
        full_name=target.full_name or "Builder",
        credits=target.compute_credits,
    )
    log_admin_action(db, admin_user, "APPROVE_USER", request=request, target_id=str(user_id))
    return {
        "status": "approved",
        "user_id": target.id,
        "plan_status": target.plan_status,
        "compute_credits": target.compute_credits,
    }


@router.post("/users/{user_id}/grant-credits")
@router.post("/users/{user_id}/balance")
def adjust_user_balance(
    user_id: int,
    payload: AdjustUserBalanceRequest,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    if payload.set_credits is not None:
        target.compute_credits = max(0, int(payload.set_credits))
    else:
        target.compute_credits = max(0, int(target.compute_credits or 0) + payload.add_credits)

    target.free_daily_tokens_remaining = max(
        0, int(target.free_daily_tokens_remaining or 0) + payload.add_tokens
    )
    target.credit_balance_usd = max(
        0.0, round(float(target.credit_balance_usd or 0.0) + payload.add_usd, 6)
    )
    db.commit()
    log_admin_action(
        db,
        admin_user,
        "GRANT_OR_ADJUST_CREDITS",
        request=request,
        target_id=str(user_id),
        details={"compute_credits": target.compute_credits},
    )
    return {
        "status": "updated",
        "user_id": target.id,
        "compute_credits": target.compute_credits,
        "free_daily_tokens_remaining": target.free_daily_tokens_remaining,
        "credit_balance_usd": target.credit_balance_usd,
    }


@router.post("/users/{user_id}/ban")
def ban_user(
    user_id: int,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target.id == admin_user.id:
        raise HTTPException(status_code=400, detail="Cannot ban the active admin account.")

    target.is_banned = True
    db.query(ApiKey).filter(ApiKey.user_id == target.id).update(
        {ApiKey.is_active: False}, synchronize_session=False
    )
    db.commit()
    log_admin_action(db, admin_user, "BAN_USER", request=request, target_id=str(user_id))
    return {"status": "banned", "user_id": target.id}


@router.post("/users/{user_id}/unban")
def unban_user(
    user_id: int,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    target.is_banned = False
    db.commit()
    log_admin_action(db, admin_user, "UNBAN_USER", request=request, target_id=str(user_id))
    return {"status": "unbanned", "user_id": target.id}


@router.delete("/users/{user_id}")
def admin_delete_user(
    user_id: int,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target.id == admin_user.id:
        raise HTTPException(status_code=400, detail="Cannot delete the active admin account.")

    target_email = target.email
    models = db.query(CompressedModel).filter(CompressedModel.user_id == target.id).all()
    for m in models:
        if m.file_path:
            model_cache.evict(m.file_path)
            try:
                Path(m.file_path).unlink(missing_ok=True)
            except OSError:
                pass
            delete_gguf_from_r2(m.file_path, target.id)

    db.query(UsageLog).filter(UsageLog.user_id == target.id).delete()
    db.query(ApiKey).filter(ApiKey.user_id == target.id).delete()
    db.query(CompressedModel).filter(CompressedModel.user_id == target.id).delete()
    db.query(CreditRequest).filter(CreditRequest.user_id == target.id).delete()
    db.query(PasswordResetToken).filter(PasswordResetToken.user_id == target.id).delete()
    db.query(TrialClaim).filter(TrialClaim.user_id == target.id).delete()
    tx_ids = [
        r[0]
        for r in db.query(PaymentTransaction.id)
        .filter(PaymentTransaction.user_id == target.id)
        .all()
    ]
    if tx_ids:
        db.query(UpiPaymentProof).filter(UpiPaymentProof.transaction_id.in_(tx_ids)).delete(
            synchronize_session=False
        )
    db.query(PaymentTransaction).filter(PaymentTransaction.user_id == target.id).delete()
    db.delete(target)
    db.commit()

    log_admin_action(
        db,
        admin_user,
        "DELETE_USER",
        request=request,
        target_id=str(user_id),
        details={"email": target_email},
    )
    return {"status": "deleted", "user_id": user_id}


@router.get("/models")
def list_all_models(
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    rows = db.query(CompressedModel).order_by(CompressedModel.id.desc()).limit(200).all()
    return {
        "models": [
            {
                "id": m.id,
                "user_id": m.user_id,
                "hf_repo_id": m.hf_repo_id,
                "quant_type": m.quant_type,
                "status": m.status,
                "compressed_size_mb": m.compressed_size_mb,
                "tokens_per_sec": m.tokens_per_sec,
                "file_path": m.file_path,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in rows
        ]
    }


@router.delete("/models/{model_id}")
def admin_delete_model(
    model_id: int,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    rec = db.query(CompressedModel).filter(CompressedModel.id == model_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Model not found")

    repo = rec.hf_repo_id
    if rec.file_path:
        model_cache.evict(rec.file_path)
        try:
            Path(rec.file_path).unlink(missing_ok=True)
        except OSError:
            pass
        delete_gguf_from_r2(rec.file_path, rec.user_id)

    db.query(UsageLog).filter(UsageLog.model_id == rec.id).update({"model_id": None})
    db.delete(rec)
    db.commit()

    log_admin_action(
        db,
        admin_user,
        "DELETE_MODEL",
        request=request,
        target_id=str(model_id),
        details={"hf_repo_id": repo},
    )
    return {"status": "deleted", "model_id": model_id}


@router.get("/swarm/nodes")
def list_swarm_nodes(
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    nodes = db.query(CpuSwarmNode).order_by(CpuSwarmNode.id.asc()).all()
    return {
        "summary": get_online_swarm_summary(db),
        "nodes": [
            {
                "id": n.id,
                "name": n.name,
                "host_port": n.host_port,
                "cpu_cores": n.cpu_cores,
                "free_ram_mb": n.free_ram_mb,
                "is_online": n.is_online,
                "latency_ms": n.latency_ms,
            }
            for n in nodes
        ],
    }


@router.post("/swarm/nodes", status_code=status.HTTP_201_CREATED)
def register_swarm_node(
    payload: CreateSwarmNodeRequest,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    try:
        hp = validate_rpc_host_port(payload.host_port)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    online, latency = probe_rpc_node(hp)
    node = CpuSwarmNode(
        name=payload.name.strip(),
        host_port=hp,
        cpu_cores=payload.cpu_cores,
        free_ram_mb=payload.free_ram_mb,
        is_online=online,
        latency_ms=latency,
        last_checked_at=datetime.now(timezone.utc),
    )
    try:
        db.add(node)
        db.commit()
        db.refresh(node)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"CPU RPC Swarm node '{hp}' is already registered.",
        )

    log_admin_action(
        db,
        admin_user,
        "REGISTER_SWARM_NODE",
        request=request,
        target_id=str(node.id),
        details={"host_port": hp, "free_ram_mb": node.free_ram_mb},
    )
    return {
        "id": node.id,
        "name": node.name,
        "host_port": node.host_port,
        "cpu_cores": node.cpu_cores,
        "free_ram_mb": node.free_ram_mb,
        "is_online": node.is_online,
        "latency_ms": node.latency_ms,
    }


@router.post("/swarm/refresh")
def probe_all_swarm_nodes(
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    nodes = refresh_swarm_health(db)
    return {
        "status": "refreshed",
        "online_nodes": sum(1 for n in nodes if n.is_online),
        "total_nodes": len(nodes),
        "summary": get_online_swarm_summary(db),
    }


@router.delete("/swarm/nodes/{node_id}")
def remove_swarm_node(
    node_id: int,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    node = db.query(CpuSwarmNode).filter(CpuSwarmNode.id == node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Swarm node not found")
    hp = node.host_port
    db.delete(node)
    db.commit()
    log_admin_action(
        db,
        admin_user,
        "REVOKE_SWARM_NODE",
        request=request,
        target_id=str(node_id),
        details={"host_port": hp},
    )
    return {"status": "deleted", "id": node_id}


@router.post("/payments/{transaction_id}/decision")
def decide_pending_upi_payment(
    transaction_id: int,
    payload: DecisionRequest,
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    tx = (
        db.query(PaymentTransaction)
        .filter(PaymentTransaction.id == transaction_id)
        .first()
    )
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if tx.status != "pending_verification":
        raise HTTPException(status_code=409, detail="Transaction already finalized")

    if payload.action == "approve":
        updated = (
            db.query(PaymentTransaction)
            .filter(
                PaymentTransaction.id == transaction_id,
                PaymentTransaction.status == "pending_verification",
            )
            .update({PaymentTransaction.status: "completed"}, synchronize_session=False)
        )
        if updated == 0:
            db.rollback()
            raise HTTPException(status_code=409, detail="Transaction already finalized")
        db.query(User).filter(User.id == tx.user_id).update(
            {User.credit_balance_usd: User.credit_balance_usd + round(tx.amount_usd, 4)},
            synchronize_session=False,
        )
    else:
        tx.status = "rejected"

    proof = (
        db.query(UpiPaymentProof)
        .filter(UpiPaymentProof.transaction_id == transaction_id)
        .first()
    )
    if proof:
        proof.reviewed_at = datetime.now(timezone.utc)
    db.commit()
    log_admin_action(
        db,
        admin_user,
        f"UPI_PAYMENT_{tx.status.upper()}",
        request=request,
        target_id=str(transaction_id),
    )
    return {"status": tx.status, "transaction_id": tx.id}


@router.get("/export-users.csv")
def export_users_csv(
    request: Request,
    admin_user: User = Depends(require_admin_user),
    db: Session = Depends(get_db),
):
    users = db.query(User).order_by(User.id.asc()).all()
    log_admin_action(db, admin_user, "EXPORT_USERS_CSV", request=request)

    def _csv_safe(val: object) -> str:
        s = "" if val is None else str(val)
        if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
            return "'" + s
        return s

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "id",
            "email",
            "canonical_email",
            "full_name",
            "plan_status",
            "is_banned",
            "compute_credits",
            "build_use_case",
            "credit_balance_usd",
            "created_at",
        ]
    )
    for u in users:
        writer.writerow(
            [
                u.id,
                _csv_safe(u.email),
                _csv_safe(u.canonical_email),
                _csv_safe(u.full_name),
                _csv_safe(u.plan_status),
                bool(u.is_banned),
                u.compute_credits,
                _csv_safe(u.build_use_case),
                round(u.credit_balance_usd, 4),
                u.created_at.isoformat() if u.created_at else "",
            ]
        )

    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="zerogpu-users.csv"'},
    )
