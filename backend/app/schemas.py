import math
from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, EmailStr, Field, field_validator


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    full_name: Optional[str] = Field(default=None, max_length=120)
    date_of_birth: Optional[str] = Field(default=None, max_length=16)
    age_confirmed: Optional[bool] = None
    privacy_accepted: Optional[bool] = None
    terms_accepted: Optional[bool] = None
    is_adult_confirmed: Optional[bool] = None
    privacy_consent_accepted: Optional[bool] = None
    invite_code: Optional[str] = Field(default=None, max_length=48)
    pow_challenge: Optional[str] = Field(default=None, max_length=256)
    pow_nonce: Optional[str] = Field(default=None, max_length=64)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)
    date_of_birth: Optional[str] = Field(default=None, max_length=16)
    age_confirmed: Optional[bool] = None
    privacy_accepted: Optional[bool] = None
    terms_accepted: Optional[bool] = None
    is_adult_confirmed: Optional[bool] = None
    privacy_consent_accepted: Optional[bool] = None


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    api_key: Optional[str] = None
    email: str
    user_id: int
    is_admin: bool = False
    plan_status: str = "free"
    compute_credits: int = 0
    is_adult_confirmed: bool = True
    privacy_accepted: bool = True
    terms_accepted: bool = True
    consent_version: str = "v1.0"
    consented_at: Optional[str] = None


class ActivateTrialRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    date_of_birth: Optional[str] = Field(default=None, max_length=16)
    age_confirmed: Optional[bool] = None
    privacy_accepted: Optional[bool] = None
    terms_accepted: Optional[bool] = None
    is_adult_confirmed: Optional[bool] = None
    privacy_consent_accepted: Optional[bool] = None
    build_use_case: Optional[str] = Field(default=None, max_length=300)
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)
    invite_code: Optional[str] = Field(default=None, max_length=48)
    pow_challenge: Optional[str] = Field(default=None, max_length=256)
    pow_nonce: Optional[str] = Field(default=None, max_length=64)


class CreditRequestPayload(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=300)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr
    pow_challenge: str = Field(..., min_length=16, max_length=256)
    pow_nonce: str = Field(..., min_length=1, max_length=64)


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=24, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=128)


class ExportHfRequest(BaseModel):
    target_repo_id: str = Field(..., min_length=3, max_length=195)
    hf_token: str = Field(..., min_length=8, max_length=256)
    private: bool = False



class CompressRequest(BaseModel):
    hf_repo_id: str = Field(..., min_length=3, max_length=195)
    quant_type: str = Field(
        default="IQ2_XS",
        pattern="^(IQ2_XS|IQ3_XXS|IQ1_S|Q4_K_M|IQ2_XXS|IQ3_XS)$",
    )
    hf_token: Optional[str] = Field(default=None, max_length=256)


class ModelOut(BaseModel):
    id: int
    hf_repo_id: str
    quant_type: str
    file_path: Optional[str] = None
    original_size_mb: Optional[float] = None
    compressed_size_mb: Optional[float] = None
    tokens_per_sec: Optional[float] = None
    prompt_per_sec: Optional[float] = None
    ram_mb: Optional[float] = None
    cost_savings_pct: Optional[float] = None
    status: str
    error_log: Optional[str] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ChatMessage(BaseModel):
    role: str = Field(..., pattern="^(system|user|assistant)$")
    content: str = Field(..., min_length=1, max_length=16000)


class ChatCompletionRequest(BaseModel):
    model: str = Field(..., min_length=1, max_length=220)
    messages: List[ChatMessage] = Field(..., min_length=1, max_length=50)
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=256, ge=1, le=2048)
    stream: bool = False
    system: Optional[str] = Field(default=None, max_length=4000)


class CheckoutRequest(BaseModel):
    amount_usd: float = Field(..., ge=1.0, le=10000.0)
    provider: str = Field(
        default="stripe", pattern="^(stripe|razorpay|fampay_upi|custom)$"
    )

    @field_validator("amount_usd")
    @classmethod
    def check_finite_amount(cls, v: float) -> float:
        if not math.isfinite(v) or v < 1.0 or v > 10000.0:
            raise ValueError("Amount must be a finite number between $1 and $10,000.")
        return round(v, 2)


class UpiUtrSubmitRequest(BaseModel):
    order_id: str = Field(
        ..., min_length=10, max_length=80, pattern="^zg_upi_[a-f0-9]{12,40}$"
    )
    utr_number: str = Field(
        ..., min_length=8, max_length=36, pattern="^[A-Za-z0-9_-]{8,36}$"
    )
    payer_note: Optional[str] = Field(default=None, max_length=100)


class UsageLogOut(BaseModel):
    id: int
    model_id: Optional[int] = None
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    latency_ms: float
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True
