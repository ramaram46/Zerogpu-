<p align="center">
  <img src="https://raw.githubusercontent.com/zerogpu/zerogpu/main/frontend/public/ZeroGpuLogo.svg" alt="ZeroGPU Logo" width="120" height="120" />
</p>

<h1 align="center">ZeroGPU — 100% Pure-CPU AI Compression & Inference Platform</h1>

<p align="center">
  Quantize Hugging Face LLMs to GGUF on your own PC — zero GPU, zero CUDA, zero cloud cost.
</p>

<p align="center">
  <a href="https://opensource.org/licenses/MIT">
    <img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License" />
  </a>
  <a href="https://github.com/zerogpu/zerogpu">
    <img src="https://img.shields.io/badge/PRs-welcome-brightgreen.svg" alt="PRs Welcome" />
  </a>
  <img src="https://img.shields.io/badge/CPU-100%25_Pure_CPU-black" alt="Pure CPU" />
  <img src="https://img.shields.io/badge/CUDA-0%25-black" alt="No CUDA" />
  <img src="https://img.shields.io/badge/RAM-8GB--16GB-green" alt="8-16GB RAM" />
  <img src="https://img.shields.io/badge/Compression-4x--8x-orange" alt="Compression Ratio" />
</p>

---

## 🎯 What Is ZeroGPU?

ZeroGPU is a **production-grade, open-source local AI compression and inference platform** that lets you run quantized large language models entirely on your own consumer PC (Windows/Mac/Linux via Docker). No GPU. No CUDA. No Hugging Face Spaces. No Render. No external server. **$0.00 cloud GPU cost.**

Compress any Hugging Face model into a GGUF artifact using surgical mixed-precision quantization, then serve it through a drop-in OpenAI-compatible `/v1/chat/completions API — all on pure CPU.

---

## ✨ Key Features

| Feature | Description |
|---------|-------------|
| 🧠 **Surgical Mixed-Precision** | Per-tensor tiering: Q6_K embed/attention, Q8_0 MoE router/gates, Q4_K_M/IQ4_XS shared experts, IQ2_XXS/IQ3_XXS routed experts |
| 📦 **Out-of-Core Streaming** | One-tensor-at-a-time pipeline: load → imatrix-quantize → flush → `del`; `gc.collect()`. Peak RAM **< 4 GB** during compression |
| 🥇 **MoE NVMe Offloading** | Pin shared attention + routing gates in RAM (`mlock`), memory-map routed experts on NVMe (`use_mmap=True`) |
| ⚡ **Zero-Lag Kernels** | `-DGGML_NATIVE=ON`, OpenBLAS, FlashAttention, Intel AMX, Apple Metal, 8-bit KV cache (`q8_0`) |
| 🛡️ **Anti-Freeze Watchdog** | Polls free RAM every 1.5s; trims KV context, throttles threads, triggers GC when < 1.5 GB free |
| 🎓 **QLoRA CoT Distillation** | Teacher → student distillation (7B–14B, IQ4_XS, < 9 GB) for coding/math/reasoning domains |
| 📊 **Intelligence Retention Audit** | PPL + mini HumanEval/GSM8K before/after compression; logs % IQ Retained, Compression Ratio, Peak RAM, Tokens/sec |
| 🌐 **OpenAI-Compatible API** | SSE streaming with <100 ms TTFT; `ZEROGPU_LOCAL_ONLY=true` bypasses all cloud GPU routing |
| 🖥️ **Real-Time Telemetry** | Frontend badges: Tokens/sec, RAM Saved, IQ Retention %, Cloud GPU Cost: $0.00 |
| 🐳 **Ultra-Slim Docker** | Multi-stage build, < 450 MB final image; `start.sh` auto-generates `cpu_profile.json` on boot |

---

## 📊 Honest Compression Claims

ZeroGPU makes **no false claims**. Realistic expectations:

| Quant Type | Bits/Weight | Compression | IQ Retention | Best For |
|------------|-------------|-------------|--------------|----------|
| Q8_0 | 8-bit | ~2x | ~99% | Archival, zero quality loss |
| Q6_K | 6-bit | ~2.7x | ~96% | High-fidelity general use |
| Q4_K_M | 4-bit | ~4x | **~90–95%** | **Best balance (default)** |
| IQ4_XS | 4-bit | ~4x | ~85% | Compact 7B–14B students |
| IQ3_XXS | 3-bit | ~5x | ~80–85% | Tight RAM constraints |
| IQ2_XS | 2-bit | ~8x | **~70–80%** | Extreme low-bit, maximum compression |

> ⚠️ **500–600 GB → 8–16 GB with 99.99% intelligence retention is NOT possible** with current GGUF quantization. Extreme low-bit (IQ2_XS, IQ3_XXS) trades quality for size. ZeroGPU reports real perplexity and IQ retention metrics so you know exactly what you're getting.

---

## 🚀 Quick Start

### Option 1: Docker (Recommended)

```bash
# Clone the repository
git clone https://github.com/zerogpu/zerogpu.git
cd zerogpu

# Build and start
chmod +x start.sh
./start.sh

