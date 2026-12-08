from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from .database import Base


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    canonical_email = Column(String(255), unique=False, nullable=True, index=True)
    password_hash = Column(String(255), nullable=False)

    # $0 First Subscription (Early Access Pro Trial) & Anti-Abuse Fields
    full_name = Column(String(140), nullable=True)
    plan_status = Column(String(32), default="free", nullable=False)
    compute_credits = Column(Integer, default=0, nullable=False)
    build_use_case = Column(Text, nullable=True)
    signup_ip = Column(String(64), nullable=True, index=True)
    trial_activated_at = Column(DateTime(timezone=True), nullable=True)

    # DPDP & Global Privacy Compliance (18+ Age Gate & Explicit 3-Checkbox Click-Wrap Consent)
    date_of_birth = Column(String(10), nullable=True)
    is_adult_confirmed = Column(Boolean, default=False, nullable=False)
    privacy_accepted = Column(Boolean, default=False, nullable=False)
    terms_accepted = Column(Boolean, default=False, nullable=False)
    consent_version = Column(String(32), nullable=True)
    consented_at = Column(DateTime(timezone=True), nullable=True)
    is_banned = Column(Boolean, default=False, nullable=False)

    credit_balance_usd = Column(Float, default=0.0, nullable=False)
    free_daily_tokens_remaining = Column(Integer, default=100000, nullable=False)
    last_reset_date = Column(String(10), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    api_keys = relationship("ApiKey", back_populates="user", cascade="all, delete-orphan")
    models = relationship("CompressedModel", back_populates="user", cascade="all, delete-orphan")
    usage_logs = relationship("UsageLog", back_populates="user", cascade="all, delete-orphan")
    payments = relationship("PaymentTransaction", back_populates="user", cascade="all, delete-orphan")


class TrialClaim(Base):
    """Immutable ledger preventing duplicate $0 Pro Trials per canonical email or 24h IP."""
    __tablename__ = "trial_claims"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    canonical_email = Column(String(255), unique=True, nullable=False, index=True)
    client_ip = Column(String(64), nullable=False, index=True)
    full_name = Column(String(140), nullable=False)
    use_case = Column(Text, nullable=True)
    claimed_at = Column(DateTime(timezone=True), server_default=func.now())


class InviteCode(Base):
    """Single-use invite codes generated in /admin for invite_only registration mode."""
    __tablename__ = "invite_codes"
    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(48), unique=True, nullable=False, index=True)
    credits = Column(Integer, default=25, nullable=False)
    note = Column(String(140), nullable=True)
    is_used = Column(Boolean, default=False, nullable=False)
    used_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    used_at = Column(DateTime(timezone=True), nullable=True)


class CreditRequest(Base):
    """CREDIT_REQUEST tickets submitted when a user hits 0/25 pure-CPU compute credits."""
    __tablename__ = "credit_requests"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    email = Column(String(255), nullable=False)
    full_name = Column(String(140), nullable=True)
    reason = Column(String(300), nullable=True)
    admin_reply = Column(Text, nullable=True)
    requested_credits = Column(Integer, default=25, nullable=False)
    status = Column(String(24), default="PENDING", nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    reviewed_at = Column(DateTime(timezone=True), nullable=True)


class CpuSwarmNode(Base):
    """Registered pure-CPU ggml-rpc-server worker nodes for 70B–2T MoE layer distribution."""
    __tablename__ = "cpu_swarm_nodes"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(80), nullable=False)
    host_port = Column(String(160), unique=True, nullable=False, index=True)
    cpu_cores = Column(Integer, default=4, nullable=False)
    free_ram_mb = Column(Integer, default=8192, nullable=False)
    is_online = Column(Boolean, default=False, nullable=False)
    latency_ms = Column(Float, nullable=True)
    last_checked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ApiKey(Base):
    __tablename__ = "api_keys"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    key_prefix = Column(String(16), nullable=False)
    key_hash = Column(String(255), nullable=False, unique=True)
    name = Column(String(100), default="default", nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    user = relationship("User", back_populates="api_keys")


class CompressedModel(Base):
    __tablename__ = "compressed_models"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    hf_repo_id = Column(String(255), nullable=False)
    quant_type = Column(String(20), nullable=False)
    file_path = Column(String(1024), nullable=True)
    original_size_mb = Column(Float, nullable=True)
    compressed_size_mb = Column(Float, nullable=True)
    tokens_per_sec = Column(Float, nullable=True)
    prompt_per_sec = Column(Float, nullable=True)
    ram_mb = Column(Float, nullable=True)
    cost_savings_pct = Column(Float, nullable=True)
    status = Column(String(20), default="COMPRESSING", nullable=False)
    error_log = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    user = relationship("User", back_populates="models")
    usage_logs = relationship("UsageLog", back_populates="model")


class UsageLog(Base):
    __tablename__ = "usage_logs"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    model_id = Column(Integer, ForeignKey("compressed_models.id"), nullable=True)
    prompt_tokens = Column(Integer, default=0)
    completion_tokens = Column(Integer, default=0)
    cost_usd = Column(Float, default=0.0)
    latency_ms = Column(Float, default=0.0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    user = relationship("User", back_populates="usage_logs")
    model = relationship("CompressedModel", back_populates="usage_logs")


class PaymentTransaction(Base):
    __tablename__ = "payment_transactions"
    __table_args__ = (UniqueConstraint("provider_session_id", name="uq_provider_session"),)
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    provider = Column(String(20), nullable=False)
    provider_session_id = Column(String(255), unique=True, nullable=False, index=True)
    amount_usd = Column(Float, nullable=False)
    status = Column(String(20), default="pending", nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    user = relationship("User", back_populates="payments")


class UpiPaymentProof(Base):
    __tablename__ = "upi_payment_proofs"
    id = Column(Integer, primary_key=True, index=True)
    transaction_id = Column(
        Integer, ForeignKey("payment_transactions.id"), unique=True, nullable=False, index=True
    )
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    upi_vpa = Column(String(100), nullable=False)
    amount_inr = Column(Float, nullable=False)
    utr_number = Column(String(64), unique=True, nullable=False, index=True)
    payer_note = Column(String(120), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class PlatformSetting(Base):
    __tablename__ = "platform_settings"
    key = Column(String(100), primary_key=True)
    value = Column(String(500), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class RevokedToken(Base):
    __tablename__ = "revoked_tokens"
    token_hash = Column(String(64), primary_key=True)
    revoked_at = Column(DateTime(timezone=True), server_default=func.now())


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    token_hash = Column(String(64), unique=True, nullable=False, index=True)
    request_ip = Column(String(64), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AdminAuditLog(Base):
    """Immutable bank-grade audit trail recording every admin action, PIN unlock, credit grant, user ban, and failed login/PIN IP."""
    __tablename__ = "admin_audit_logs"
    id = Column(Integer, primary_key=True, index=True)
    actor_email = Column(String(255), nullable=False, index=True)
    action = Column(String(80), nullable=False, index=True)
    target_type = Column(String(64), nullable=True)
    target_id = Column(String(120), nullable=True)
    ip_address = Column(String(64), nullable=True, index=True)
    details = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)


