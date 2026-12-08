import os
import secrets
from pathlib import Path
from pydantic_settings import BaseSettings

BASE_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BASE_DIR.parent

_PLACEHOLDER_SECRETS = {
    "",
    "zerogpu-prod-secret-override-via-env-32chars",
    "replace-with-strong-32-byte-secret",
    "changeme",
}

_has_writable_data = os.path.isdir("/data") and os.access("/data", os.W_OK)

_default_models_dir = (
    "/data/models" if _has_writable_data else "/tmp/zerogpu_models"
)

_default_db_url = (
    "sqlite:///./zerogpu.db"
    if (BASE_DIR / "zerogpu.db").exists()
    else (
        "sqlite:////data/zerogpu.db"
        if _has_writable_data
        else "sqlite:///./zerogpu.db"
    )
)


def _resolve_jwt_secret() -> str:
    """Load or generate a 256-bit cryptographic JWT signing secret (supports JWT_SECRET or JWT_SECRET_KEY)."""
    env_val = (
        os.environ.get("JWT_SECRET_KEY", "").strip()
        or os.environ.get("JWT_SECRET", "").strip()
    )
    if env_val and env_val not in _PLACEHOLDER_SECRETS and len(env_val) >= 32:
        return env_val

    secret_file = (
        Path("/data/.zerogpu_jwt_secret")
        if _has_writable_data and not (BASE_DIR / ".zerogpu_jwt_secret").exists()
        else (BASE_DIR / ".zerogpu_jwt_secret")
    )
    try:
        if secret_file.exists():
            stored = secret_file.read_text(encoding="utf-8").strip()
            if len(stored) >= 64:
                return stored
        generated = secrets.token_hex(32)
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        secret_file.write_text(generated, encoding="utf-8")
        os.chmod(secret_file, 0o600)
        return generated
    except Exception:
        return secrets.token_hex(32)


class Settings(BaseSettings):
    DATABASE_URL: str = _default_db_url
    JWT_SECRET_KEY: str = ""
    JWT_SECRET: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 1440

    # Zero-Trust Stealth Admin Identity (ADMIN_EMAIL + 6-digit ADMIN_PIN; Stealth 404 for everyone else)
    ADMIN_EMAIL: str = "zerogpu@gmail.com"
    ADMIN_PASSWORD: str = "ZeroGpuFounder#2026"
    ADMIN_PIN: str = "240890"
    REQUIRE_ADMIN_PIN: bool = True

    # Google OAuth 2.0 ("Continue with Google")
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = ""

    PUBLIC_BASE_URL: str = ""
    CORS_ORIGINS: str = ""
    ENABLE_PAYMENTS: bool = False
    PAUSE_COMPRESSIONS: bool = False
    TRIAL_CREDIT_CAP: int = 25

    # Automated Transactional Email (Resend API + SMTP Fallback)
    RESEND_API_KEY: str = ""
    EMAIL_FROM: str = "ZeroGPU <zerogpu@gmail.com>"
    FOUNDER_REPLY_EMAIL: str = "zerogpu@gmail.com"
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASS: str = ""

    # Optional Cloudflare R2 / S3-Compatible Persistent .gguf Object Storage
    R2_ENDPOINT_URL: str = ""
    R2_ACCESS_KEY_ID: str = ""
    R2_SECRET_ACCESS_KEY: str = ""
    R2_BUCKET_NAME: str = ""
    R2_REGION: str = "auto"

    # Distributed Pure-CPU Swarm Private Mesh Enforcement (Tailscale / WireGuard / LAN)
    ALLOW_PUBLIC_RPC_NODES: bool = False

    # Optional Payment Gateways (Stripe / Razorpay / UPI / Custom Webhook)
    STRIPE_SECRET_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""
    FAMPAY_UPI_ID: str = ""
    FAMPAY_PAYEE_NAME: str = "ZeroGPU"
    USD_TO_INR_RATE: float = 85.0
    CUSTOM_GATEWAY_NAME: str = ""
    CUSTOM_CHECKOUT_URL: str = ""
    CUSTOM_WEBHOOK_SECRET: str = ""

    # Pure-CPU Runtime & Quota Guardrails
    HF_TOKEN: str = ""
    MODELS_DIR: str = _default_models_dir
    LLAMA_CPP_DIR: str = str(PROJECT_ROOT / "engine" / "llama.cpp")
    PRO_TRIAL_CREDITS: int = 25
    MODEL_RETENTION_DAYS: int = 7
    FREE_DAILY_TOKENS: int = 100000
    PRICE_PER_1M_TOKENS: float = 0.15

    class Config:
        env_file = str(BASE_DIR / ".env")
        extra = "ignore"


settings = Settings()
_chosen_jwt = settings.JWT_SECRET_KEY.strip() or settings.JWT_SECRET.strip()
if (
    not _chosen_jwt
    or _chosen_jwt in _PLACEHOLDER_SECRETS
    or len(_chosen_jwt) < 32
):
    settings.JWT_SECRET_KEY = _resolve_jwt_secret()
else:
    settings.JWT_SECRET_KEY = _chosen_jwt
