# ==============================================================================
# ZeroGPU Unified Multi-Stage Production Dockerfile (Single Source of Truth)
# 100% Pure-CPU Execution (-DGGML_CUDA=OFF -DGGML_RPC=ON -DGGML_BLAS=ON)
# Automatically binds ${PORT:-7860} -> Nginx (Static UI + SSE) -> FastAPI :8000
# ==============================================================================

# Stage 1: Build Next.js 14 Flat Light-Only Static Frontend
FROM node:20-bookworm-slim AS frontend-builder
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: Compile Pure-CPU + Distributed RPC llama.cpp C++ Engine
FROM debian:bookworm-slim AS engine-builder
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake git ca-certificates libopenblas-dev pkg-config util-linux binutils \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /home/user/engine
COPY engine/build_engine.sh ./build_engine.sh
RUN chmod +x ./build_engine.sh && \
    PORTABLE_SIMD=1 ./build_engine.sh && \
    rm -rf /home/user/engine/llama.cpp/.git \
           /home/user/engine/llama.cpp/build \
           /home/user/engine/llama.cpp/tests \
           /home/user/engine/llama.cpp/benches \
           /home/user/engine/llama.cpp/examples \
           /home/user/engine/llama.cpp/media \
           /home/user/engine/llama.cpp/ui \
           /home/user/engine/llama.cpp/vendor \
           /home/user/engine/llama.cpp/src \
           /home/user/engine/llama.cpp/common \
           /home/user/engine/llama.cpp/tools \
           /home/user/engine/llama.cpp/ggml

# Stage 3: Unified Pure-CPU Runtime Container (UID 1000 / Port ${PORT:-7860})
FROM python:3.12-slim-bookworm AS runtime

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    HOME=/home/user \
    PORT=7860 \
    PATH="/home/user/.local/bin:${PATH}"

RUN apt-get update && apt-get install -y --no-install-recommends \
    nginx supervisor libopenblas-dev libgomp1 libpq5 build-essential cmake git curl time procps util-linux \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 user && \
    mkdir -p /data/models /home/user/data/models /home/user/deploy/www && \
    chown -R user:user /data /home/user

WORKDIR /home/user

# Copy compiled pure-CPU llama.cpp engine, calibration corpus & Python compressor/benchmarker modules
COPY --chown=user:user --from=engine-builder /home/user/engine /home/user/engine
COPY --chown=user:user engine/*.py /home/user/engine/
COPY --chown=user:user engine/calibration_data.txt /home/user/engine/calibration_data.txt

# Install CPU-only PyTorch + local gguf-py + Pure-CPU Backend Dependencies
COPY --chown=user:user backend/requirements.txt /home/user/backend/requirements.txt
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch && \
    pip install --no-cache-dir /home/user/engine/llama.cpp/gguf-py && \
    CMAKE_BUILD_PARALLEL_LEVEL=2 CMAKE_ARGS="-DGGML_CUDA=OFF -DGGML_RPC=ON -DGGML_NATIVE=OFF -DGGML_BLAS=ON -DGGML_BLAS_VENDOR=OpenBLAS" \
    pip install --no-cache-dir -r /home/user/backend/requirements.txt && \
    ln -sfn /usr/local/bin/hf /usr/local/bin/huggingface-cli

# Copy Backend, Maintenance Watchdog, Nginx/Supervisor Configs, and Built Frontend
COPY --chown=user:user backend /home/user/backend
COPY --chown=user:user scripts /home/user/scripts
COPY --chown=user:user deploy/nginx.conf /home/user/deploy/nginx.conf
COPY --chown=user:user deploy/run_nginx.sh /home/user/deploy/run_nginx.sh
COPY --chown=user:user deploy/supervisord.conf /home/user/deploy/supervisord.conf
COPY --chown=user:user --from=frontend-builder /frontend/out /home/user/deploy/www

# Ensure executable entrypoint and clean runtime state on container build
RUN chmod +x /home/user/deploy/run_nginx.sh /home/user/scripts/worker_watchdog.py && \
    rm -f /home/user/backend/*.db /home/user/backend/*.db-wal /home/user/backend/*.db-shm /home/user/backend/.zerogpu_jwt_secret

USER user
EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT:-7860}/health" || exit 1

CMD ["/usr/bin/supervisord", "-c", "/home/user/deploy/supervisord.conf"]
