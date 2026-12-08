#!/usr/bin/env bash
set -euo pipefail

ENGINE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LLAMA_DIR="${ENGINE_DIR}/llama.cpp"
BIN_BACKUP_DIR="${ENGINE_DIR}/bin"

echo "====================================================================="
echo " ZeroGPU 100% Pure-CPU + RPC Swarm Builder (0% GPU / CUDA Disabled)"
echo "====================================================================="

ARCH="$(uname -m)"
CPU_MODEL="Unknown CPU"
CPU_FLAGS=""

if command -v lscpu >/dev/null 2>&1; then
    CPU_MODEL="$(lscpu | awk -F: '/Model name/ {gsub(/^[ \t]+/, "", $2); print $2; exit}')"
    CPU_FLAGS="$(lscpu | awk -F: '/Flags/ {gsub(/^[ \t]+/, "", $2); print $2; exit}')"
fi

if [ -z "${CPU_FLAGS}" ] && [ -f /proc/cpuinfo ]; then
    CPU_FLAGS="$(grep -m1 -E '^(flags|Features)' /proc/cpuinfo | cut -d: -f2- || true)"
fi
if [ -z "${CPU_MODEL}" ] && [ -f /proc/cpuinfo ]; then
    CPU_MODEL="$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2- | sed 's/^[ \t]*//' || echo "${ARCH}")"
fi

echo "[ZeroGPU] Architecture : ${ARCH}"
echo "[ZeroGPU] CPU Model    : ${CPU_MODEL}"

CMAKE_SIMD_FLAGS=()
DETECTED_KERNELS=("OpenBLAS" "GGML_RPC")

has_flag() {
    echo " ${CPU_FLAGS} " | grep -qi " $1 "
}

if [ "${PORTABLE_SIMD:-0}" = "1" ]; then
    echo "[ZeroGPU] PORTABLE_SIMD=1 enabled (cloud container safe pure-CPU build)"
    CMAKE_SIMD_FLAGS+=("-DGGML_NATIVE=OFF")
    if [ "${ARCH}" = "x86_64" ] || [ "${ARCH}" = "amd64" ]; then
        CMAKE_SIMD_FLAGS+=("-DGGML_AVX=ON" "-DGGML_AVX2=ON" "-DGGML_FMA=ON" "-DGGML_F16C=ON" "-DGGML_AVX512=OFF")
        DETECTED_KERNELS+=("AVX" "AVX2" "FMA" "F16C")
    elif [ "${ARCH}" = "aarch64" ] || [ "${ARCH}" = "arm64" ]; then
        DETECTED_KERNELS+=("ARM_NEON")
    fi
else
    CMAKE_SIMD_FLAGS+=("-DGGML_NATIVE=ON")
    if [ "${ARCH}" = "x86_64" ] || [ "${ARCH}" = "amd64" ]; then
        if has_flag "avx"; then
            CMAKE_SIMD_FLAGS+=("-DGGML_AVX=ON")
            DETECTED_KERNELS+=("AVX")
        fi
        if has_flag "avx2"; then
            CMAKE_SIMD_FLAGS+=("-DGGML_AVX2=ON")
            DETECTED_KERNELS+=("AVX2")
        fi
        if has_flag "fma"; then
            CMAKE_SIMD_FLAGS+=("-DGGML_FMA=ON")
            DETECTED_KERNELS+=("FMA")
        fi
        if has_flag "f16c"; then
            CMAKE_SIMD_FLAGS+=("-DGGML_F16C=ON")
            DETECTED_KERNELS+=("F16C")
        fi
        if has_flag "avx512f"; then
            CMAKE_SIMD_FLAGS+=("-DGGML_AVX512=ON")
            DETECTED_KERNELS+=("AVX512")
        fi
        if has_flag "avx512_vnni"; then
            CMAKE_SIMD_FLAGS+=("-DGGML_AVX512_VNNI=ON")
            DETECTED_KERNELS+=("AVX512_VNNI")
        fi
        if has_flag "avx512_vbmi"; then
            CMAKE_SIMD_FLAGS+=("-DGGML_AVX512_VBMI=ON")
            DETECTED_KERNELS+=("AVX512_VBMI")
        fi
    elif [ "${ARCH}" = "aarch64" ] || [ "${ARCH}" = "arm64" ]; then
        DETECTED_KERNELS+=("ARM_NEON")
        if has_flag "dotprod"; then
            DETECTED_KERNELS+=("DOTPROD")
        fi
        if has_flag "i8mm"; then
            DETECTED_KERNELS+=("I8MM")
        fi
    fi
