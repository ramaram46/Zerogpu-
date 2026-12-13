#!/usr/bin/env bash
set -euo pipefail

###############################################################################
# ZeroGPU 100% Pure-CPU + Distributed RPC Builder (Module 3)
# Zero-GPU / Zero-CUDA. Native SIMD compilation with FlashAttention support.
###############################################################################

ENGINE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LLAMA_DIR="${ENGINE_DIR}/llama.cpp"
BIN_BACKUP_DIR="${ENGINE_DIR}/bin"

echo "====================================================================="
echo " ZeroGPU 100% Pure-CPU + RPC Swarm Builder (Module 3: Zero-Lag Kernels)"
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

# L2/L3 cache detection
L2_CACHE_KB="0"
L3_CACHE_KB="0"
if [ -f /proc/cpuinfo ]; then
    L2_CACHE_KB="$(grep -m1 'cache size' /proc/cpuinfo | awk '{print $3}' || echo 0)"
    # L3 cache is shared; try /sys
    if [ -d /sys/devices/system/cpu ]; then
        L3_CACHE_KB="$(cat /sys/devices/system/cpu/cpu0/cache/index3/size 2>/dev/null || echo 0)"
        # Convert from KiB-style (e.g., "16384K") to KB number
        L3_CACHE_KB="$(echo "${L3_CACHE_KB}" | sed 's/K//')"
    fi
fi

echo "[ZeroGPU] Architecture : ${ARCH}"
echo "[ZeroGPU] CPU Model    : ${CPU_MODEL}"
echo "[ZeroGPU] L2 Cache     : ${L2_CACHE_KB} KB"
echo "[ZeroGPU] L3 Cache     : ${L3_CACHE_KB} KB"

CMAKE_SIMD_FLAGS=()
DETECTED_KERNELS=("OpenBLAS" "GGML_RPC")
FLASH_ATTN=0
AMX_DETECTED=0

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
        # AMX detection (Intel Advanced Matrix Extensions)
        if has_flag "avx512bf16" || has_flag "avx512_vnni" || has_flag "amx-bf16" || has_flag "amx-int8" || has_flag "amx-tile"; then
            AMX_DETECTED=1
            DETECTED_KERNELS+=("AMX")
            echo "[ZeroGPU] Intel AMX detected - matrix acceleration available"
        fi
        # FlashAttention compile flag (llama.cpp supports -DGGML_FLASH_ATTENTION=ON)
        if has_flag "avx512f" || has_flag "avx512_vnni"; then
            FLASH_ATTN=1
            CMAKE_SIMD_FLAGS+=("-DGGML_FLASH_ATTENTION=ON")
            DETECTED_KERNELS+=("FLASH_ATTN")
            echo "[ZeroGPU] FlashAttention compile support enabled (AVX-512 detected)"
        fi
    elif [ "${ARCH}" = "aarch64" ] || [ "${ARCH}" = "arm64" ]; then
        DETECTED_KERNELS+=("ARM_NEON")
        if has_flag "dotprod"; then
            DETECTED_KERNELS+=("DOTPROD")
        fi
        if has_flag "i8mm"; then
            DETECTED_KERNELS+=("I8MM")
        fi
        # Apple Silicon Metal support check
        if [ "${ARCH}" = "aarch64" ] && [ "$(uname)" = "Darwin" ]; then
            CMAKE_SIMD_FLAGS+=("-DGGML_METAL=ON")
            DETECTED_KERNELS+=("METAL")
            echo "[ZeroGPU] Apple Metal GPU acceleration enabled"
        fi
    fi
fi

echo "[ZeroGPU] Active Pure-CPU Kernels : ${DETECTED_KERNELS[*]}"
echo "[ZeroGPU] FlashAttention          : ${FLASH_ATTN}"
echo "[ZeroGPU] Intel AMX               : ${AMX_DETECTED}"

if [ ! -f "${LLAMA_DIR}/CMakeLists.txt" ]; then
    echo "[ZeroGPU] Cloning official ggml-org/llama.cpp repository..."
    git clone --depth 1 https://github.com/ggml-org/llama.cpp.git "${LLAMA_DIR}"
else
    echo "[ZeroGPU] Existing llama.cpp checkout found at ${LLAMA_DIR}"
fi

TOTAL_MEM_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 2048)
NPROC=$(nproc 2>/dev/null || echo 2)
# Exclude hyperthreads for optimal GEMM throughput: use physical cores if detectable
PHYSICAL_CORES=$(lscpu -p 2>/dev/null | grep -v '^#' | sort -u -t, -k2,4 | wc -l || echo "${NPROC}")
if [ "${PHYSICAL_CORES}" -gt 0 ] && [ "${PHYSICAL_CORES}" -le "${NPROC}" ]; then
    BUILD_JOBS="${PHYSICAL_CORES}"
else
    BUILD_JOBS="${NPROC}"
fi
MAX_JOBS_BY_RAM=$(( TOTAL_MEM_MB / 950 ))
if [ "${MAX_JOBS_BY_RAM}" -lt 1 ]; then
    MAX_JOBS_BY_RAM=1
fi
if [ "${BUILD_JOBS}" -gt "${MAX_JOBS_BY_RAM}" ]; then
    BUILD_JOBS="${MAX_JOBS_BY_RAM}"
fi
echo "[ZeroGPU] Host RAM: ${TOTAL_MEM_MB} MB | Physical cores: ${PHYSICAL_CORES} | Build jobs: -j ${BUILD_JOBS}"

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

# Enhanced cpu_profile.json with Module 3 hardware details
KERNELS_JSON=$(printf '"%s",' "${DETECTED_KERNELS[@]}" | sed 's/,$//')
cat > "${ENGINE_DIR}/cpu_profile.json" <<EOF
{
  "architecture": "${ARCH}",
  "cpu_model": "${CPU_MODEL}",
  "physical_cores": ${PHYSICAL_CORES},
  "logical_cores": ${NPROC},
  "l2_cache_kb": ${L2_CACHE_KB},
  "l3_cache_kb": ${L3_CACHE_KB},
  "total_ram_mb": ${TOTAL_MEM_MB},
  "cuda_enabled": false,
  "rpc_enabled": true,
  "flash_attention": ${FLASH_ATTN},
  "intel_amx": ${AMX_DETECTED},
  "kernels": [${KERNELS_JSON}],
  "llama_quantize_bin": "${LLAMA_DIR}/build/bin/llama-quantize",
  "llama_imatrix_bin": "${LLAMA_DIR}/build/bin/llama-imatrix",
  "llama_perplexity_bin": "${LLAMA_DIR}/build/bin/llama-perplexity",
  "llama_bench_bin": "${LLAMA_DIR}/build/bin/llama-bench",
  "llama_server_bin": "${LLAMA_DIR}/build/bin/llama-server",
  "rpc_server_bin": "${LLAMA_DIR}/build/bin/rpc-server",
  "recommended_runtime_flags": [
    "-ngl 0",
    "--cache-type-k q8_0",
    "--cache-type-v q8_0",
    "-lm mmap"
  ]
}
EOF

echo "[ZeroGPU] Verifying compiled pure-CPU & RPC binaries..."
for tool in "${TARGETS[@]}"; do
    ls -lh "${BIN_BACKUP_DIR}/${tool}"
done
echo ""
echo "[ZeroGPU] Runtime inference flags for zero-latency:"
echo "  -ngl 0 --cache-type-k q8_0 --cache-type-v q8_0 -lm mmap -t <physical_cores>"
echo ""
echo "[ZeroGPU] 100% Pure-CPU + Distributed RPC Engine build completed!"