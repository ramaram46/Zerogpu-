import hashlib
import hmac
import secrets
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import bcrypt
from fastapi import Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from .config import settings
from .database import SessionLocal, get_db
from .models import AdminAuditLog, ApiKey, RevokedToken, User

bearer_scheme = HTTPBearer(auto_error=False)

AUTH_JWT_COOKIE_NAME = "zg_auth_token"
ADMIN_PIN_COOKIE_NAME = "zg_admin_pin"
ADMIN_PIN_TTL_SECONDS = 7200  # 2 hours

BRUTE_FORCE_MAX_FAILURES = 5
BRUTE_FORCE_LOCKOUT_SECONDS = 1800  # 30 minutes

_revoked_lock = threading.Lock()
_revoked_tokens: set[str] = set()

_bf_lock = threading.Lock()
_bf_failures: dict[str, list[float]] = {}
_bf_locked_until: dict[str, float] = {}

_DUMMY_BCRYPT_HASH = bcrypt.hashpw(
    b"zerogpu-dummy-timing-guard", bcrypt.gensalt(rounds=12)
).decode("utf-8")


def write_admin_audit_log(
    db: Optional[Session],
    *,
    actor_email: str,
    action: str,
    ip_address: Optional[str] = None,
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    details: Optional[str] = None,
) -> None:
    """Append an immutable entry to AdminAuditLogs (`admin_audit_logs`)."""
    own_db = db is None
    sess = db or SessionLocal()
    try:
        entry = AdminAuditLog(
            actor_email=(actor_email or "unknown")[:255],
            action=action[:80],
            target_type=(target_type[:64] if target_type else None),
            target_id=(str(target_id)[:120] if target_id is not None else None),
            ip_address=(ip_address[:64] if ip_address else None),
            details=details,
        )
        sess.add(entry)
        sess.commit()
    except Exception:
        sess.rollback()
    finally:
        if own_db:
            sess.close()


