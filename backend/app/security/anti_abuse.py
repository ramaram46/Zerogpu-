"""
ZeroGPU Anti-Fake-Account & Anti-Bot Shield (/backend/app/security/anti_abuse.py)
1. Trusted Email Whitelist, Disposable Email Blocklist & Gmail Dot/+ Canonicalization
2. 24-Hour Per-IP Account & Trial Cap
3. Client SHA-256 Proof-of-Work Challenge (GET /api/auth/challenge)
4. Live Registration Mode Helper (pro_trial_open | approval_required | invite_only)
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from ..config import settings
from ..models import PlatformSetting, TrialClaim, User

TRUSTED_CONSUMER_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "yahoo.com",
    "icloud.com",
    "proton.me",
    "protonmail.com",
}

DISPOSABLE_EMAIL_DOMAINS = {
    "10minutemail.com",
    "10minutemail.net",
    "10minutemail.org",
    "20minutemail.com",
    "33mail.com",
    "anonaddy.com",
    "burnermail.io",
    "cock.li",
    "discard.email",
    "discardmail.com",
    "dispostable.com",
    "dropmail.me",
    "emailondeck.com",
    "fakeinbox.com",
    "fakemail.net",
    "fakemailgenerator.com",
    "getairmail.com",
    "getnada.com",
    "grr.la",
    "guerrillamail.biz",
    "guerrillamail.com",
    "guerrillamail.de",
    "guerrillamail.info",
    "guerrillamail.net",
    "guerrillamail.org",
    "guerrillamailblock.com",
    "harakirimail.com",
    "inboxbear.com",
    "incognitomail.org",
    "jetable.org",
    "kasmail.com",
    "mail-temp.com",
    "mailcatch.com",
    "maildrop.cc",
    "mailexpire.com",
    "mailforspam.com",
    "mailinator.com",
    "mailinator.net",
    "mailnesia.com",
    "mailnull.com",
    "mailsac.com",
    "meltmail.com",
    "mintemail.com",
    "mohmal.com",
    "moakt.com",
    "mt2015.com",
    "mytemp.email",
    "nada.email",
    "Pokemail.net".lower(),
    "sharklasers.com",
    "spam4.me",
    "spambox.us",
    "spamgourmet.com",
    "temp-mail.io",
    "temp-mail.org",
    "tempail.com",
    "tempinbox.com",
    "tempmail.com",
    "tempmail.dev",
    "tempmail.net",
    "tempmail.org",
    "tempmail.plus",
    "tempmailaddress.com",
    "tempmailo.com",
    "tempr.email",
    "throwaway.email",
    "throwawaymail.com",
    "tmpeml.com",
    "tmpmail.net",
    "tmpmail.org",
    "trashmail.com",
    "trashmail.me",
    "trashmail.net",
    "wegwerfmail.de",
    "yopmail.com",
    "yopmail.fr",
    "yopmail.net",
}

_DISPOSABLE_KEYWORDS = (
    "tempmail",
    "temp-mail",
    "10minutemail",
    "throwaway",
    "mailinator",
    "guerrillamail",
    "yopmail",
    "trashmail",
    "fakeinbox",
    "burnermail",
    "dispostable",
)

_UNTRUSTED_FREE_CONSUMER_DOMAINS = {
    "aol.com",
    "mail.ru",
    "yandex.ru",
    "yandex.com",
    "gmx.com",
    "gmx.de",
    "zoho.com",
    "tutanota.com",
    "tuta.io",
    "fastmail.com",
}

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}$")

# Single-use Proof-of-Work replay tracker
_POW_DIFFICULTY = 4
_POW_TTL_SECONDS = 300
_pow_lock = threading.Lock()
_used_pow_nonces: dict[str, float] = {}


def is_disposable_domain(domain: str) -> bool:
    d = domain.strip().lower().rstrip(".")
    if d in DISPOSABLE_EMAIL_DOMAINS:
        return True
    parts = d.split(".")
    if len(parts) >= 2:
        root_two = ".".join(parts[-2:])
        if root_two in DISPOSABLE_EMAIL_DOMAINS:
            return True
    for kw in _DISPOSABLE_KEYWORDS:
        if kw in d:
            return True
    return False


def validate_and_canonicalize_email(raw_email: str) -> tuple[str, str]:
    """Validate email against disposable/untrusted rules and return (normalized_email, canonical_email).
    Canonicalizes Gmail/Googlemail dots & +aliases so 1 Gmail = 1 account forever."""
    cleaned = (raw_email or "").strip().lower()
    if not cleaned or len(cleaned) > 254 or not _EMAIL_RE.match(cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid email address.",
        )

    local_part, domain = cleaned.rsplit("@", 1)
    if not local_part or local_part.startswith(".") or local_part.endswith(".") or ".." in local_part:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid email local address format.",
        )

    if is_disposable_domain(domain):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Disposable or temporary email addresses are not permitted. Use a verified provider (Gmail, Outlook, iCloud, Proton) or company domain.",
        )

    if domain in _UNTRUSTED_FREE_CONSUMER_DOMAINS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Consumer signups require a verified major provider (Gmail, Outlook/Hotmail/Live, Yahoo, iCloud, Proton) or a custom organization domain.",
        )

    # Validate custom company domain structure when not in trusted consumer list
    if domain not in TRUSTED_CONSUMER_DOMAINS:
        labels = domain.split(".")
        tld = labels[-1]
        if len(labels) < 2 or len(tld) < 2 or not tld.isalpha() or tld in {"test", "invalid", "localhost", "example"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please use a verified email provider or valid custom organization domain.",
            )

    # Canonicalization: strip +tag everywhere, and strip all dots on Gmail/Googlemail
    base_local = local_part.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        base_local = base_local.replace(".", "")
        canonical_domain = "gmail.com"
    else:
        canonical_domain = domain

    if not base_local:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid email alias.",
        )

    canonical = f"{base_local}@{canonical_domain}"
    return cleaned, canonical


def issue_pow_challenge(client_ip: str) -> dict:
    """Issue an HMAC-signed SHA-256 Proof-of-Work challenge (4 leading hex zeros)."""
    ts = int(time.time())
    nonce_id = secrets.token_hex(12)
    payload = f"{ts}.{nonce_id}.{client_ip}"
    sig = hmac.new(
        settings.JWT_SECRET_KEY.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:32]
    token = f"{ts}.{nonce_id}.{sig}"
    return {
        "challenge": token,
        "difficulty": _POW_DIFFICULTY,
        "algorithm": "SHA-256",
        "expires_in": _POW_TTL_SECONDS,
    }


def verify_pow_solution(challenge: str, solution_nonce: str, client_ip: str) -> None:
    """Verify HMAC authenticity, 5-minute freshness, single-use nonce, and leading-zero SHA-256 work."""
    if not challenge or not solution_nonce:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing anti-bot Proof-of-Work verification. Please retry from the web interface.",
        )

    parts = challenge.strip().split(".")
    if len(parts) != 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed Proof-of-Work challenge token.",
        )

    ts_str, nonce_id, provided_sig = parts
    try:
        ts = int(ts_str)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Proof-of-Work timestamp.",
        )

    now = time.time()
    if abs(now - ts) > _POW_TTL_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Proof-of-Work challenge expired. Please submit again.",
        )

    expected_payload = f"{ts}.{nonce_id}.{client_ip}"
    expected_sig = hmac.new(
        settings.JWT_SECRET_KEY.encode("utf-8"),
        expected_payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:32]

    if not hmac.compare_digest(provided_sig, expected_sig):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Proof-of-Work signature mismatch.",
        )

    digest = hashlib.sha256(f"{challenge}:{solution_nonce}".encode("utf-8")).hexdigest()
    target_prefix = "0" * _POW_DIFFICULTY
    if not digest.startswith(target_prefix):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Proof-of-Work solution.",
        )

    with _pow_lock:
        # Evict expired nonces
        expired = [k for k, exp in _used_pow_nonces.items() if exp < now]
        for k in expired:
            _used_pow_nonces.pop(k, None)
        if nonce_id in _used_pow_nonces:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Proof-of-Work challenge already consumed.",
            )
        _used_pow_nonces[nonce_id] = now + _POW_TTL_SECONDS


def enforce_ip_24h_limit(
    db: Session,
    client_ip: str,
    *,
    allow_same_user_id: Optional[int] = None,
) -> None:
    """Enforce strictly max 1 new account / $0 trial activation per IP address every 24 hours."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)

    user_q = db.query(User).filter(
        User.signup_ip == client_ip,
        User.created_at >= cutoff,
    )
    if allow_same_user_id is not None:
        user_q = user_q.filter(User.id != allow_same_user_id)
    if user_q.first() is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Limit reached: Maximum 1 new account or $0 trial activation per IP address every 24 hours.",
        )

    claim_q = db.query(TrialClaim).filter(
        TrialClaim.client_ip == client_ip,
        TrialClaim.claimed_at >= cutoff,
    )
    if allow_same_user_id is not None:
        claim_q = claim_q.filter(TrialClaim.user_id != allow_same_user_id)
    if claim_q.first() is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Limit reached: Maximum 1 $0 Pro Trial activation per IP address every 24 hours.",
        )


def get_registration_mode(db: Session) -> str:
    """Return active registration mode: pro_trial_open (default), approval_required, or invite_only."""
    row = (
        db.query(PlatformSetting)
        .filter(PlatformSetting.key == "registration_mode")
        .first()
    )
    if row and row.value in ("pro_trial_open", "approval_required", "invite_only"):
        return row.value
    return "pro_trial_open"
