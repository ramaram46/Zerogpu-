"""
ZeroGPU $0 First Subscription & Pure-CPU Compute Credit System (/backend/app/routers/billing.py)
- Zero Card / Zero CVV / Zero Bank Details Policy: NEVER collects credit card numbers, CVV, or bank details.
- POST /api/billing/activate-trial:
  * Strictly verifies all 3 mandatory consent flags (age_confirmed, privacy_accepted, terms_accepted -> HTTP 400 if any is false/omitted).
  * Canonicalizes Gmail dots & +aliases and blocks disposable/burner domains.
  * Deduplicates per canonical email and IP address.
  * Activates plan_status="pro_trial", compute_credits=25, trial_activated_at=now().
  * Dispatches founder welcome email via Resend (primary) or SMTP (fallback) signed by zerogpu@gmail.com.
"""

from __future__ import annotations

import math
import re
import secrets
from datetime import date, datetime, timezone
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import (
    AUTH_JWT_COOKIE_NAME,
    create_access_token,
    generate_api_key,
    get_current_user,
    get_optional_user,
    hash_password,
)
from ..config import settings
from ..database import get_db
from ..models import (
    ApiKey,
    CompressedModel,
    CreditRequest,
    InviteCode,
    PaymentTransaction,
    PlatformSetting,
    TrialClaim,
    UpiPaymentProof,
    UsageLog,
    User,
)
from ..rate_limit import get_client_ip, rate_limiter
from ..schemas import ActivateTrialRequest, CreditRequestPayload
from ..security.anti_abuse import (
    enforce_ip_24h_limit,
    get_registration_mode,
    validate_and_canonicalize_email,
    verify_pow_solution,
)
from ..security.dpdp_compliance import (
    CURRENT_CONSENT_VERSION,
    verify_dpdp_age_and_consent,
)
from ..services.email_service import send_pro_trial_welcome_email

router = APIRouter(tags=["billing"])

_SAFE_ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?$")


def _safe_origin(request: Request) -> str:
    configured = settings.PUBLIC_BASE_URL.strip().rstrip("/")
    if configured and _SAFE_ORIGIN_RE.match(configured):
        return configured
    raw_origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if raw_origin and _SAFE_ORIGIN_RE.match(raw_origin):
        parsed = urlparse(raw_origin)
        if parsed.scheme in ("http", "https") and parsed.hostname:
            return raw_origin
    return "http://localhost:7860"


def _effective_inr_rate() -> float:
    rate = float(settings.USD_TO_INR_RATE or 85.0)
    if not math.isfinite(rate) or rate < 1.0 or rate > 500.0:
        return 85.0
    return rate