# The platform is now running at http://localhost:8000 (API) and http://localhost:3000 (Frontend)
```

### Option 2: Local Python (Linux/macOS)

```bash
# Install dependencies
pip install -r backend/requirements.txt

# Build the engine
chmod +x engine/build_engine.sh
./engine/build_engine.sh

# Start the backend
cd backend && python -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# Start the frontend
cd frontend && npm install && npm run build && npm start
```

### Option 3: One-Click Compress via Dashboard

1. Open the frontend at `http://localhost:3000/dashboard`
2. Select a popular model (e.g., **Qwen2.5-Coder 3B** — default)
3. Click **Convert**
4. Your quantized GGUF is ready in seconds
5. Chat with it at `http://localhost:3000/playground`

---

## 🧠 Supported Models (One-Click)

All models are pure-CPU friendly, coding-capable, and under ~10 GB quantized.

| Model | Params | Est. RAM | Quant | IQ Retention | Est. Speed |
|-------|--------|----------|-------|--------------|------------|
| Qwen/Qwen2.5-Coder-3B-Instruct | 3B | ~4 GB | Q4_K_M | ~92% | ~30 tok/s |
| Qwen/Qwen2.5-Coder-7B-Instruct | 7B | ~7 GB | Q4_K_M | ~93% | ~18 tok/s |
| deepseek-ai/deepseek-coder-6.7b-instruct | 6.7B | ~6 GB | Q4_K_M | ~91% | ~20 tok/s |
| codellama/CodeLlama-7b-Instruct-hf | 7B | ~7 GB | Q4_K_M | ~90% | ~17 tok/s |
| microsoft/Phi-3-mini-4k-instruct | 3.8B | ~3.5 GB | Q4_K_M | ~88% | ~35 tok/s |

You can also compress **any** Hugging Face model by entering its repo ID (e.g., `org/model-name`).

---

## 🔧 CLI Commands

```bash
# Compress a model
python engine/compressor.py Qwen/Qwen2.5-Coder-3B-Instruct --quant Q4_K_M

# Run benchmark audit
python engine/benchmarker.py --model /data/models/1/qwen2.5-coder-3b-instruct-q4_k_m.gguf

# Start the anti-freeze watchdog
python scripts/worker_watchdog.py

# Run QLoRA CoT distillation
python engine/distiller.py --teacher deepseek-ai/DeepSeek-R1-Distill-7B --student Qwen/Qwen2.5-7B-Instruct --domain coding
```

---

## 📡 API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Health check (returns `pure-cpu`) |
| `/api/models` | GET | List compressed models |
| `/api/models/popular` | GET | Popular one-click models |
| `/api/models/compress` | POST | Start compression job |
| `/api/keys` | GET | List API keys |
| `/api/billing/ledger` | GET | Billing / usage ledger |
| `/api/cluster/nodes` | GET | Cluster node status |
| `/v1/chat/completions` | POST | OpenAI-compatible chat (SSE streaming) |
| `/api/auth/*` | Various | Email+password auth |

---

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    ZeroGPU Frontend (Next.js 14)            │
│  Dashboard · Playground · Keys · Billing · Settings · Help  │
└──────────────────┬──────────────────────────────────────────┘
                   │ HTTP / SSE
┌──────────────────▼──────────────────────────────────────────┐
│                 ZeroGPU Backend (FastAPI)                   │
│  /api/models · /api/keys · /api/billing · /api/cluster      │
│  /v1/chat/completions (SSE, <100ms TTFT)                    │
└──────────────────┬──────────────────────────────────────────┘
                   │ Pure-CPU Inference
┌──────────────────▼──────────────────────────────────────────┐
│                 ZeroGPU Engine (llama.cpp + RPC)            │
│  quantizer · compressor · distiller · benchmarker · watchdog│
│  -DGGML_NATIVE=ON · OpenBLAS · FlashAttention · q8_0 KV    │
└─────────────────────────────────────────────────────────────┘
```

---

## 🔐 Security & Privacy

- **Zero card / Zero CVV / Zero bank details** — never collected
- **Email + password auth only** — no 3-checkbox DPDP consent gate, no PoW, no invite codes
- **Stealth admin protection** — HTTP 404 for undiscovered admin routes
- **Pure-CPU only** — no GPU/CUDA telemetry leaves your machine
- **`ZEROGPU_LOCAL_ONLY=true`** — bypasses all cloud GPU routing when set
- **Official contact**: `ramaramsuthar46@gmail.com'

---

## 💰 Monetization & Licensing

- **GitHub repository is public** — code is copyable by design
- **End users run ZeroGPU locally** — no Render, Hugging Face Spaces, or GPU cloud required
- **Monetization via guide website only** — Google AdSense, affiliate links (Neon, Hetzner, Render), UPI donations
- **No direct charging for code**
- **License**: [MIT](LICENSE)

---

## 📞 Support & Contact

- **Email**: ramaramsuthar46@gmail.com
- **Issues**: https://github.com/zerogpu/zerogpu/issues
- **Guide**: https://zerogpu-guide.netlify.app

---

<p align="center">
  <b>Built with ❤️ for the open-source AI community.</b><br>
  Pure CPU · Zero GPU · Zero Cloud Cost · 100% Honest
</p>
