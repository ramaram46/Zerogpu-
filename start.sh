#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ ! -x "${ROOT_DIR}/engine/bin/llama-quantize" ] || [ ! -x "${ROOT_DIR}/engine/bin/ggml-rpc-server" ]; then
  echo "[ZeroGPU] Building 100% pure-CPU + RPC llama.cpp engine..."
  bash "${ROOT_DIR}/engine/build_engine.sh"
fi

if [ ! -f "${ROOT_DIR}/deploy/www/index.html" ]; then
  echo "[ZeroGPU] Building Next.js frontend..."
  (cd "${ROOT_DIR}/frontend" && npm install --no-audit --no-fund && npm run build)
  mkdir -p "${ROOT_DIR}/deploy/www"
  rm -rf "${ROOT_DIR}/deploy/www/"*
  cp -r "${ROOT_DIR}/frontend/out/"* "${ROOT_DIR}/deploy/www/"
fi

echo "[ZeroGPU] Starting unified pure-CPU server on 0.0.0.0:7860..."
exec /usr/bin/supervisord -c "${ROOT_DIR}/deploy/supervisord.conf"
