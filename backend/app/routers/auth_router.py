from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sys
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import (
    ADMIN_PIN_COOKIE_NAME,
    AUTH_JWT_COOKIE_NAME,
    bearer_scheme,
    check_ip_brute_force_lock,
    clear_failed_auth_attempts,
    create_access_token,
    extract_request_jwt,
    generate_api_key,
    get_current_user,
    hash_password,
    is_user_admin,
    normalize_admin_email_typo,
    record_failed_auth_attempt,
    revoke_jwt_token,
    verify_dummy_password,
    verify_password,
    write_admin_audit_log,
)
from ..config import settings
from ..database import get_db
from ..models import (
    ApiKey,
    CompressedModel,
    CreditRequest,
    InviteCode,
    PasswordResetToken,
    PaymentTransaction,
    TrialClaim,
    UpiPaymentProof,
    UsageLog,
    User,
)
from ..rate_limit import get_client_ip, rate_limiter
from ..schemas import (
    AuthResponse,
    ForgotPasswordRequest,
    LoginRequest,
    ResetPasswordRequest,
    SignupRequest,
)
from ..security.anti_abuse import (
    enforce_ip_24h_limit,
    get_registration_mode,
    issue_pow_challenge,
    validate_and_canonicalize_email,
    verify_pow_solution,
)
from ..security.dpdp_compliance import (
    CURRENT_CONSENT_VERSION,
    verify_dpdp_age_and_consent,
)
from ..services.compression_worker import job_broker
from ..services.cpu_swarm import get_online_swarm_summary
from ..services.email_service import send_password_reset_email
from ..services.inference_engine import model_cache
from ..services.storage_sync import delete_gguf_from_r2

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.benchmarker import get_cpu_profile  # noqa: E402

router = APIRouter(prefix="/api/auth", tags=["auth"])

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
OAUTH_STATE_TTL_SECONDS = 600

_oauth_state_lock = threading.Lock()
_used_oauth_nonces: dict[str, float] = {}


class CreateApiKeyRequest(BaseModel):
    name: str = Field(default="default", min_length=1, max_length=64)


def _set_jwt_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=AUTH_JWT_COOKIE_NAME,
        value=token,
        max_age=settings.JWT_EXPIRE_MINUTES * 60,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/",
    )


def _resolve_oauth_redirect_uri(request: Request) -> str:
    configured = settings.GOOGLE_REDIRECT_URI.strip()
    if configured:
        return configured
    pub = settings.PUBLIC_BASE_URL.strip().rstrip("/")
    if pub.startswith(("http://", "https://")):
        return f"{pub}/api/auth/google/callback"
    fwd_proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    fwd_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "127.0.0.1:7860").split(",")[0].strip()
    return f"{fwd_proto}://{fwd_host}/api/auth/google/callback"


def create_signed_oauth_state(
    *,
    age_confirmed: bool,
    privacy_accepted: bool,
    terms_accepted: bool,
) -> str:
    payload = {
        "n": secrets.token_hex(12),
        "exp": int(time.time()) + OAUTH_STATE_TTL_SECONDS,
        "age_confirmed": bool(age_confirmed),
        "privacy_accepted": bool(privacy_accepted),
        "terms_accepted": bool(terms_accepted),
    }
    raw_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw_bytes).decode("ascii").rstrip("=")
    sig = hmac.new(
        f"{settings.JWT_SECRET_KEY}:google-oauth-state".encode("utf-8"),
        b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{b64}.{sig}"


def verify_signed_oauth_state(state_token: str) -> dict:
    if not state_token or "." not in state_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or missing OAuth state parameter.",
        )
    b64, provided_sig = state_token.strip().rsplit(".", 1)
    expected_sig = hmac.new(
        f"{settings.JWT_SECRET_KEY}:google-oauth-state".encode("utf-8"),
        b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth state signature verification failed.",
        )

    pad = "=" * (-len(b64) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed OAuth state payload.",
        )

    now = time.time()
    if int(data.get("exp", 0)) < now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth login state expired. Please try again.",
        )

    if (
        data.get("age_confirmed") is not True
        or data.get("privacy_accepted") is not True
        or data.get("terms_accepted") is not True
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="18+ age confirmation, Privacy Policy acceptance, and Terms & Conditions acceptance are all required before Google sign-in.",
        )

    nonce = str(data.get("n") or "")
    if not nonce:
        raise HTTPException(status_code=400, detail="Missing OAuth state nonce.")

    with _oauth_state_lock:
        expired_keys = [k for k, exp_ts in _used_oauth_nonces.items() if exp_ts < now]
        for k in expired_keys:
            _used_oauth_nonces.pop(k, None)
        if nonce in _used_oauth_nonces:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="OAuth state token already consumed.",
            )
        _used_oauth_nonces[nonce] = now + OAUTH_STATE_TTL_SECONDS

    return data


