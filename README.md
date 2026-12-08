---
title: ZeroGPU
emoji: ⚡
colorFrom: gray
colorTo: slate
sdk: docker
app_port: 7860
---

# ZeroGPU — 100% Pure-CPU AI Compression & Distributed Inference SaaS

Quantize Hugging Face Safetensors checkpoints into calibrated **`IQ1_S` (1.56-bit)**, **`IQ2_XXS` (2.06-bit)**, **`IQ3_XS` (3-bit)**, and **`Q4_K_M` (4-bit)** GGUF weights and serve a drop-in OpenAI-compatible **`/v1/models`** and **`/v1/chat/completions`** API on **100% pure CPU** (`0% GPU / CUDA`).

---

## Core Architecture

1. **100% Pure-CPU + Distributed RPC Engine (`/engine`)**
   - Multi-stage root `Dockerfile` compiles `llama.cpp` with `-DGGML_CUDA=OFF -DGGML_RPC=ON -DGGML_BLAS=ON -DGGML_BLAS_VENDOR=OpenBLAS` + SIMD (`AVX2` / `AVX-512` / `ARM NEON`) into `/home/user/engine/bin` (`llama-cli`, `llama-server`, `llama-quantize`, `llama-imatrix`, `llama-bench`, `ggml-rpc-server` / `rpc-server`).
   - **Shard-by-Shard Streaming Quantization** (`--use-mmap`) deletes temporary Safetensors shards immediately after conversion to prevent RAM/disk spikes, and keeps optional `HF_TOKEN` strictly in process memory.
   - **Distributed Pure-CPU Swarm**: Connect multiple Linux CPU hosts running `./engine/bin/rpc-server -H 0.0.0.0 -p 50052` (over Tailscale / WireGuard / private LAN) in `/admin` to pool system RAM for 70B to 1T–2T MoE `IQ1_S` / `IQ2_XXS` models.
   - **75% Available RAM Guard & Single-Model `mmap` LRU Cache**: Evaluates `psutil.virtual_memory().available * 0.75` + online RPC Swarm RAM before loading models, returning a detailed `HTTP 400` if insufficient.
   - **7-Day Auto-Retention Watchdog (`scripts/worker_watchdog.py`)**: Purges `.tmp` staging directories and deletes `.gguf` artifacts older than 7 days (marking DB rows `EXPIRED`).

2. **Google OAuth 2.0 + 18+ & Privacy Gate + Anti-Abuse (`/backend/app/routers/auth_router.py`, `/backend/app/security/`)**
   - **Mandatory Consent Enforcement**: `/api/auth/signup`, `/api/auth/login`, `/api/billing/activate-trial`, and `/api/auth/google/login` enforce `age_confirmed: true` and `privacy_accepted: true` (`HTTP 400` otherwise), recording `is_adult_confirmed=True`, `consent_version="v1.0"`, and UTC `consented_at`.
   - **Google OAuth 2.0**: `GET /api/auth/google/login` & `GET /api/auth/google/callback` with HMAC-signed `state`, `httpx` token exchange, verified Google email check, and `HttpOnly; Secure; SameSite=Strict` session cookies.
   - **Anti-Fake-Account Shield**: Trusted email provider allowlist + custom company domains, 100+ disposable/tempmail domain blocklist (`HTTP 400`), Gmail dot/`+` canonicalization (`u.s.e.r+1@gmail.com` → `user@gmail.com`), **SHA-256 Proof-of-Work** (`GET /api/auth/challenge`), and **1 account per IP per 24 hours**.

3. **`$0` Early Access Pro Trial & Transactional Email (`/backend/billing.py`, `/backend/app/services/email_service.py`)**
   - **Zero PCI / Card Collection**: Never collects credit card numbers, CVV, or bank details.
   - Grants **25 Pure-CPU Compute Credits** (`plan_status="pro_trial"`) and sends `"Welcome to ZeroGPU Pro! Your $0 Subscription is Active"` via Resend API (`RESEND_API_KEY`) → SMTP → local stdout fallback (`Reply-To: zerogpu@gmail.com`).
   - Deducts `1` credit per compression job or heavy inference session (`HTTP 402` `"Compute Quota Reached — Request More Credits"` at `0` credits), and supports full account/API-key/`.gguf` erasure (`DELETE /api/auth/account`).

4. **Bank-Grade 4-Layer Stealth Admin Command Center (`/backend/app/routers/admin_router.py`)**
   - **Zero Public Admin Links + Stealth `HTTP 404`**: Non-admin and anonymous requests to `/admin` and `/api/admin/*` receive a real `HTTP 404 Not Found`.
   - **4-Layer Verification**: `ADMIN_EMAIL` (`zerogpu@gmail.com`) + constant-time 6-digit `ADMIN_PIN` (`POST /api/admin/unlock-pin` → 2-hour `HttpOnly; Secure; SameSite=Strict` `zg_admin_pin` cookie), 30-minute IP lockout after 5 failed attempts, SSRF protection (`127.0.0.0/8` & `169.254.0.0/16` blocked), and immutable `AdminAuditLogs`.

---

## Production Deployment Guide (Port `7860`)

### 1. Required Secrets / Environment Variables
Copy `backend/.env.example` or set these secrets in Hugging Face Spaces / Render / Railway / Fly.io:

| Variable | Required | Description |
| :--- | :---: | :--- |
| `JWT_SECRET` | Yes | 64-char hex secret (`openssl rand -hex 32`) |
| `ADMIN_EMAIL` | Yes | `zerogpu@gmail.com` |
| `ADMIN_PASSWORD` | Yes | Strong founder bootstrap password |
| `ADMIN_PIN` | Yes | 6-digit secondary admin PIN (e.g. `240890`) |
| `REQUIRE_ADMIN_PIN` | Yes | `true` (enforces 4-layer PIN cookie on `/api/admin/*`) |
| `DATABASE_URL` | Recommended | PostgreSQL URL (`postgresql://...` from Neon/Supabase); falls back to SQLite WAL |
| `RESEND_API_KEY` | Optional | Resend API key (`re_...`) for transactional emails (`zerogpu@gmail.com`) |
| `GOOGLE_CLIENT_ID` | Optional | Google Cloud OAuth 2.0 Client ID |
| `GOOGLE_CLIENT_SECRET` | Optional | Google Cloud OAuth 2.0 Client Secret |
| `GOOGLE_REDIRECT_URI` | Optional | `https://<your-domain>/api/auth/google/callback` |

### 2. Deploy via Docker / VPS / Hugging Face Spaces / Render

```bash
docker build -t zerogpu .
docker run -d --name zerogpu -p 7860:7860 \
  -v zerogpu_models:/data/models \
  -e JWT_SECRET="$(openssl rand -hex 32)" \
  -e ADMIN_EMAIL="zerogpu@gmail.com" \
  -e ADMIN_PASSWORD="<your-strong-password>" \
  -e ADMIN_PIN="<your-6-digit-pin>" \
  -e REQUIRE_ADMIN_PIN="true" \
  -e DATABASE_URL="postgresql://..." \
  -e RESEND_API_KEY="re_..." \
  zerogpu
```

- **Health Check**: `GET /health` → `200 {"status": "ok", "compute_backend": "pure-cpu"}`
- **OpenAI Endpoint**: `POST /v1/chat/completions` (`Authorization: Bearer zg_live_...`)