def check_ip_brute_force_lock(client_ip: str) -> None:
    """Reject requests from IPs locked for 30 minutes after 5 failed login/PIN attempts."""
    now = time.time()
    with _bf_lock:
        locked_until = _bf_locked_until.get(client_ip, 0.0)
        if locked_until > now:
            remaining_min = max(1, int((locked_until - now + 59) // 60))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many failed authentication attempts. IP locked for {remaining_min} minute(s).",
            )
        if locked_until:
            _bf_locked_until.pop(client_ip, None)


def record_failed_auth_attempt(
    db: Optional[Session],
    client_ip: str,
    *,
    actor_email: str,
    kind: str = "login",
) -> None:
    """Record a failed login or ADMIN_PIN attempt; lock IP for 30 minutes at 5 failures and log to AdminAuditLogs."""
    now = time.time()
    cutoff = now - BRUTE_FORCE_LOCKOUT_SECONDS
    locked_triggered = False

    with _bf_lock:
        hist = [t for t in _bf_failures.get(client_ip, []) if t >= cutoff]
        hist.append(now)
        if len(hist) >= BRUTE_FORCE_MAX_FAILURES:
            _bf_locked_until[client_ip] = now + BRUTE_FORCE_LOCKOUT_SECONDS
            _bf_failures.pop(client_ip, None)
            locked_triggered = True
        else:
            _bf_failures[client_ip] = hist

    action_name = (
        f"FAILED_{kind.upper()}_IP_LOCKED_30M"
        if locked_triggered
        else f"FAILED_{kind.upper()}_ATTEMPT"
    )
    write_admin_audit_log(
        db,
        actor_email=actor_email or "anonymous",
        action=action_name,
        ip_address=client_ip,
        target_type="auth",
        details=f"Failed {kind} attempt from {client_ip}"
        + (" (30-minute IP lockout activated)" if locked_triggered else ""),
    )


def clear_failed_auth_attempts(client_ip: str) -> None:
    with _bf_lock:
        _bf_failures.pop(client_ip, None)
        _bf_locked_until.pop(client_ip, None)


def revoke_jwt_token(token: str, db: Optional[Session] = None) -> None:
    digest = hashlib.sha256(token.strip().encode("utf-8")).hexdigest()
    with _revoked_lock:
        if len(_revoked_tokens) > 5000:
            _revoked_tokens.clear()
        _revoked_tokens.add(digest)

    own_db = db is None
    sess = db or SessionLocal()
    try:
        if not sess.query(RevokedToken).filter(RevokedToken.token_hash == digest).first():
            sess.add(RevokedToken(token_hash=digest))
            sess.commit()
    except Exception:
        sess.rollback()
    finally:
        if own_db:
            sess.close()


def is_jwt_revoked(token: str, db: Optional[Session] = None) -> bool:
    digest = hashlib.sha256(token.strip().encode("utf-8")).hexdigest()
    with _revoked_lock:
        if digest in _revoked_tokens:
            return True
    if db is not None:
        exists = db.query(RevokedToken).filter(RevokedToken.token_hash == digest).first()
        if exists:
            with _revoked_lock:
                _revoked_tokens.add(digest)
            return True
    return False


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def verify_dummy_password(plain: str) -> None:
    """Run constant-time bcrypt check when user is missing to prevent email timing enumeration."""
    try:
        bcrypt.checkpw(plain.encode("utf-8"), _DUMMY_BCRYPT_HASH.encode("utf-8"))
    except Exception:
        pass


def create_access_token(user_id: int, email: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.JWT_EXPIRE_MINUTES)
    payload = {
        "sub": str(user_id),
        "email": email,
        "jti": secrets.token_hex(8),
        "exp": expire,
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def generate_api_key() -> tuple[str, str, str]:
    raw = "zg_live_" + secrets.token_urlsafe(28)
    prefix = raw[:14]
    hashed = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return raw, prefix, hashed


def hash_api_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def reset_daily_quota(user: User, db: Session) -> None:
    today = date.today().isoformat()
    if user.last_reset_date != today:
        user.free_daily_tokens_remaining = max(
            user.free_daily_tokens_remaining, settings.FREE_DAILY_TOKENS
        )
        user.last_reset_date = today
        db.commit()
        db.refresh(user)


def _decode_jwt_user(token: str, db: Session) -> User:
    if is_jwt_revoked(token, db):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been logged out. Please sign in again.",
        )
    try:
        payload = jwt.decode(
            token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
        user_id = int(payload.get("sub"))
    except (JWTError, ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
        )
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found",
        )
    if getattr(user, "is_banned", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been suspended by an administrator.",
        )
    reset_daily_quota(user, db)
    return user


def extract_request_jwt(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = None,
    token_query: Optional[str] = None,
) -> Optional[str]:
    if credentials and credentials.credentials:
        return credentials.credentials.strip()
    cookie_tok = request.cookies.get(AUTH_JWT_COOKIE_NAME)
    if cookie_tok and cookie_tok.strip():
        return cookie_tok.strip()
    if token_query and token_query.strip():
        return token_query.strip()
    return None


def get_optional_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> Optional[User]:
    tok = extract_request_jwt(request, credentials)
    if not tok:
        return None
    try:
        return _decode_jwt_user(tok, db)
    except HTTPException:
        return None


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    token_query: Optional[str] = Query(default=None, alias="token"),
    db: Session = Depends(get_db),
) -> User:
    """Authenticate via Authorization: Bearer <jwt>, HttpOnly cookie (`zg_auth_token`), or ?token=<jwt> (SSE)."""
    token = extract_request_jwt(request, credentials, token_query)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authorization header",
        )
    return _decode_jwt_user(token, db)