@router.get("/challenge")
def get_pow_challenge(request: Request, db: Session = Depends(get_db)):
    ip = get_client_ip(request)
    rate_limiter.check(f"pow:{ip}", max_requests=30, window_seconds=60)
    data = issue_pow_challenge(ip)
    data["registration_mode"] = get_registration_mode(db)
    data["google_oauth_enabled"] = bool(
        settings.GOOGLE_CLIENT_ID.strip() and settings.GOOGLE_CLIENT_SECRET.strip()
    )
    return data


@router.get("/google/login")
def google_oauth_login(
    request: Request,
    age_confirmed: bool = Query(default=False),
    privacy_accepted: bool = Query(default=False),
    terms_accepted: bool = Query(default=False),
):
    """Initiate Google OAuth 2.0 flow after verifying 18+ confirmation, Privacy Policy, and Terms & Conditions acceptance."""
    ip = get_client_ip(request)
    check_ip_brute_force_lock(ip)
    rate_limiter.check(f"google_login:{ip}", max_requests=15, window_seconds=60)

    verify_dpdp_age_and_consent(
        age_confirmed=age_confirmed,
        privacy_accepted=privacy_accepted,
        terms_accepted=terms_accepted,
    )

    client_id = settings.GOOGLE_CLIENT_ID.strip()
    client_secret = settings.GOOGLE_CLIENT_SECRET.strip()
    if not client_id or not client_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Sign-In awaiting GOOGLE_CLIENT_ID in environment settings",
        )

    redirect_uri = _resolve_oauth_redirect_uri(request)
    state_token = create_signed_oauth_state(
        age_confirmed=True,
        privacy_accepted=True,
        terms_accepted=True,
    )
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state_token,
        "access_type": "online",
        "prompt": "select_account",
    }
    return RedirectResponse(
        url=f"{GOOGLE_AUTH_URL}?{urlencode(params)}",
        status_code=status.HTTP_302_FOUND,
    )


