from __future__ import annotations

import sys
from pathlib import Path
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import settings
from ..database import IS_POSTGRES, get_db
from ..models import CompressedModel
from ..security.anti_abuse import get_registration_mode
from ..services.cpu_swarm import get_online_swarm_summary
from ..services.inference_engine import model_cache
from ..services.storage_sync import is_r2_configured

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.benchmarker import ensure_engine_binaries, get_cpu_profile  # noqa: E402

router = APIRouter(prefix="/api", tags=["public"])


@router.get("/health")
def health_check(db: Session = Depends(get_db)):
    if IS_POSTGRES:
        db.execute(text("SELECT 1;"))
        journal_mode = "postgresql"
    else:
        journal_mode = db.execute(text("PRAGMA journal_mode;")).scalar()
    bins = ensure_engine_binaries()
    cpu = dict(get_cpu_profile())
    return {
        "status": "ok",
        "service": "ZeroGPU 100% Pure-CPU Inference & Quantization Engine",
        "cuda_enabled": False,
        "database_mode": journal_mode,
        "r2_storage_configured": is_r2_configured(),
        "private_mesh_enforced": not settings.ALLOW_PUBLIC_RPC_NODES,
        "registration_mode": get_registration_mode(db),
        "enable_payments": settings.ENABLE_PAYMENTS,
        "engine_binaries": {k: "ready" for k in bins},
        "cpu_profile": cpu,
        "cpu_swarm": get_online_swarm_summary(db),
        "lru_cache_capacity": model_cache.max_models,
        "lru_cached_models": len(model_cache._cache),
    }


@router.get("/benchmarks/live")
def live_benchmarks(db: Session = Depends(get_db)):
    ready = (
        db.query(CompressedModel)
        .filter(CompressedModel.status == "READY")
        .order_by(CompressedModel.created_at.desc())
        .limit(10)
        .all()
    )
    live_runs = [
        {
            "model": m.hf_repo_id,
            "preset": m.quant_type,
            "original_mb": m.original_size_mb,
            "compressed_mb": m.compressed_size_mb,
            "ram_mb": m.ram_mb,
            "tokens_per_sec": m.tokens_per_sec,
            "prompt_per_sec": m.prompt_per_sec,
            "size_saved_pct": (
                round(max(0.0, (1.0 - (m.compressed_size_mb / m.original_size_mb)) * 100.0), 1)
                if m.original_size_mb and m.compressed_size_mb and m.original_size_mb > 0
                else m.cost_savings_pct
            ),
        }
        for m in ready
    ]
    return {
        "cpu_profile": get_cpu_profile(),
        "cpu_swarm": get_online_swarm_summary(db),
        "live_runs": live_runs,
    }


@router.get("/legal/privacy")
def legal_privacy_metadata():
    return {
        "document": "ZeroGPU Privacy Policy",
        "version": "v1.0",
        "minimum_age": 18,
        "official_contact_email": "zerogpu@gmail.com",
        "privacy_officer_email": "zerogpu@gmail.com",
        "zero_card_collection": True,
        "url": "/privacy/",
    }


@router.get("/legal/terms")
def legal_terms_metadata():
    return {
        "document": "ZeroGPU Terms & Conditions",
        "version": "v1.0",
        "minimum_age": 18,
        "official_contact_email": "zerogpu@gmail.com",
        "support_email": "zerogpu@gmail.com",
        "zero_card_collection": True,
        "url": "/terms/",
    }


@router.get("/legal/help")
def legal_help_metadata():
    return {
        "document": "ZeroGPU Help & Support",
        "official_contact_email": "zerogpu@gmail.com",
        "support_email": "zerogpu@gmail.com",
        "url": "/help/",
    }
