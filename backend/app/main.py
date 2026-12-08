from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .auth import bearer_scheme, require_stealth_admin_identity
from .config import settings
from .database import SessionLocal, get_db, init_db
from .models import User
from .routers.admin_router import router as admin_router, sync_runtime_settings_from_db
from .routers.auth_router import router as auth_router
from .routers.billing import router as billing_router
from .routers.models_router import router as models_router
from .routers.openai_router import router as openai_router
from .routers.public_router import router as public_router
from .routers.swarm_router import router as swarm_router
from .services.compression_worker import job_broker

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.benchmarker import ensure_engine_binaries  # noqa: E402


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        sync_runtime_settings_from_db(db)
    finally:
        db.close()
    Path(settings.MODELS_DIR).mkdir(parents=True, exist_ok=True)
    ensure_engine_binaries()
    job_broker.ensure_worker_started()
    yield


app = FastAPI(
    title="ZeroGPU — 100% Pure-CPU AI Compression & Distributed Inference API",
    version="2.0.0",
    description="Quantize Hugging Face LLMs to IQ1_S / IQ2_XXS / Q4_K_M on pure CPU (0% GPU/CUDA) and serve OpenAI-compatible /v1/chat/completions.",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
)

_explicit_cors_origins = [
    o.strip()
    for o in settings.CORS_ORIGINS.split(",")
    if o.strip() and o.strip() != "*"
]
if _explicit_cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_explicit_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Stripe-Signature",
            "X-Razorpay-Signature",
            "X-ZeroGPU-Signature",
        ],
    )


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.get("/health", tags=["public"])
def root_health():
    return {"status": "ok", "compute_backend": "pure-cpu"}


def _www_root() -> Path:
    root = PROJECT_ROOT / "deploy" / "www"
    return root if root.exists() else Path("/app/deploy/www")


def _stealth_not_found_response(request: Request):
    accept = (request.headers.get("accept") or "").lower()
    html_404 = _www_root() / "404.html"
    if "text/html" in accept and html_404.is_file():
        return FileResponse(
            path=str(html_404),
            status_code=status.HTTP_404_NOT_FOUND,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


def _serve_stealth_admin_asset(filename: str) -> FileResponse:
    admin_root = _www_root() / "admin"
    target = (admin_root / filename).resolve()
    if not str(target).startswith(str(admin_root.resolve())) or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    return FileResponse(
        path=str(target),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/admin", include_in_schema=False)
@app.get("/admin/", include_in_schema=False)
def stealth_admin_page(
    request: Request,
    credentials=Depends(bearer_scheme),
    db=Depends(get_db),
):
    try:
        require_stealth_admin_identity(request=request, credentials=credentials, db=db)
    except HTTPException:
        return _stealth_not_found_response(request)
    return _serve_stealth_admin_asset("index.html")


@app.get("/admin/{subpath:path}", include_in_schema=False)
def stealth_admin_subpath(
    subpath: str,
    request: Request,
    credentials=Depends(bearer_scheme),
    db=Depends(get_db),
):
    try:
        require_stealth_admin_identity(request=request, credentials=credentials, db=db)
    except HTTPException:
        return _stealth_not_found_response(request)
    clean = subpath.strip("/")
    if not clean or clean == "index.html":
        return _serve_stealth_admin_asset("index.html")
    if clean == "index.txt":
        return _serve_stealth_admin_asset("index.txt")
    return _stealth_not_found_response(request)


app.include_router(public_router)
app.include_router(auth_router)
app.include_router(models_router)
app.include_router(openai_router)
app.include_router(billing_router)
app.include_router(swarm_router)
app.include_router(admin_router)