@router.get("/google/callback")
async def google_oauth_callback(
    request: Request,
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    """Complete Google OAuth2 code exchange via httpx, verify state & email_verified, set HttpOnly Secure SameSite=Strict JWT cookie, and redirect to /dashboard."""
    ip = get_client_ip(request)
    check_ip_brute_force_lock(ip)
    rate_limiter.check(f"google_cb:{ip}", max_requests=15, window_seconds=60)

    if error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Google OAuth authorization declined: {error}",
        )
    if not code or not state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing Google OAuth authorization code or state.",
        )

    # 1. Validate HMAC-signed state (including age_confirmed=True & privacy_accepted=True)
    verify_signed_oauth_state(state)

    client_id = settings.GOOGLE_CLIENT_ID.strip()
    client_secret = settings.GOOGLE_CLIENT_SECRET.strip()
    if not client_id or not client_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth credentials are not configured.",
        )

    redirect_uri = _resolve_oauth_redirect_uri(request)

    # 2. Exchange authorization code for access_token via httpx
    async with httpx.AsyncClient(timeout=15.0) as client:
        token_res = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            headers={"Accept": "application/json"},
        )
        if token_res.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to exchange Google OAuth authorization code.",
            )
        token_json = token_res.json()
        google_access_token = token_json.get("access_token")
        if not google_access_token:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Google OAuth response did not include an access token.",
            )

        userinfo_res = await client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {google_access_token}"},
        )
        if userinfo_res.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to retrieve verified profile from Google.",
            )
        profile = userinfo_res.json()

    if profile.get("email_verified") is not True:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google account email is not verified (email_verified must be true).",
        )

    raw_email = (profile.get("email") or "").strip().lower()
    email_norm, canonical_email = validate_and_canonicalize_email(raw_email)
    google_name = (profile.get("name") or "").strip()[:140] or None
    now_utc = datetime.now(timezone.utc)

    user = (
        db.query(User)
        .filter((User.email == email_norm) | (User.canonical_email == canonical_email))
        .first()
    )

    if user is not None:
        if getattr(user, "is_banned", False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This account has been suspended by an administrator.",
            )
        user.is_adult_confirmed = True
        user.privacy_accepted = True
        user.terms_accepted = True
        user.consent_version = CURRENT_CONSENT_VERSION
        if not user.consented_at:
            user.consented_at = now_utc
        if google_name and not user.full_name:
            user.full_name = google_name
        db.commit()
        db.refresh(user)
    else:
        reg_mode = get_registration_mode(db)
        if reg_mode == "invite_only":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Registration is currently Invite-Only. Sign up with a valid invite code first.",
            )
        enforce_ip_24h_limit(db, ip)
        initial_plan = "PENDING_APPROVAL" if reg_mode == "approval_required" else "free"
        user = User(
            email=email_norm,
            canonical_email=canonical_email,
            password_hash=hash_password(secrets.token_urlsafe(32)),
            full_name=google_name,
            is_adult_confirmed=True,
            privacy_accepted=True,
            terms_accepted=True,
            consent_version=CURRENT_CONSENT_VERSION,
            consented_at=now_utc,
            plan_status=initial_plan,
            compute_credits=0,
            signup_ip=ip,
            credit_balance_usd=0.0,
            free_daily_tokens_remaining=settings.FREE_DAILY_TOKENS,
            last_reset_date=date.today().isoformat(),
        )
        db.add(user)
        db.flush()
        _, key_prefix, key_hash = generate_api_key()
        db.add(
            ApiKey(
                user_id=user.id,
                key_prefix=key_prefix,
                key_hash=key_hash,
                name="default",
                is_active=True,
            )
        )
        db.commit()
        db.refresh(user)

    jwt_token = create_access_token(user_id=user.id, email=user.email)
    target_path = "/admin/" if is_user_admin(user, db) else "/dashboard/"
    redirect = RedirectResponse(url=target_path, status_code=status.HTTP_302_FOUND)
    _set_jwt_cookie(redirect, jwt_token)
    return redirect