def get_user_by_api_key(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Authenticate OpenAI-compatible /v1/* endpoints via SHA-256 zg_live_... key (or active console JWT/cookie)."""
    raw: Optional[str] = None
    if credentials and credentials.credentials:
        raw = credentials.credentials.strip()
    else:
        cookie_tok = request.cookies.get(AUTH_JWT_COOKIE_NAME)
        if cookie_tok and cookie_tok.strip():
            raw = cookie_tok.strip()

    if not raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error": {
                    "message": "Missing Authorization: Bearer zg_live_... header",
                    "type": "invalid_request_error",
                }
            },
        )
    if not raw.startswith("zg_live_"):
        try:
            return _decode_jwt_user(raw, db)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_403_FORBIDDEN:
                raise
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error": {
                        "message": "Invalid API key format. Expected zg_live_...",
                        "type": "invalid_api_key",
                    }
                },
            )
    hashed = hash_api_key(raw)
    key = (
        db.query(ApiKey)
        .filter(ApiKey.key_hash == hashed, ApiKey.is_active == True)  # noqa: E712
        .first()
    )
    if not key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error": {
                    "message": "Invalid or revoked ZeroGPU API key",
                    "type": "invalid_api_key",
                }
            },
        )
    user = db.query(User).filter(User.id == key.user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found"
        )
    if getattr(user, "is_banned", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been suspended by an administrator.",
        )
    reset_daily_quota(user, db)
    return user


def normalize_admin_email_typo(email: str) -> str:
    return (email or "").strip().lower()


def is_user_admin(user: User, db: Optional[Session] = None) -> bool:
    """Env-locked admin identity: strictly matches ADMIN_EMAIL via constant-time compare."""
    configured = normalize_admin_email_typo(settings.ADMIN_EMAIL)
    if not configured:
        return False
    candidate = normalize_admin_email_typo(user.email)
    return hmac.compare_digest(candidate, configured)


def create_admin_pin_cookie_token(user_id: int) -> str:
    """Create 2-hour HMAC-SHA256 signed secondary PIN session token."""
    exp = int(time.time()) + ADMIN_PIN_TTL_SECONDS
    nonce = secrets.token_hex(8)
    payload = f"{user_id}.{exp}.{nonce}"
    key = hashlib.sha256(
        f"{settings.JWT_SECRET_KEY}:admin-pin:{settings.ADMIN_PIN}".encode("utf-8")
    ).digest()
    sig = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_admin_pin_cookie_token(cookie_val: Optional[str], user_id: int) -> bool:
    if not cookie_val:
        return False
    parts = cookie_val.strip().split(".")
    if len(parts) != 4:
        return False
    uid_str, exp_str, nonce, provided_sig = parts
    try:
        uid = int(uid_str)
        exp = int(exp_str)
    except ValueError:
        return False
    if uid != user_id or exp < int(time.time()):
        return False

    payload = f"{uid}.{exp}.{nonce}"
    key = hashlib.sha256(
        f"{settings.JWT_SECRET_KEY}:admin-pin:{settings.ADMIN_PIN}".encode("utf-8")
    ).digest()
    expected_sig = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided_sig, expected_sig)


def require_stealth_admin_identity(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Stealth 404 Protection: return HTTP 404 Not Found to ANY unauthenticated or non-ADMIN_EMAIL request."""
    tok = extract_request_jwt(request, credentials)
    if not tok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    try:
        user = _decode_jwt_user(tok, db)
    except HTTPException:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")

    if not is_user_admin(user, db):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    return user


def require_admin_user(
    request: Request,
    admin_user: User = Depends(require_stealth_admin_identity),
) -> User:
    """4-Layer Zero-Trust Admin Dependency:
    1. Valid non-revoked JWT (Bearer or HttpOnly cookie)
    2. Constant-time match against env-locked ADMIN_EMAIL (else Stealth HTTP 404)
    3. Secondary 6-digit ADMIN_PIN verified into 2-hour HttpOnly, Secure, SameSite=Strict cookie
    """
    if settings.REQUIRE_ADMIN_PIN:
        pin_cookie = request.cookies.get(ADMIN_PIN_COOKIE_NAME)
        if not verify_admin_pin_cookie_token(pin_cookie, admin_user.id):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="ADMIN_PIN_REQUIRED",
            )
    return admin_user
