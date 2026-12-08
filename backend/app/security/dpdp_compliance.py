"""
Strict 3-Checkbox 18+ DPDP, Privacy Policy & Terms Consent Enforcement
(/backend/app/security/dpdp_compliance.py)
- Requires ALL THREE checkboxes to be explicitly true on signup, login, Google OAuth, and trial activation:
    1. age_confirmed=True ("I confirm I am 18 years of age or older.")
    2. privacy_accepted=True ("I have read and accept the Privacy Policy (/privacy).")
    3. terms_accepted=True ("I have read and accept the Terms & Conditions (/terms).")
- Rejects with HTTP 400 Bad Request if ANY of the 3 is False or omitted.
- Stores is_adult_confirmed=True, privacy_accepted=True, terms_accepted=True,
  consent_version="v1.0", and consented_at=current_timestamp on User.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException, status

CURRENT_CONSENT_VERSION = "v1.0"
UNDERAGE_ERROR_MESSAGE = (
    "You must confirm that you are 18 years of age or older (age_confirmed=true)."
)
PRIVACY_REQUIRED_MESSAGE = (
    "You must read and accept the Privacy Policy (privacy_accepted=true)."
)
TERMS_REQUIRED_MESSAGE = (
    "You must read and accept the Terms & Conditions (terms_accepted=true)."
)

_IST_OFFSET = timezone(timedelta(hours=5, minutes=30))


def current_ist_date() -> date:
    return datetime.now(_IST_OFFSET).date()


def calculate_age_years(dob: date, today: Optional[date] = None) -> int:
    ref = today or current_ist_date()
    return ref.year - dob.year - ((ref.month, ref.day) < (dob.month, dob.day))


def resolve_consent_flags(
    *,
    age_confirmed: Optional[bool] = None,
    privacy_accepted: Optional[bool] = None,
    terms_accepted: Optional[bool] = None,
    is_adult_confirmed: Optional[bool] = None,
    privacy_consent_accepted: Optional[bool] = None,
) -> tuple[bool, bool, bool]:
    age_ok = (
        age_confirmed is True
        if age_confirmed is not None
        else (is_adult_confirmed is True)
    )
    priv_ok = (
        privacy_accepted is True
        if privacy_accepted is not None
        else (privacy_consent_accepted is True)
    )
    terms_ok = terms_accepted is True
    return age_ok, priv_ok, terms_ok


def verify_dpdp_age_and_consent(
    *,
    date_of_birth: Optional[str] = None,
    age_confirmed: Optional[bool] = None,
    privacy_accepted: Optional[bool] = None,
    terms_accepted: Optional[bool] = None,
    is_adult_confirmed: Optional[bool] = None,
    privacy_consent_accepted: Optional[bool] = None,
) -> tuple[Optional[str], datetime]:
    """
    Strictly require ALL THREE consent flags:
      - age_confirmed=True
      - privacy_accepted=True
      - terms_accepted=True
    Raises HTTP 400 Bad Request if ANY of the three is False or omitted.
    Also rejects <18 if date_of_birth is supplied.
    """
    age_ok, priv_ok, terms_ok = resolve_consent_flags(
        age_confirmed=age_confirmed,
        privacy_accepted=privacy_accepted,
        terms_accepted=terms_accepted,
        is_adult_confirmed=is_adult_confirmed,
        privacy_consent_accepted=privacy_consent_accepted,
    )
    if not age_ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=UNDERAGE_ERROR_MESSAGE,
        )
    if not priv_ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=PRIVACY_REQUIRED_MESSAGE,
        )
    if not terms_ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=TERMS_REQUIRED_MESSAGE,
        )

    raw_dob = (date_of_birth or "").strip()
    now_utc = datetime.now(timezone.utc)
    if not raw_dob:
        return None, now_utc

    try:
        parsed_dob = date.fromisoformat(raw_dob)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid date format (expected YYYY-MM-DD).",
        )

    today = current_ist_date()
    if parsed_dob > today or parsed_dob.year < 1900:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid date of birth.",
        )

    if calculate_age_years(parsed_dob, today) < 18:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=UNDERAGE_ERROR_MESSAGE,
        )

    return parsed_dob.isoformat(), now_utc