@router.post("/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(
    payload: SignupRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    check_ip_brute_force_lock(ip)
    rate_limiter.check(f"signup:{ip}", max_requests=6, window_seconds=60)

    # 0. Strict 18+ & Privacy/Terms Consent Verification (HTTP 400 if any of the 3 is false/omitted)
    validated_dob, consented_ts = verify_dpdp_age_and_consent(
        date_of_birth=payload.date_of_birth,
        age_confirmed=payload.age_confirmed,
        privacy_accepted=payload.privacy_accepted,
        terms_accepted=payload.terms_accepted,
        is_adult_confirmed=payload.is_adult_confirmed,
        privacy_consent_accepted=payload.privacy_consent_accepted,
    )

    # 1. Verify Proof-of-Work challenge
    verify_pow_solution(payload.pow_challenge or "", payload.pow_nonce or "", ip)

    # 2. Validate trusted provider & canonicalize Gmail dots/+ aliases
    email_norm, canonical_email = validate_and_canonicalize_email(payload.email)

    existing = (
        db.query(User)
        .filter((User.email == email_norm) | (User.canonical_email == canonical_email))
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account for this email already exists (Gmail aliases/dots map to one account). Please sign in.",
        )

    # 3. Enforce max 1 new account per IP per 24 hours
    enforce_ip_24h_limit(db, ip)

    # 4. Registration mode handling (pro_trial_open | approval_required | invite_only)
    reg_mode = get_registration_mode(db)
    initial_plan = "free"
    initial_credits = 0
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
        initial_plan = "pro_trial"
        cap = min(25, max(1, int(settings.TRIAL_CREDIT_CAP or 25)))
        initial_credits = min(cap, max(1, int(invite_row.credits or cap)))
    elif reg_mode == "approval_required":
        initial_plan = "PENDING_APPROVAL"
        initial_credits = 0

    user = User(
        email=email_norm,
        canonical_email=canonical_email,
        password_hash=hash_password(payload.password),
        full_name=(payload.full_name or "").strip() or None,
        date_of_birth=validated_dob,
        is_adult_confirmed=True,
        privacy_accepted=True,
        terms_accepted=True,
        consent_version=CURRENT_CONSENT_VERSION,
        consented_at=consented_ts,
        plan_status=initial_plan,
        compute_credits=initial_credits,
        signup_ip=ip,
        trial_activated_at=(
            datetime.now(timezone.utc) if initial_plan == "pro_trial" else None
        ),
        credit_balance_usd=0.0,
        free_daily_tokens_remaining=settings.FREE_DAILY_TOKENS,
        last_reset_date=date.today().isoformat(),
    )
    db.add(user)
    db.flush()

    if invite_row is not None:
        invite_row.is_used = True
        invite_row.used_by_user_id = user.id
        invite_row.used_at = datetime.now(timezone.utc)

    raw_key, key_prefix, key_hash = generate_api_key()
    api_key_row = ApiKey(
        user_id=user.id,
        key_prefix=key_prefix,
        key_hash=key_hash,
        name="default",
        is_active=True,
    )
    db.add(api_key_row)
    db.commit()
    db.refresh(user)

    token = create_access_token(user_id=user.id, email=user.email)
    _set_jwt_cookie(response, token)
    return AuthResponse(
        access_token=token,
        api_key=raw_key,
        email=user.email,
        user_id=user.id,
        is_admin=is_user_admin(user, db),
        plan_status=user.plan_status,
        compute_credits=user.compute_credits,
        is_adult_confirmed=bool(user.is_adult_confirmed),
        privacy_accepted=bool(user.privacy_accepted),
        terms_accepted=bool(user.terms_accepted),
        consent_version=user.consent_version or CURRENT_CONSENT_VERSION,
        consented_at=user.consented_at.isoformat() if user.consented_at else None,
    )


@router.post("/login", response_model=AuthResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    check_ip_brute_force_lock(ip)
    rate_limiter.check(f"login:{ip}", max_requests=15, window_seconds=60)

    # Strict 18+ & Privacy/Terms Consent Verification (HTTP 400 if any of the 3 is false/omitted)
    validated_dob, consented_ts = verify_dpdp_age_and_consent(
        date_of_birth=payload.date_of_birth,
        age_confirmed=payload.age_confirmed,
        privacy_accepted=payload.privacy_accepted,
        terms_accepted=payload.terms_accepted,
        is_adult_confirmed=payload.is_adult_confirmed,
        privacy_consent_accepted=payload.privacy_consent_accepted,
    )

    email_norm = normalize_admin_email_typo(payload.email.strip().lower())
    user = db.query(User).filter(User.email == email_norm).first()
    if not user:
        try:
            _, canon = validate_and_canonicalize_email(email_norm)
            user = db.query(User).filter(User.canonical_email == canon).first()
        except HTTPException:
            user = None

    if not user:
        verify_dummy_password(payload.password)
        record_failed_auth_attempt(db, ip, actor_email=email_norm, kind="login")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if not verify_password(payload.password, user.password_hash):
        record_failed_auth_attempt(db, ip, actor_email=user.email, kind="login")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    if getattr(user, "is_banned", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been suspended by an administrator.",
        )

    clear_failed_auth_attempts(ip)

    if validated_dob:
        user.date_of_birth = validated_dob
    user.is_adult_confirmed = True
    user.privacy_accepted = True
    user.terms_accepted = True
    user.consent_version = CURRENT_CONSENT_VERSION
    user.consented_at = consented_ts

    active_key_count = (
        db.query(ApiKey)
        .filter(ApiKey.user_id == user.id, ApiKey.is_active == True)  # noqa: E712
        .count()
    )
    issued_key: Optional[str] = None
    if active_key_count == 0:
        raw_key, key_prefix, key_hash = generate_api_key()
        db.add(
            ApiKey(
                user_id=user.id,
                key_prefix=key_prefix,
                key_hash=key_hash,
                name="default",
                is_active=True,
            )
        )
        issued_key = raw_key

    db.commit()
    db.refresh(user)

    admin_flag = is_user_admin(user, db)
    if admin_flag:
        write_admin_audit_log(
            db,
            actor_email=user.email,
            action="ADMIN_PASSWORD_LOGIN",
            ip_address=ip,
            target_type="admin_session",
            target_id=str(user.id),
            details="Primary admin credentials verified; secondary 6-digit PIN required for /api/admin/*.",
        )

    token = create_access_token(user_id=user.id, email=user.email)
    _set_jwt_cookie(response, token)
    return AuthResponse(
        access_token=token,
        api_key=issued_key,
        email=user.email,
        user_id=user.id,
        is_admin=admin_flag,
        plan_status=user.plan_status,
        compute_credits=user.compute_credits,
        is_adult_confirmed=bool(user.is_adult_confirmed),
        privacy_accepted=bool(user.privacy_accepted),
        terms_accepted=bool(user.terms_accepted),
        consent_version=user.consent_version or CURRENT_CONSENT_VERSION,
        consented_at=user.consented_at.isoformat() if user.consented_at else None,
    )


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tok = extract_request_jwt(request, credentials)
    if tok:
        revoke_jwt_token(tok, db)
    response.delete_cookie(key=AUTH_JWT_COOKIE_NAME, path="/")
    response.delete_cookie(key=ADMIN_PIN_COOKIE_NAME, path="/")
    return {"status": "logged_out", "user_id": current_user.id}


@router.get("/me")
def get_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    keys = (
        db.query(ApiKey)
        .filter(ApiKey.user_id == current_user.id, ApiKey.is_active == True)  # noqa: E712
        .order_by(ApiKey.created_at.desc())
        .all()
    )
    pending_req = (
        db.query(CreditRequest)
        .filter(
            CreditRequest.user_id == current_user.id,
            CreditRequest.status == "PENDING",
        )
        .first()
        is not None
    )
    return {
        "id": current_user.id,
        "email": current_user.email,
        "full_name": current_user.full_name,
        "date_of_birth": current_user.date_of_birth,
        "is_adult_confirmed": bool(current_user.is_adult_confirmed),
        "privacy_accepted": bool(current_user.privacy_accepted),
        "terms_accepted": bool(current_user.terms_accepted),
        "consent_version": current_user.consent_version,
        "consented_at": (
            current_user.consented_at.isoformat()
            if current_user.consented_at
            else None
        ),
        "plan_status": current_user.plan_status,
        "compute_credits": int(current_user.compute_credits or 0),
        "compute_credits_max": int(settings.TRIAL_CREDIT_CAP or settings.PRO_TRIAL_CREDITS or 25),
        "build_use_case": current_user.build_use_case,
        "trial_activated_at": (
            current_user.trial_activated_at.isoformat()
            if current_user.trial_activated_at
            else None
        ),
        "has_pending_credit_request": pending_req,
        "registration_mode": get_registration_mode(db),
        "is_admin": is_user_admin(current_user, db),
        "credit_balance_usd": round(current_user.credit_balance_usd, 6),
        "free_daily_tokens_remaining": current_user.free_daily_tokens_remaining,
        "free_daily_tokens_limit": settings.FREE_DAILY_TOKENS,
        "price_per_1m_tokens": settings.PRICE_PER_1M_TOKENS,
        "enable_payments": settings.ENABLE_PAYMENTS,
        "cpu_profile": get_cpu_profile(),
        "swarm_summary": get_online_swarm_summary(db),
        "api_keys": [
            {
                "id": k.id,
                "name": k.name,
                "key_prefix": k.key_prefix,
                "is_active": k.is_active,
                "created_at": k.created_at.isoformat() if k.created_at else None,
            }
            for k in keys
        ],
    }


@router.get("/api-keys")
def list_api_keys(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    keys = (
        db.query(ApiKey)
        .filter(ApiKey.user_id == current_user.id, ApiKey.is_active == True)  # noqa: E712
        .order_by(ApiKey.created_at.desc())
        .all()
    )
    return {
        "api_keys": [
            {
                "id": k.id,
                "name": k.name,
                "key_prefix": k.key_prefix,
                "is_active": k.is_active,
                "created_at": k.created_at.isoformat() if k.created_at else None,
            }
            for k in keys
        ]
    }


@router.post("/api-keys", status_code=status.HTTP_201_CREATED)
def create_new_api_key(
    payload: CreateApiKeyRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    active_count = (
        db.query(ApiKey)
        .filter(ApiKey.user_id == current_user.id, ApiKey.is_active == True)  # noqa: E712
        .count()
    )
    if active_count >= 15:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Maximum 15 active API keys allowed per account. Revoke an unused key first.",
        )

    raw_key, key_prefix, key_hash = generate_api_key()
    row = ApiKey(
        user_id=current_user.id,
        key_prefix=key_prefix,
        key_hash=key_hash,
        name=payload.name.strip() or "default",
        is_active=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "name": row.name,
        "key_prefix": row.key_prefix,
        "api_key": raw_key,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.delete("/api-keys/{key_id}")
def revoke_api_key(
    key_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    row = (
        db.query(ApiKey)
        .filter(ApiKey.id == key_id, ApiKey.user_id == current_user.id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="API key not found")
    row.is_active = False
    db.commit()
    return {"status": "revoked", "id": key_id}


def _safe_reset_origin(request: Request) -> str:
    configured = settings.PUBLIC_BASE_URL.strip().rstrip("/")
    if configured.startswith(("http://", "https://")):
        return configured
    for hdr in ("origin", "referer"):
        val = (request.headers.get(hdr) or "").strip()
        if val:
            parsed = urlparse(val)
            if parsed.scheme in ("http", "https") and parsed.netloc:
                return f"{parsed.scheme}://{parsed.netloc}"
    return "http://localhost:7860"


@router.post("/forgot-password")
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    rate_limiter.check(f"forgot_pw:{ip}", max_requests=5, window_seconds=900)

    verify_pow_solution(payload.pow_challenge, payload.pow_nonce, ip)

    email_norm = normalize_admin_email_typo(payload.email.strip().lower())
    user = db.query(User).filter(User.email == email_norm).first()
    if not user:
        try:
            _, canon = validate_and_canonicalize_email(email_norm)
            user = db.query(User).filter(User.canonical_email == canon).first()
        except HTTPException:
            user = None

    generic_msg = (
        "If a ZeroGPU workspace matches that email, a 30-minute password reset link has been sent."
    )
    if not user:
        return {"status": "sent", "message": generic_msg}

    now_utc = datetime.now(timezone.utc)
    db.query(PasswordResetToken).filter(
        PasswordResetToken.user_id == user.id,
        PasswordResetToken.used_at.is_(None),
    ).update({PasswordResetToken.used_at: now_utc}, synchronize_session=False)

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    reset_row = PasswordResetToken(
        user_id=user.id,
        token_hash=token_hash,
        request_ip=ip,
        expires_at=now_utc + timedelta(minutes=30),
        used_at=None,
    )
    db.add(reset_row)
    db.commit()

    origin = _safe_reset_origin(request)
    reset_url = f"{origin}/auth/reset-password/?token={raw_token}"
    send_password_reset_email(
        to_email=user.email,
        full_name=user.full_name,
        reset_url=reset_url,
    )
    return {"status": "sent", "message": generic_msg}


@router.post("/reset-password")
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    rate_limiter.check(f"reset_pw:{ip}", max_requests=8, window_seconds=900)

    clean_token = payload.token.strip()
    token_hash = hashlib.sha256(clean_token.encode("utf-8")).hexdigest()
    reset_row = (
        db.query(PasswordResetToken)
        .filter(PasswordResetToken.token_hash == token_hash)
        .first()
    )
    if not reset_row or reset_row.used_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or already-used password reset link. Please request a fresh link.",
        )

    exp_dt = reset_row.expires_at
    if exp_dt.tzinfo is None:
        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
    now_utc = datetime.now(timezone.utc)
    if exp_dt < now_utc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset link has expired (30-minute limit). Please request a new link.",
        )

    user = db.query(User).filter(User.id == reset_row.user_id).first()
    if not user:
        raise HTTPException(status_code=400, detail="Invalid password reset token.")

    user.password_hash = hash_password(payload.new_password)
    reset_row.used_at = now_utc
    db.commit()
    return {
        "status": "password_updated",
        "message": "Your workspace password has been updated. You can now sign in.",
    }


@router.delete("/account")
def delete_my_account_and_all_data(
    request: Request,
    response: Response,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """DPDP Right to Erasure & Global Privacy One-Click Account Wipe:
    Permanently deletes the user's profile, API keys, quantized GGUF models (local NVMe + R2 + RAM cache),
    usage logs, credit requests, trial claims, payment records, and reset tokens."""
    uid = current_user.id
    email_snapshot = current_user.email

    user_models = (
        db.query(CompressedModel)
        .filter(CompressedModel.user_id == uid)
        .all()
    )
    model_ids = [m.id for m in user_models]
    for m in user_models:
        if m.file_path:
            model_cache.evict(m.file_path)
            delete_gguf_from_r2(m.file_path, uid)
            try:
                Path(m.file_path).unlink(missing_ok=True)
            except Exception:
                pass
        job_broker.reset(m.id)

    tok = extract_request_jwt(request, credentials)
    if tok:
        revoke_jwt_token(tok, db)
    response.delete_cookie(key=AUTH_JWT_COOKIE_NAME, path="/")
    response.delete_cookie(key=ADMIN_PIN_COOKIE_NAME, path="/")

    if model_ids:
        db.query(UsageLog).filter(UsageLog.model_id.in_(model_ids)).delete(
            synchronize_session=False
        )
    db.query(UsageLog).filter(UsageLog.user_id == uid).delete(
        synchronize_session=False
    )
    db.query(UpiPaymentProof).filter(UpiPaymentProof.user_id == uid).delete(
        synchronize_session=False
    )
    db.query(PaymentTransaction).filter(PaymentTransaction.user_id == uid).delete(
        synchronize_session=False
    )
    db.query(PasswordResetToken).filter(PasswordResetToken.user_id == uid).delete(
        synchronize_session=False
    )
    db.query(CreditRequest).filter(CreditRequest.user_id == uid).delete(
        synchronize_session=False
    )
    db.query(TrialClaim).filter(TrialClaim.user_id == uid).delete(
        synchronize_session=False
    )
    db.query(InviteCode).filter(InviteCode.used_by_user_id == uid).update(
        {InviteCode.used_by_user_id: None}, synchronize_session=False
    )
    db.query(ApiKey).filter(ApiKey.user_id == uid).delete(
        synchronize_session=False
    )
    db.query(CompressedModel).filter(CompressedModel.user_id == uid).delete(
        synchronize_session=False
    )
    db.query(User).filter(User.id == uid).delete(synchronize_session=False)
    db.commit()

    return {
        "status": "erased",
        "deleted_user_id": uid,
        "deleted_email": email_snapshot,
        "message": "Your ZeroGPU account, profile, API keys, quantized models, and usage logs have been permanently deleted.",
    }