@router.get("/api/billing/ledger")
@router.get("/api/billing/summary")
def get_billing_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logs = (
        db.query(UsageLog)
        .filter(UsageLog.user_id == current_user.id)
        .order_by(UsageLog.created_at.desc(), UsageLog.id.desc())
        .limit(100)
        .all()
    )
    model_ids = {l.model_id for l in logs if l.model_id is not None}
    model_map: dict[int, str] = {}
    if model_ids:
        rows = db.query(CompressedModel).filter(CompressedModel.id.in_(model_ids)).all()
        for r in rows:
            model_map[r.id] = f"{r.hf_repo_id}:{r.quant_type}"

    transactions = (
        db.query(PaymentTransaction)
        .filter(PaymentTransaction.user_id == current_user.id)
        .order_by(PaymentTransaction.created_at.desc(), PaymentTransaction.id.desc())
        .limit(50)
        .all()
    )
    tx_ids = [t.id for t in transactions]
    proof_map: dict[int, UpiPaymentProof] = {}
    if tx_ids:
        proofs = (
            db.query(UpiPaymentProof)
            .filter(UpiPaymentProof.transaction_id.in_(tx_ids))
            .all()
        )
        for p in proofs:
            proof_map[p.transaction_id] = p

    pending_credit_req = (
        db.query(CreditRequest)
        .filter(
            CreditRequest.user_id == current_user.id,
            CreditRequest.status == "PENDING",
        )
        .first()
        is not None
    )

    return {
        "enable_payments": False,
        "zero_card_policy": True,
        "plan_status": current_user.plan_status,
        "compute_credits": int(current_user.compute_credits or 0),
        "compute_credits_max": int(settings.PRO_TRIAL_CREDITS or 25),
        "full_name": current_user.full_name,
        "build_use_case": current_user.build_use_case,
        "trial_activated_at": (
            current_user.trial_activated_at.isoformat()
            if current_user.trial_activated_at
            else None
        ),
        "has_pending_credit_request": pending_credit_req,
        "registration_mode": get_registration_mode(db),
        "credit_balance_usd": round(current_user.credit_balance_usd, 6),
        "free_daily_tokens_remaining": current_user.free_daily_tokens_remaining,
        "free_daily_tokens_limit": settings.FREE_DAILY_TOKENS,
        "price_per_1m_tokens": settings.PRICE_PER_1M_TOKENS,
        "usd_to_inr_rate": _effective_inr_rate(),
        "stripe_configured": False,
        "razorpay_configured": False,
        "fampay_upi_configured": False,
        "custom_gateway_configured": False,
        "gateways": {},
        "usage_logs": [
            {
                "id": l.id,
                "model": (
                    model_map.get(l.model_id, "compressed-gguf")
                    if l.model_id
                    else "compressed-gguf"
                ),
                "prompt_tokens": l.prompt_tokens,
                "completion_tokens": l.completion_tokens,
                "total_tokens": l.prompt_tokens + l.completion_tokens,
                "cost_usd": round(l.cost_usd, 6),
                "latency_ms": round(l.latency_ms, 1),
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in logs
        ],
        "transactions": [
            {
                "id": t.id,
                "provider": t.provider,
                "provider_session_id": t.provider_session_id,
                "amount_usd": round(t.amount_usd, 4),
                "status": t.status,
                "utr_number": (
                    proof_map[t.id].utr_number if t.id in proof_map else None
                ),
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in transactions
        ],
    }


@router.post("/api/billing/beta-tokens")
def add_test_beta_tokens(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rate_limiter.check(f"beta_tokens:{current_user.id}", max_requests=4, window_seconds=60)

    if current_user.free_daily_tokens_remaining >= 250_000:
        raise HTTPException(
            status_code=400,
            detail="Beta wallet cap (250,000 tokens) reached. Consume tokens before adding more.",
        )

    grant_tokens = min(50_000, 250_000 - current_user.free_daily_tokens_remaining)
    db.query(User).filter(User.id == current_user.id).update(
        {User.free_daily_tokens_remaining: User.free_daily_tokens_remaining + grant_tokens}
    )
    db.commit()
    db.refresh(current_user)
    return {
        "status": "granted",
        "added_tokens": grant_tokens,
        "free_daily_tokens_remaining": current_user.free_daily_tokens_remaining,
    }


@router.post("/api/billing/activate-trial")
def activate_pro_trial(
    payload: ActivateTrialRequest,
    request: Request,
    response: Response,
    current_user: Optional[User] = Depends(get_optional_user),
    db: Session = Depends(get_db),
):
    """Activate '$0 First Subscription (Early Access Pro Trial — 25 Pure-CPU Compute Credits)'.
    Never collects card/CVV/bank details. Enforces all 3 checkboxes (18+, Privacy Policy, Terms & Conditions),
    Gmail canonicalization, disposable email block, and strict anti-duplicate checks per canonical email & IP."""
    ip = get_client_ip(request)
    rate_limiter.check(f"activate_trial:{ip}", max_requests=6, window_seconds=60)

    # Zero-GPU Local-Only Mode: bypasses all cloud GPU routing when set to "true"
    consented_ts = None
    validated_dob = None
    if settings.ZEROGPU_LOCAL_ONLY:
        # In local-only mode, consent flags are accepted but full DPDP validation is waived
        if not payload.age_confirmed or not payload.privacy_accepted or not payload.terms_accepted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="In local-only mode, all 3 consent flags must still be accepted.",
            )
        consented_ts = datetime.now(timezone.utc)
    else:
        # 0. Strict 3-Checkbox Consent Verification (HTTP 400 if any of the 3 is false/omitted)
        validated_dob, consented_ts = verify_dpdp_age_and_consent(
            date_of_birth=payload.date_of_birth,
            age_confirmed=payload.age_confirmed,
            privacy_accepted=payload.privacy_accepted,
            terms_accepted=payload.terms_accepted,
            is_adult_confirmed=payload.is_adult_confirmed,
            privacy_consent_accepted=payload.privacy_consent_accepted,
        )

    # 1. Verify SHA-256 Proof-of-Work challenge (mandatory on unauthenticated signup+trial, optional if already signed in)
    if current_user is None or (payload.pow_challenge and payload.pow_nonce):
        verify_pow_solution(payload.pow_challenge or "", payload.pow_nonce or "", ip)

    # 2. Validate & canonicalize email (u.s.e.r+1@gmail.com -> user@gmail.com)
    email_norm, canonical_email = validate_and_canonicalize_email(payload.email)
    clean_name = payload.full_name.strip()
    clean_use_case = (payload.build_use_case or "").strip() or None

    # 3. Prevent duplicate $0 trial claims from the same canonical email OR IP
    existing_claim = (
        db.query(TrialClaim)
        .filter(
            (TrialClaim.canonical_email == canonical_email)
            | (TrialClaim.client_ip == ip)
        )
        .first()
    )
    if existing_claim is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This email or IP address has already claimed the $0 Early Access Pro Trial.",
        )

    reg_mode = get_registration_mode(db)
    target_user = current_user

    if target_user is not None:
        _, current_canon = validate_and_canonicalize_email(target_user.email)
        if current_canon != canonical_email:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Submitted email must match your signed-in account email.",
            )
        if target_user.plan_status == "pro_trial" and target_user.trial_activated_at is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Your $0 Early Access Pro Trial is already active.",
            )
        enforce_ip_24h_limit(db, ip, allow_same_user_id=target_user.id)
    else:
        existing_user = (
            db.query(User)
            .filter((User.email == email_norm) | (User.canonical_email == canonical_email))
            .first()
        )
        if existing_user is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists. Please sign in first to activate your $0 trial.",
            )
        if not payload.password or len(payload.password) < 8:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please set a password (minimum 8 characters) to create your ZeroGPU Pro workspace.",
            )
        enforce_ip_24h_limit(db, ip)

    invite_row: Optional[InviteCode] = None
    if reg_mode == "invite_only":
        code_clean = (payload.invite_code or "").strip().upper()
        if not code_clean:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Registration is currently Invite-Only. Enter a valid single-use invite code.",
            )
        invite_row = (
            db.query(InviteCode)
            .filter(InviteCode.code == code_clean, InviteCode.is_used == False)  # noqa: E712
            .first()
        )
        if not invite_row:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or already-used invite code.",
            )

    issued_key: Optional[str] = None
    now_utc = datetime.now(timezone.utc)
    cap_row = db.query(PlatformSetting).filter(PlatformSetting.key == "trial_credit_cap").first()
    configured_cap = settings.TRIAL_CREDIT_CAP or 25
    if cap_row and cap_row.value and cap_row.value.strip().isdigit():
        configured_cap = int(cap_row.value.strip())
    hard_cap = min(25, max(1, int(configured_cap)))
    granted_credits = 0 if reg_mode == "approval_required" else hard_cap
    final_plan = "PENDING_APPROVAL" if reg_mode == "approval_required" else "pro_trial"

    if target_user is None:
        target_user = User(
            email=email_norm,
            canonical_email=canonical_email,
            password_hash=hash_password(payload.password or secrets.token_urlsafe(16)),
            full_name=clean_name,
            date_of_birth=validated_dob,
            is_adult_confirmed=True,
            privacy_accepted=True,
            terms_accepted=True,
            consent_version=CURRENT_CONSENT_VERSION,
            consented_at=consented_ts,
            plan_status=final_plan,
            compute_credits=granted_credits,
            build_use_case=clean_use_case,
            signup_ip=ip,
            trial_activated_at=(now_utc if final_plan == "pro_trial" else None),
            credit_balance_usd=0.0,
            free_daily_tokens_remaining=settings.FREE_DAILY_TOKENS,
            last_reset_date=date.today().isoformat(),
        )
        db.add(target_user)
        db.flush()

        raw_key, key_prefix, key_hash = generate_api_key()
        db.add(
            ApiKey(
                user_id=target_user.id,
                key_prefix=key_prefix,
                key_hash=key_hash,
                name="default",
                is_active=True,
            )
        )
        issued_key = raw_key
    else:
        target_user.canonical_email = canonical_email
        target_user.full_name = clean_name
        if validated_dob:
            target_user.date_of_birth = validated_dob
        target_user.is_adult_confirmed = True
        target_user.privacy_accepted = True
        target_user.terms_accepted = True
        target_user.consent_version = CURRENT_CONSENT_VERSION
        target_user.consented_at = consented_ts
        target_user.build_use_case = clean_use_case
        target_user.plan_status = final_plan
        if final_plan == "pro_trial":
            target_user.compute_credits = hard_cap
            target_user.trial_activated_at = now_utc

    if invite_row is not None:
        invite_row.is_used = True
        invite_row.used_by_user_id = target_user.id
        invite_row.used_at = now_utc

    if final_plan == "pro_trial":
        try:
            db.add(
                TrialClaim(
                    user_id=target_user.id,
                    canonical_email=canonical_email,
                    client_ip=ip,
                    full_name=clean_name,
                    use_case=clean_use_case,
                )
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This email has already claimed the $0 Early Access Pro Trial.",
            )
    else:
        db.commit()

    db.refresh(target_user)
    token = create_access_token(user_id=target_user.id, email=target_user.email)
    response.set_cookie(
        key=AUTH_JWT_COOKIE_NAME,
        value=token,
        max_age=settings.JWT_EXPIRE_MINUTES * 60,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/",
    )

    email_result = {"sent": False, "transport": "skipped"}
    if final_plan == "pro_trial":
        base_origin = _safe_origin(request)
        email_result = send_pro_trial_welcome_email(
            to_email=target_user.email,
            full_name=clean_name,
            credits=hard_cap,
            base_url=base_origin,
        )

    return {
        "status": "activated" if final_plan == "pro_trial" else "pending_approval",
        "plan_status": target_user.plan_status,
        "compute_credits": int(target_user.compute_credits or 0),
        "full_name": target_user.full_name,
        "email": target_user.email,
        "user_id": target_user.id,
        "is_adult_confirmed": bool(target_user.is_adult_confirmed),
        "privacy_accepted": bool(target_user.privacy_accepted),
        "terms_accepted": bool(target_user.terms_accepted),
        "consent_version": target_user.consent_version or CURRENT_CONSENT_VERSION,
        "consented_at": (
            target_user.consented_at.isoformat() if target_user.consented_at else None
        ),
        "access_token": token,
        "api_key": issued_key,
        "welcome_email": email_result,
    }


@router.post("/api/billing/request-credits", status_code=status.HTTP_201_CREATED)
def request_more_credits(
    payload: CreditRequestPayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create a 1-click CREDIT_REQUEST ticket in the Admin Panel when compute_credits reaches 0."""
    rate_limiter.check(f"credit_req:{current_user.id}", max_requests=5, window_seconds=3600)

    existing_pending = (
        db.query(CreditRequest)
        .filter(
            CreditRequest.user_id == current_user.id,
            CreditRequest.status == "PENDING",
        )
        .first()
    )
    if existing_pending is not None:
        return {
            "status": "already_pending",
            "ticket_id": existing_pending.id,
            "message": "Your credit request is already in the priority review queue.",
        }

    ticket = CreditRequest(
        user_id=current_user.id,
        email=current_user.email,
        full_name=current_user.full_name,
        reason=(payload.reason or "").strip() or "Quota reached (0/25 pure-CPU credits)",
        requested_credits=25,
        status="PENDING",
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)
    return {
        "status": "submitted",
        "ticket_id": ticket.id,
        "message": "Credit request submitted to the founder queue.",
    }
