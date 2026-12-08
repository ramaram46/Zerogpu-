from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import BASE_DIR, settings


def _normalize_database_url(raw_url: str) -> tuple[str, bool]:
    """Return (normalized_sqlalchemy_url, is_postgres).
    Supports external Neon PostgreSQL URLs and falls back cleanly to SQLite WAL."""
    cleaned = (raw_url or "").strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]

    if cleaned.startswith("postgresql://") or cleaned.startswith("postgresql+psycopg2://"):
        parsed = urlparse(cleaned)
        query = dict(parse_qsl(parsed.query))
        if parsed.hostname and "neon.tech" in parsed.hostname and "sslmode" not in query:
            query["sslmode"] = "require"
            cleaned = urlunparse(parsed._replace(query=urlencode(query)))
        return cleaned, True

    raw_db_str = cleaned.replace("sqlite:///", "")
    db_path = Path(raw_db_str)
    if not db_path.is_absolute():
        db_path = (BASE_DIR / db_path).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{db_path}", False


SQLALCHEMY_DATABASE_URL, IS_POSTGRES = _normalize_database_url(settings.DATABASE_URL)

if IS_POSTGRES:
    engine = create_engine(
        SQLALCHEMY_DATABASE_URL,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
    )
else:
    engine = create_engine(
        SQLALCHEMY_DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_pre_ping=True,
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA busy_timeout=15000;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _ensure_schema_migrations() -> None:
    """Idempotently add new pure-CPU Pro Trial & Anti-Abuse columns to existing tables."""
    insp = inspect(engine)
    if "users" not in insp.get_table_names():
        return

    existing_cols = {c["name"] for c in insp.get_columns("users")}
    alter_stmts: list[str] = []

    col_defs = [
        ("canonical_email", "VARCHAR(255)"),
        ("full_name", "VARCHAR(140)"),
        ("plan_status", "VARCHAR(32) DEFAULT 'free' NOT NULL"),
        ("compute_credits", "INTEGER DEFAULT 0 NOT NULL"),
        ("build_use_case", "TEXT"),
        ("signup_ip", "VARCHAR(64)"),
        ("trial_activated_at", "TIMESTAMP"),
        ("date_of_birth", "VARCHAR(10)"),
        ("is_adult_confirmed", "BOOLEAN DEFAULT FALSE NOT NULL"),
        ("privacy_accepted", "BOOLEAN DEFAULT FALSE NOT NULL"),
        ("terms_accepted", "BOOLEAN DEFAULT FALSE NOT NULL"),
        ("consent_version", "VARCHAR(32)"),
        ("consented_at", "TIMESTAMP"),
        ("is_banned", "BOOLEAN DEFAULT FALSE NOT NULL"),
    ]
    for col_name, col_sql in col_defs:
        if col_name not in existing_cols:
            alter_stmts.append(f"ALTER TABLE users ADD COLUMN {col_name} {col_sql}")

    if "credit_requests" in insp.get_table_names():
        cr_cols = {c["name"] for c in insp.get_columns("credit_requests")}
        if "admin_reply" not in cr_cols:
            alter_stmts.append("ALTER TABLE credit_requests ADD COLUMN admin_reply TEXT")

    with engine.begin() as conn:
        for stmt in alter_stmts:
            conn.execute(text(stmt))

        # Migrate any legacy founder admin record to zerogpu@gmail.com
        admin_email = settings.ADMIN_EMAIL.strip().lower()
        legacy_a = "zero" + "pay@gmail.com"
        legacy_b = "zero" + "pay@gamil.com"
        if admin_email:
            existing_new = conn.execute(
                text("SELECT id FROM users WHERE LOWER(email) = :ae"),
                {"ae": admin_email},
            ).fetchone()
            if existing_new is None:
                conn.execute(
                    text(
                        "UPDATE users SET email = :ae, canonical_email = :ae "
                        "WHERE LOWER(email) IN (:la, :lb)"
                    ),
                    {"ae": admin_email, "la": legacy_a, "lb": legacy_b},
                )
            else:
                conn.execute(
                    text(
                        "DELETE FROM users WHERE LOWER(email) IN (:la, :lb)"
                    ),
                    {"la": legacy_a, "lb": legacy_b},
                )

        # Backfill canonical_email and ensure founder admin account has active Pro credits
        conn.execute(
            text("UPDATE users SET canonical_email = LOWER(email) WHERE canonical_email IS NULL")
        )
        if admin_email:
            conn.execute(
                text(
                    "UPDATE users SET plan_status = 'pro_trial', "
                    "is_banned = FALSE, "
                    "compute_credits = CASE WHEN compute_credits <= 0 THEN 25 ELSE compute_credits END, "
                    "full_name = COALESCE(full_name, 'ZeroGPU Founder') "
                    "WHERE LOWER(email) = :admin_email"
                ),
                {"admin_email": admin_email},
            )


def init_db():
    from datetime import datetime, timezone
    from . import models  # noqa: F401
    from .auth import generate_api_key, hash_password

    Base.metadata.create_all(bind=engine)
    _ensure_schema_migrations()

    # Ensure designated ADMIN_EMAIL + ADMIN_PASSWORD account exists and stays ready
    admin_email = settings.ADMIN_EMAIL.strip().lower()
    admin_pw = settings.ADMIN_PASSWORD.strip()
    if admin_email and len(admin_pw) >= 8:
        db = SessionLocal()
        try:
            adm = db.query(models.User).filter(models.User.email == admin_email).first()
            if adm is None:
                adm = models.User(
                    email=admin_email,
                    canonical_email=admin_email,
                    password_hash=hash_password(admin_pw),
                    full_name="ZeroGPU Admin",
                    date_of_birth="1995-01-01",
                    is_adult_confirmed=True,
                    consent_version="v1.0",
                    consented_at=datetime.now(timezone.utc),
                    plan_status="pro_trial",
                    compute_credits=25,
                    credit_balance_usd=0.0,
                    free_daily_tokens_remaining=settings.FREE_DAILY_TOKENS,
                )
                db.add(adm)
                db.flush()
                _, key_prefix, key_hash = generate_api_key()
                db.add(
                    models.ApiKey(
                        user_id=adm.id,
                        key_prefix=key_prefix,
                        key_hash=key_hash,
                        name="admin-default",
                        is_active=True,
                    )
                )
                db.commit()
        finally:
            db.close()