fi

echo "[ZeroGPU] Active Pure-CPU Kernels : ${DETECTED_KERNELS[*]}"

if [ ! -f "${LLAMA_DIR}/CMakeLists.txt" ]; then
    echo "[ZeroGPU] Cloning official ggml-org/llama.cpp repository..."
    git clone --depth 1 https://github.com/ggml-org/llama.cpp.git "${LLAMA_DIR}"
else
    echo "[ZeroGPU] Existing llama.cpp checkout found at ${LLAMA_DIR}"
fi

TOTAL_MEM_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 2048)
NPROC=$(nproc 2>/dev/null || echo 2)
MAX_JOBS_BY_RAM=$(( TOTAL_MEM_MB / 950 ))
if [ "${MAX_JOBS_BY_RAM}" -lt 1 ]; then
    MAX_JOBS_BY_RAM=1
fi
BUILD_JOBS="${NPROC}"
if [ "${BUILD_JOBS}" -gt "${MAX_JOBS_BY_RAM}" ]; then
    BUILD_JOBS="${MAX_JOBS_BY_RAM}"
fi
echo "[ZeroGPU] Host RAM: ${TOTAL_MEM_MB} MB | Using -j ${BUILD_JOBS} parallel C++ build jobs"

cd "${LLAMA_DIR}"

cmake -B build \
    -DCMAKE_BUILD_TYPE=Release \
    -DBUILD_SHARED_LIBS=OFF \
    -DGGML_CUDA=OFF \
    -DGGML_RPC=ON \
    -DGGML_BLAS=ON \
    -DGGML_BLAS_VENDOR=OpenBLAS \
    -DLLAMA_CURL=OFF \
    -DLLAMA_BUILD_TESTS=OFF \
    "${CMAKE_SIMD_FLAGS[@]}"

TARGETS=(llama-cli llama-server llama-quantize llama-imatrix llama-perplexity llama-bench ggml-rpc-server)
cmake --build build --config Release -j "${BUILD_JOBS}" --target "${TARGETS[@]}"

mkdir -p "${BIN_BACKUP_DIR}"
for tool in "${TARGETS[@]}"; do
    if [ -f "${LLAMA_DIR}/build/bin/${tool}" ]; then
        if command -v strip >/dev/null 2>&1; then
            strip -s "${LLAMA_DIR}/build/bin/${tool}" || true
        fi
        cp -f "${LLAMA_DIR}/build/bin/${tool}" "${BIN_BACKUP_DIR}/${tool}"
        chmod +x "${BIN_BACKUP_DIR}/${tool}"
    fi
done
if [ -f "${BIN_BACKUP_DIR}/ggml-rpc-server" ]; then
    ln -sfn "${BIN_BACKUP_DIR}/ggml-rpc-server" "${BIN_BACKUP_DIR}/rpc-server"
    ln -sfn "${LLAMA_DIR}/build/bin/ggml-rpc-server" "${LLAMA_DIR}/build/bin/rpc-server"
fi

KERNELS_JSON=$(printf '"%s",' "${DETECTED_KERNELS[@]}" | sed 's/,$//')
cat > "${ENGINE_DIR}/cpu_profile.json" <<EOF
{
  "architecture": "${ARCH}",
  "cpu_model": "${CPU_MODEL}",
  "cores": ${NPROC},
  "total_ram_mb": ${TOTAL_MEM_MB},
  "cuda_enabled": false,
  "rpc_enabled": true,
  "kernels": [${KERNELS_JSON}],
  "llama_quantize_bin": "${LLAMA_DIR}/build/bin/llama-quantize",
  "llama_imatrix_bin": "${LLAMA_DIR}/build/bin/llama-imatrix",
  "llama_perplexity_bin": "${LLAMA_DIR}/build/bin/llama-perplexity",
  "llama_bench_bin": "${LLAMA_DIR}/build/bin/llama-bench",
  "llama_server_bin": "${LLAMA_DIR}/build/bin/llama-server",
  "rpc_server_bin": "${LLAMA_DIR}/build/bin/rpc-server"
}
EOF

echo "[ZeroGPU] Verifying compiled pure-CPU & RPC binaries..."
for tool in "${TARGETS[@]}"; do
    ls -lh "${BIN_BACKUP_DIR}/${tool}"
done
echo "[ZeroGPU] 100% Pure-CPU + Distributed RPC Engine build completed!"
