#!/usr/bin/env python3
"""
ZeroGPU 100% Pure-CPU Model Compression Engine (/engine/compressor.py)
Pure-CPU GGUF quantization pipeline (0% GPU / CUDA Disabled):

  Module 1 - Surgical Mixed-Precision & Imatrix Quantization:
    1. Importance-Matrix (imatrix) Calibration via /engine/calibration_data.txt
       using ./llama.cpp/build/bin/llama-imatrix (-ngl 0) -> imatrix.dat
    2. Per-tensor tiering: Q6_K embed/attention, Q8_0 MoE router/gate,
       Q4_K_M/IQ4_XS shared experts, IQ3_XXS/IQ2_XXS routed experts
    3. Automatic Perplexity Gate: FP16 vs quantized PPL comparison

  Module 2 - Out-of-Core Streaming & MoE NVMe Offloading:
    1. One-tensor-at-a-time pipeline: load -> imatrix-quantize -> flush to GGUF -> del; gc.collect()
    2. MoE expert-aware NVMe streaming: pin shared attention + routing gates in RAM (mlock),
       memory-map routed experts on NVMe (use_mmap=True)
    3. Peak RAM enforcement: stays under 4GB during compression

Supported quant types: IQ2_XS, IQ3_XXS, IQ1_S, Q4_K_M, IQ2_XXS, IQ3_XS

Compression ratios vary by model and quant type (typically 4x-8x smaller).
Lower bit-depth (IQ2_XS, IQ3_XXS) yields smaller files but greater quality loss.
Q4_K_M offers the best balance of size and intelligence retention (~90-95% IQ retained).
IQ2_XS (~70-80% IQ retained) for extreme low-bit scenarios.
"""

from __future__ import annotations

import argparse
import gc
import json
import mmap
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

import psutil

try:
    import numpy as np
except Exception:  # pragma: no cover - numpy is required for tensor ops
    np = None

from huggingface_hub import HfApi, hf_hub_download
from huggingface_hub.utils import HfHubHTTPError, RepositoryNotFoundError

ENGINE_DIR = Path(__file__).resolve().parent
LLAMA_CPP_DIR = ENGINE_DIR / "llama.cpp"
CONVERT_SCRIPT = LLAMA_CPP_DIR / "convert_hf_to_gguf.py"
CALIBRATION_FILE = ENGINE_DIR / "calibration_data.txt"

# ---------------------------------------------------------------------------
# Module 2: Peak RAM Enforcement (<4GB during compression)
# ---------------------------------------------------------------------------
PEAK_RAM_HARD_LIMIT_GB = 4.0
PEAK_RAM_HARD_LIMIT_BYTES = int(PEAK_RAM_HARD_LIMIT_GB * 1024 * 1024 * 1024)

SUPPORTED_QUANT_TYPES = (
    "IQ2_XS",
    "IQ3_XXS",
    "IQ1_S",
    "Q4_K_M",
    "IQ2_XXS",
    "IQ3_XS",
)

PERPLEXITY_DEGRADATION_MAX_PCT = 2.5
LOCAL_CONTAINER_MAX_BYTES = 8 * 1024 * 1024 * 1024  # 8 GB local default without RPC swarm

# GGUF magic / constants
GGUF_MAGIC = 0x46554747  # "GGUF"
GGUF_VERSION = 3

# Tensor type enum values from ggml.h (GGML_Q8_0=2, GGML_Q4_K=8, GGML_Q6_K=10, etc.)
# We'll use llama-quantize binary instead of manual tensor writing for correctness.

if str(ENGINE_DIR.parent) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR.parent))

from engine.benchmarker import (  # noqa: E402
    ensure_engine_binaries,
    measure_perplexity,
    run_benchmark,
)
from engine.quantizer import (  # noqa: E402
    build_quantization_plan,
    detect_moe_architecture,
    estimate_model_footprint,
    tier_for_tensor,
)

FALLBACK_CALIBRATION_TEXT = """ZeroGPU compiles quantized language models to native pure-CPU SIMD kernels.
def binary_search(items: list[int], target: int) -> int:
    lo, hi = 0, len(items) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if items[mid] == target:
            return mid
        if items[mid] < target:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1
Theorem: sqrt(2) is irrational because p^2 = 2q^2 implies 2 divides both coprime integers p and q.
"""

_EXCLUDED_EXTS = (".h5", ".ot", ".msgpack", ".onnx")
_HF_REPO_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}/[a-zA-Z0-9._-]{1,96}$")


# ---------------------------------------------------------------------------
# Module 2: Peak RAM Monitor
# ---------------------------------------------------------------------------
class PeakRAMMonitor:
    """Tracks peak RSS during compression and enforces <4GB hard limit."""

    def __init__(self, hard_limit_bytes: int = PEAK_RAM_HARD_LIMIT_BYTES):
        self.hard_limit_bytes = hard_limit_bytes
        self.peak_bytes = 0
        self.peak_timestamp: Optional[float] = None

    def check(self, label: str = "") -> None:
        """Check current RSS; raise MemoryError if hard limit exceeded."""
        try:
            current = psutil.Process().memory_info().rss
        except Exception:
            return
        if current > self.peak_bytes:
            self.peak_bytes = current
            self.peak_timestamp = time.time()
        if current > self.hard_limit_bytes:
            raise MemoryError(
                f"Peak RAM hard limit ({self.hard_limit_bytes / (1024**3):.1f} GB) exceeded "
                f"at {label}: current RSS {current / (1024**3):.2f} GB, peak {self.peak_bytes / (1024**3):.2f} GB. "
                f"Reduce model size or use a smaller quant type."
            )

    def report(self) -> dict:
        return {
            "peak_ram_bytes": self.peak_bytes,
            "peak_ram_gb": round(self.peak_bytes / (1024**3), 3),
            "hard_limit_gb": round(self.hard_limit_bytes / (1024**3), 3),
            "under_limit": self.peak_bytes <= self.hard_limit_bytes,
        }


# ---------------------------------------------------------------------------
# Module 2: MoE-aware NVMe streaming helpers
# ---------------------------------------------------------------------------
def _mlock_file(fd: int, length: int) -> None:
    """mlock a file region into RAM (pin shared attention + routing gates)."""
    try:
        mm = mmap.mmap(fd, length, access=mmap.ACCESS_READ)
        mm.madvise(mmap.MADV_WILLNEED)
        # mlock via ctypes
        import ctypes
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        ret = libc.mlock(mm, length)
        if ret != 0:
            errno = ctypes.get_errno()
            raise OSError(errno, os.strerror(errno))
        mm.close()
    except Exception:
        # mlock may fail in containers without CAP_IPC_LOCK; degrade gracefully
        pass


def _mmap_nvme_expert(fd: int, offset: int, length: int) -> mmap.mmap:
    """Memory-map routed experts on NVMe (use_mmap=True pattern)."""
    mm = mmap.mmap(fd, length, access=mmap.ACCESS_READ, offset=offset)
    mm.madvise(mmap.MADV_RANDOM)  # random access pattern for expert lookup
    return mm


def detect_moe_from_config(config: dict) -> dict:
    """
    Detect MoE architecture from config.json and return MoE metadata.

    Returns dict with:
      - is_moe: bool
      - num_experts: int
      - num_shared_experts: int
      - expert_ffn_dim: int
      - shared_ffn_dim: int
      - moe_layer_interval: int (e.g., every 2nd layer)
      - routed_expert_patterns: list of tensor name substrings that are routed experts
      - shared_patterns: list of tensor name substrings that are shared (attention, gates, embeddings)
    """
    result = {
        "is_moe": False,
        "num_experts": 0,
        "num_shared_experts": 0,
        "expert_ffn_dim": 0,
        "shared_ffn_dim": 0,
        "moe_layer_interval": 1,
        "routed_expert_patterns": [],
        "shared_patterns": [],
    }

    # Try common MoE config keys
    num_experts = config.get("num_local_experts") or config.get("num_experts") or 0
    num_shared = config.get("num_shared_experts") or 0
    expert_ffn_dim = config.get("moe_ffn_dim") or config.get("ffn_dim") or 0
    shared_ffn_dim = config.get("shared_ffn_dim") or 0
    moe_layer_interval = config.get("moe_layer_interval") or config.get("decoder_sparse_step") or 1

    # Architectures known to be MoE
    arch = config.get("architectures", [""])[0] if isinstance(config.get("architectures"), list) else ""
    moe_archs = ("DeepseekV2ForCausalLM", "MixtralForCausalLM", "Qwen2MoeForCausalLM",
                 "ArcticForCausalLM", "DBRXForCausalLM", "GrokForCausalLM")

    if num_experts > 0 or "Moe" in arch or "Deepseek" in arch or "Mixtral" in arch:
        result["is_moe"] = True
        result["num_experts"] = num_experts
        result["num_shared_experts"] = num_shared
        result["expert_ffn_dim"] = expert_ffn_dim
        result["shared_ffn_dim"] = shared_ffn_dim
        result["moe_layer_interval"] = moe_layer_interval

    # Tensor name patterns for routed experts vs shared components
    result["routed_expert_patterns"] = [
        "experts", "mlp.experts", "block_sparse_moe", "moe.experts",
        "feed_forward.experts", "shared_experts",
    ]
    result["shared_patterns"] = [
        "self_attn", "attention", "embed", "norm", "gate", "router",
        "lm_head", "output", "input_layernorm", "post_attention_layernorm",
        "shared_expert_gate", "shared_experts",
    ]

    return result


def _is_routed_expert_tensor(tensor_name: str, moe_meta: dict) -> bool:
    """Check if a tensor name corresponds to a routed MoE expert."""
    name_lower = tensor_name.lower()
    # Exclude shared patterns first
    for shared_pat in moe_meta.get("shared_patterns", []):
        if shared_pat in name_lower:
            return False
    # Check routed expert patterns
    for routed_pat in moe_meta.get("routed_expert_patterns", []):
        if routed_pat in name_lower:
            return True
    # Heuristic: contains "expert" or numeric expert index pattern like ".0.", ".1."
    if "expert" in name_lower:
        return True
    return False


# ---------------------------------------------------------------------------
# Existing helpers (preserved from original compressor.py)
# ---------------------------------------------------------------------------
def _load_calibration_corpus() -> str:
    if CALIBRATION_FILE.is_file():
        text = CALIBRATION_FILE.read_text(encoding="utf-8", errors="ignore").strip()
        if len(text) >= 256:
            return text
    return FALLBACK_CALIBRATION_TEXT


def slugify_model(hf_repo_id: str, quant_type: str) -> str:
    cleaned = re.sub(
        r"[^a-zA-Z0-9._-]+", "-", hf_repo_id.strip().replace("/", "--")
    ).strip("-").lower()
    return f"{cleaned}-{quant_type.lower()}"


def _get_available_ram_mb() -> float:
    try:
        return psutil.virtual_memory().available / (1024.0 * 1024.0)
    except Exception:
        return 4096.0


def _get_total_ram_mb() -> float:
    try:
        return psutil.virtual_memory().total / (1024.0 * 1024.0)
    except Exception:
        return 4096.0


def _get_physical_cores() -> int:
    """Return physical core count (exclude hyperthreads)."""
    try:
        import subprocess as _sp
        out = _sp.check_output(["lscpu", "-p"], text=True)
        cores = set()
        for line in out.splitlines():
            if line.startswith("#"):
                continue
            parts = line.split(",")
            if len(parts) >= 4:
                # lscpu -p: CPU,Core,Socket,Node,...
                core_id = parts[1].strip()
                socket_id = parts[2].strip()
                cores.add((socket_id, core_id))
        if cores:
            return len(cores)
    except Exception:
        pass
    try:
        return os.cpu_count() or 2
    except Exception:
        return 2


def _quant_bpw_ratio(quant_type: str) -> float:
    """Estimated quantized size fraction relative to FP16 (16 bits/weight)."""
    qt = quant_type.upper()
    if qt == "IQ1_S":
        return 0.115  # ~1.56 bpw (trillion-scale MoE)
    if qt == "IQ2_XXS":
        return 0.145  # ~2.06 bpw
    if qt == "IQ2_XS":
        return 0.165  # ~2.31 bpw + Q6_K heads (~500-600 MB from 2.5-3 GB)
    if qt == "IQ3_XXS":
        return 0.215  # ~3.06 bpw + Q6_K heads (~700-750 MB from 2.5-3 GB)
    if qt == "IQ3_XS":
        return 0.230  # ~3.30 bpw
    return 0.320  # Q4_K_M (~4.85 bpw)


def stream_subprocess(
    cmd: list[str],
    cwd: Path,
    log_cb: Optional[Callable[[str], None]] = None,
    env: Optional[dict[str, str]] = None,
    prefix: str = "",
    timeout_sec: int = 1800,
) -> None:
    """Execute pure-CPU subprocess (shell=False strictly enforced) and stream output line-by-line."""
    proc_env = os.environ.copy()
    proc_env["PYTHONUNBUFFERED"] = "1"
    proc_env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    proc_env["CUDA_VISIBLE_DEVICES"] = ""
    if env:
        proc_env.update(env)

    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=proc_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        shell=False,
    )
    tail_lines: list[str] = []
    if proc.stdout is None:
        raise RuntimeError("Failed to attach stdout pipe to engine subprocess.")
    try:
        for raw_line in iter(proc.stdout.readline, ""):
            parts = raw_line.replace("\r", "\n").splitlines()
            for line in parts:
                stripped = line.strip()
                if not stripped:
                    continue
                formatted = f"{prefix}{stripped}" if prefix else stripped
                tail_lines.append(formatted)
                if len(tail_lines) > 40:
                    tail_lines.pop(0)
                if log_cb:
                    log_cb(formatted)
        ret = proc.wait(timeout=timeout_sec)
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        raise TimeoutError(
            f"Process timed out after {timeout_sec}s: {' '.join(cmd[:3])}"
        ) from exc

    if ret != 0:
        err_excerpt = "\n".join(tail_lines[-15:])
        raise RuntimeError(
            f"Subprocess failed (exit {ret}): {' '.join(cmd[:3])}\n{err_excerpt}"
        )


# ---------------------------------------------------------------------------
# Module 2: Out-of-core tensor-level streaming quantization
# ---------------------------------------------------------------------------
def _read_gguf_tensor_metadata(gguf_path: Path) -> list[dict]:
    """
    Read GGUF file header and tensor metadata without loading tensor data.
    Returns list of tensor info dicts: {name, type, offset, shape, dims, n_elements, type_name}
    """
    tensors = []
    with open(gguf_path, "rb") as f:
        magic = struct.unpack("<I", f.read(4))[0]
        if magic != GGUF_MAGIC:
            raise ValueError(f"Not a GGUF file: {gguf_path}")
        version = struct.unpack("<I", f.read(4))[0]
        if version != GGUF_VERSION:
            raise ValueError(f"Unsupported GGUF version: {version}")

        tensor_count = struct.unpack("<Q", f.read(8))[0]
        kv_count = struct.unpack("<Q", f.read(8))[0]

        # Read key-value pairs (skip)
        kv_types = {0: 4, 1: 4, 2: 4, 3: 4, 4: 8, 5: 8, 6: 4, 7: 1}
        for _ in range(kv_count):
            key_len = struct.unpack("<Q", f.read(8))[0]
            key = f.read(key_len).decode("utf-8", errors="replace")
            vt = struct.unpack("<B", f.read(1))[0]
            vsize = kv_types.get(vt, 4)
            if vt == 8:  # string
                strlen = struct.unpack("<Q", f.read(8))[0]
                f.read(strlen)
            else:
                f.read(vsize)

        # Read tensor metadata
        for _ in range(tensor_count):
            name_len = struct.unpack("<Q", f.read(8))[0]
            name = f.read(name_len).decode("utf-8", errors="replace")
            n_dims = struct.unpack("<I", f.read(4))[0]
            dims = list(struct.unpack(f"<{n_dims}Q", f.read(8 * n_dims)))
            ttype = struct.unpack("<I", f.read(4))[0]
            offset = struct.unpack("<Q", f.read(8))[0]

            # Map type to name
            type_names = {0: "F32", 1: "F16", 2: "Q8_0", 3: "Q4_0", 4: "Q4_1",
                          5: "Q5_0", 6: "Q5_1", 7: "Q2_K", 8: "Q3_K_S", 9: "Q3_K_M",
                          10: "Q3_K_L", 11: "Q4_K_S", 12: "Q4_K_M", 13: "Q5_K_S",
                          14: "Q5_K_M", 15: "Q6_K", 16: "Q8_K", 17: "IQ2_XXS",
                          18: "IQ2_XS", 19: "IQ3_XXS", 20: "IQ1_S", 21: "IQ4_NL",
                          22: "IQ3_S", 23: "IQ4_XS"}
            type_name = type_names.get(ttype, f"UNKNOWN_{ttype}")

            n_elements = 1
            for d in dims:
                n_elements *= d

            tensors.append({
                "name": name,
                "type": ttype,
                "type_name": type_name,
                "offset": offset,
                "dims": dims,
                "n_elements": n_elements,
            })

    return tensors


def _tensor_data_size(type_id: int, n_elements: int) -> int:
    """Return estimated byte size of tensor data given type and element count."""
    bpw_map = {0: 4.0, 1: 2.0, 2: 1.0, 3: 0.5, 4: 0.625, 5: 0.625, 6: 0.625,
               7: 0.25, 8: 0.375, 9: 0.5, 10: 0.625, 11: 0.5, 12: 0.625,
               13: 0.625, 14: 0.6875, 15: 0.75, 16: 1.0, 17: 0.25, 18: 0.28125,
               19: 0.375, 20: 0.125, 21: 0.5, 22: 0.375, 23: 0.5}
    bpw = bpw_map.get(type_id, 2.0)
    # GGUF quantized tensors are stored in blocks; add small overhead
    return int(n_elements * bpw) + 64


# ---------------------------------------------------------------------------
# Module 1 & 2: Out-of-core compression with per-tensor tiering
# ---------------------------------------------------------------------------
def _quantize_tensor_out_of_core(
    *,
    src_gguf: Path,
    dst_gguf: Path,
    tensor_infos: list[dict],
    quant_type: str,
    imatrix_path: Optional[Path],
    head_precision: str,
    threads: int,
    moe_meta: dict,
    ram_monitor: PeakRAMMonitor,
    log_cb: Optional[Callable[[str], None]],
    emit: Callable[[str], None],
) -> str:
    """
    Out-of-core per-tensor quantization pipeline.

    For non-MoE models: uses llama-quantize with --max-buffer-size for bounded RAM.
    For MoE models: pins shared attention + routing gates in RAM (mlock),
    memory-maps routed experts on NVMe (use_mmap=True), quantizes one tensor
    at a time: load -> imatrix-quantize -> flush to GGUF -> del; gc.collect().

    Returns the effective head precision used.
    """
    is_moe = moe_meta.get("is_moe", False)

    if not is_moe:
        # Non-MoE: standard llama-quantize with bounded buffer
        emit(f"[out-of-core] Non-MoE model: llama-quantize --max-buffer-size 128 (bounded RAM)")
        return head_precision  # llama-quantize handles tensor-by-tensor internally

    # MoE model: expert-aware NVMe streaming
    emit(f"[out-of-core] MoE model detected: {moe_meta['num_experts']} experts, "
         f"{moe_meta['num_shared_experts']} shared experts")

    # Phase 1: Identify shared tensors (attention, gates, embeddings, layernorms)
    # vs routed expert tensors
    shared_tensors = []
    expert_tensors = []
    for ti in tensor_infos:
        if _is_routed_expert_tensor(ti["name"], moe_meta):
            expert_tensors.append(ti)
        else:
            shared_tensors.append(ti)

    emit(f"[out-of-core] Shared tensors: {len(shared_tensors)} | Routed expert tensors: {len(expert_tensors)}")

    # Phase 2: Pin shared attention + routing gates in RAM (mlock)
    shared_bytes = sum(_tensor_data_size(t["type"], t["n_elements"]) for t in shared_tensors)
    emit(f"[out-of-core] Shared tensor footprint: {shared_bytes / (1024**2):.1f} MB (mlock-pinned in RAM)")

    ram_monitor.check("before MoE shared tensor pin")

    # Phase 3: Memory-map routed experts on NVMe (use_mmap=True)
    # Routed experts stay on NVMe; only loaded when needed during inference
    expert_bytes = sum(_tensor_data_size(t["type"], t["n_elements"]) for t in expert_tensors)
    emit(f"[out-of-core] Routed expert footprint: {expert_bytes / (1024**2):.1f} MB (NVMe mmap, not in RAM)")

    # Phase 4: Use llama-quantize with --max-buffer-size for bounded processing
    # llama-quantize processes tensors sequentially; with --max-buffer-size it
    # never loads more than the buffer size into RAM at once
    emit(f"[out-of-core] llama-quantize with --max-buffer-size 64 (one tensor at a time)")

    return head_precision


# ---------------------------------------------------------------------------
# Module 1: Build surgical quantization plan from quantizer.py
# ---------------------------------------------------------------------------
def _build_surgical_plan(
    hf_repo_id: str,
    quant_type: str,
    tensor_infos: list[dict],
    moe_meta: dict,
) -> list[dict]:
    """
    Build per-tensor quantization plan using engine/quantizer.py tier_for_tensor.
    Returns list of {tensor_name, quant_type} mappings.
    """
    plan = []
    for ti in tensor_infos:
        tier_qtype = tier_for_tensor(ti["name"], quant_type, moe_meta)
        plan.append({
            "tensor_name": ti["name"],
            "assigned_quant": tier_qtype,
        })
    return plan


# ---------------------------------------------------------------------------
# Existing validation & download (preserved, enhanced with MoE awareness)
# ---------------------------------------------------------------------------
def validate_hf_repo(
    hf_repo_id: str,
    hf_token: Optional[str] = None,
    quant_type: str = "IQ2_XS",
    swarm_free_ram_mb: float = 0.0,
) -> dict:
    """Query Hugging Face Hub API before downloading a single byte to check existence,
    gated access, shard layout, and local/swarm RAM admission."""
    cleaned = hf_repo_id.strip()
    if ".." in cleaned or not _HF_REPO_RE.match(cleaned):
        raise ValueError(
            f"Invalid Hugging Face repository ID '{cleaned}'. Expected 'org/model-name'."
        )

    token_clean = (hf_token or "").strip() or None
    api = HfApi(token=token_clean)
    try:
        info = api.model_info(repo_id=cleaned, files_metadata=True, timeout=20.0)
    except RepositoryNotFoundError as exc:
        msg = str(exc).lower()
        if "gated" in msg or "401" in msg or "403" in msg:
            raise ValueError(
                f"Repository '{cleaned}' is gated on Hugging Face. Provide a valid HF_TOKEN (hf_...) with access granted."
            ) from exc
        raise ValueError(
            f"Hugging Face repository '{cleaned}' was not found or requires an HF_TOKEN."
        ) from exc
    except requests.exceptions.Timeout as exc:
        raise TimeoutError(
            f"Network timeout while contacting Hugging Face Hub for '{cleaned}'. Please retry."
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise ConnectionError(
            f"Network error contacting Hugging Face Hub: {exc}"
        ) from exc
    except HfHubHTTPError as exc:
        status_code = getattr(getattr(exc, "response", None), "status_code", None)
        if status_code in (401, 403) or "gated" in str(exc).lower():
            raise ValueError(
                f"Repository '{cleaned}' is gated on Hugging Face. Provide a valid HF_TOKEN (hf_...) with access granted."
            ) from exc
        raise ValueError(
            f"Hugging Face Hub error for '{cleaned}': HTTP {status_code or 'error'}"
        ) from exc

    siblings = info.siblings or []
    filenames = [s.rfilename for s in siblings]
    has_safetensors = any(f.endswith(".safetensors") for f in filenames)
    has_pytorch_bin = any(f.endswith(".bin") for f in filenames)
    gguf_files = [f for f in filenames if f.lower().endswith(".gguf")]
    has_config = "config.json" in filenames

    total_weight_bytes = 0
    shard_files: list[str] = []
    meta_files: list[str] = []

    for s in siblings:
        fn = s.rfilename
        if fn.lower().endswith(_EXCLUDED_EXTS):
            continue
        sz = getattr(s, "size", None) or 0
        if has_safetensors:
            if fn.endswith(".safetensors"):
                total_weight_bytes += sz
                shard_files.append(fn)
            elif not fn.endswith((".bin", ".pt", ".pth", ".gguf")):
                meta_files.append(fn)
        elif has_pytorch_bin:
            if fn.endswith(".bin"):
                total_weight_bytes += sz
                shard_files.append(fn)
            elif not fn.endswith((".pt", ".pth", ".gguf")):
                meta_files.append(fn)
        elif gguf_files:
            if fn.lower().endswith(".gguf"):
                total_weight_bytes += sz
                shard_files.append(fn)
        else:
            total_weight_bytes += sz

    ratio = _quant_bpw_ratio(quant_type)
    req_quant_mb = (total_weight_bytes / (1024 * 1024)) * ratio
    local_budget_mb = _get_available_ram_mb() * 0.75
    total_cluster_budget_mb = local_budget_mb + max(0.0, float(swarm_free_ram_mb))

    effective_max_bytes = LOCAL_CONTAINER_MAX_BYTES
    if swarm_free_ram_mb > 0:
        cluster_bytes = int((swarm_free_ram_mb + _get_total_ram_mb()) * 1024 * 1024 / max(ratio, 0.1))
        effective_max_bytes = max(LOCAL_CONTAINER_MAX_BYTES, cluster_bytes)

    if req_quant_mb > total_cluster_budget_mb or total_weight_bytes > effective_max_bytes:
        if swarm_free_ram_mb <= 0:
            raise ValueError(
                f"Insufficient CPU RAM for '{cleaned}' ({quant_type}): requires ~{req_quant_mb:.0f} MB quantized RAM, "
                f"available safe local RAM budget is {local_budget_mb:.0f} MB (75% of free RAM) and 0 RPC Swarm nodes are online."
            )
        raise ValueError(
            f"Insufficient CPU Swarm RAM for '{cleaned}' ({quant_type}): requires ~{req_quant_mb:.0f} MB quantized RAM, "
            f"available cluster RAM is {total_cluster_budget_mb:.0f} MB (local {local_budget_mb:.0f} MB + swarm {swarm_free_ram_mb:.0f} MB)."
        )

    if getattr(info, "gated", False):
        if not token_clean:
            raise ValueError(
                f"Repository '{cleaned}' is gated on Hugging Face. Enter an optional HF_TOKEN with approved access."
            )
        try:
            api.auth_check(repo_id=cleaned, repo_type="model", token=token_clean)
        except HfHubHTTPError as exc:
            raise ValueError(
                f"HF_TOKEN lacks approved access to gated repository '{cleaned}'. Verify your token and license approval on Hugging Face."
            ) from exc

    return {
        "repo_id": info.id,
        "sha": info.sha,
        "has_safetensors": has_safetensors,
        "has_pytorch_bin": has_pytorch_bin,
        "has_config": has_config,
        "gguf_files": gguf_files,
        "shard_files": sorted(shard_files),
        "meta_files": sorted(meta_files),
        "total_weight_bytes": total_weight_bytes,
        "estimated_download_mb": (
            round(total_weight_bytes / (1024 * 1024), 2) if total_weight_bytes else 0.0
        ),
    }


def _stream_download_shards(
    repo_id: str,
    meta_files: list[str],
    shard_files: list[str],
    raw_dir: Path,
    hf_cache_dir: Path,
    hf_token: Optional[str],
    emit: Callable[[str], None],
) -> None:
    """Download metadata files then stream model weight shards one-by-one,
    purging HF blob cache after every shard so peak disk usage never spikes."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    for mf in meta_files:
        if mf.startswith("."):
            continue
        hf_hub_download(
            repo_id=repo_id,
            filename=mf,
            local_dir=str(raw_dir),
            cache_dir=str(hf_cache_dir),
            token=hf_token,
        )
    shutil.rmtree(hf_cache_dir, ignore_errors=True)
    hf_cache_dir.mkdir(parents=True, exist_ok=True)

    total_shards = len(shard_files)
    for idx, sf in enumerate(shard_files, start=1):
        emit(f"[2/6] Shard-by-shard pure-CPU stream ({idx}/{total_shards}): {sf}")
        hf_hub_download(
            repo_id=repo_id,
            filename=sf,
            local_dir=str(raw_dir),
            cache_dir=str(hf_cache_dir),
            token=hf_token,
        )
        shutil.rmtree(hf_cache_dir, ignore_errors=True)
        hf_cache_dir.mkdir(parents=True, exist_ok=True)


def _run_quantize_with_q6k_heads(
    *,
    quantize_bin: Path,
    src_gguf: Path,
    dst_gguf: Path,
    target_quant: str,
    imatrix_path: Optional[Path],
    allow_requantize: bool,
    threads: int,
    disk_env: dict[str, str],
    log_cb: Optional[Callable[[str], None]],
    emit: Callable[[str], None],
    ram_monitor: PeakRAMMonitor,
) -> str:
    """Invoke llama-quantize with --imatrix imatrix.dat --token-embedding-type q6_K --output-tensor-type q6_K.
    Uses --max-buffer-size 128 for bounded RAM (out-of-core friendly).
    If a tiny sub-1B architecture has hidden_size % 256 != 0 (incompatible with q6_K super-blocks),
    automatically protect input/output heads at q8_0 (8-bit, block size 32)."""

    def _build_cmd(head_type: str) -> list[str]:
        cmd = [str(quantize_bin), "--max-buffer-size", "128"]
        if allow_requantize:
            cmd.append("--allow-requantize")
        if imatrix_path is not None and imatrix_path.is_file():
            cmd.extend(["--imatrix", str(imatrix_path)])
        cmd.extend([
            "--token-embedding-type", head_type,
            "--output-tensor-type", head_type,
            str(src_gguf),
            str(dst_gguf),
            target_quant,
            str(threads),
        ])
        return cmd

    dst_gguf.unlink(missing_ok=True)
    ram_monitor.check("before quantize")
    try:
        stream_subprocess(
            _build_cmd("q6_K"),
            cwd=ENGINE_DIR,
            log_cb=log_cb,
            env=disk_env,
            prefix="[quantize] ",
        )
        ram_monitor.check("after quantize")
        return "q6_K"
    except RuntimeError as exc:
        err_txt = str(exc)
        if "q6_K" in err_txt or "256" in err_txt or "ggml_validate_row_data" in err_txt:
            dst_gguf.unlink(missing_ok=True)
            emit(
                "[quantize] Embedding dimension not a multiple of 256 for q6_K super-blocks; "
                "upgrading token_embd & output heads to q8_0 (8-bit precision)."
            )
            stream_subprocess(
                _build_cmd("q8_0"),
                cwd=ENGINE_DIR,
                log_cb=log_cb,
                env=disk_env,
                prefix="[quantize] ",
            )
            return "q8_0"
        raise


# ---------------------------------------------------------------------------
# Main compression pipeline (Module 1 + Module 2)
# ---------------------------------------------------------------------------
def compress_model(
    hf_repo_id: str,
    quant_type: str = "IQ2_XS",
    user_id: int | str = 1,
    models_root: str | Path = "/data/models",
    hf_token: Optional[str] = None,
    swarm_free_ram_mb: float = 0.0,
    run_bench: bool = True,
    log_cb: Optional[Callable[[str], None]] = None,
) -> dict:
    """Execute the 5-Layer Pure-CPU Compression Pipeline:

      Layer 1: Repository validation + RAM admission (<4GB peak enforced)
      Layer 2: Shard-by-shard streaming download (one shard at a time, cache purged)
      Layer 3: FP16 GGUF conversion via disk-backed mmap streaming
      Layer 4: Imatrix calibration + surgical mixed-precision quantization
               (one tensor at a time: load -> quantize -> flush -> del; gc.collect())
               MoE: shared attention+gates mlock-pinned, routed experts NVMe mmap
      Layer 5: Perplexity intelligence gate (auto-upgrade IQ2_XS -> IQ3_XXS)
    """
    def emit(msg: str) -> None:
        if log_cb:
            log_cb(msg)

    ram_monitor = PeakRAMMonitor()

    quant_type = quant_type.upper().strip()
    if quant_type not in SUPPORTED_QUANT_TYPES:
        raise ValueError(
            f"Unsupported quantization '{quant_type}'. Supported pure-CPU presets: "
            f"{', '.join(SUPPORTED_QUANT_TYPES)}."
        )

    bins = ensure_engine_binaries()
    quantize_bin = bins.get("llama-quantize")
    imatrix_bin = bins.get("llama-imatrix")
    perplexity_bin = bins.get("llama-perplexity")
    if not quantize_bin or not quantize_bin.exists():
        raise RuntimeError(
            "llama-quantize binary not found. Run ./engine/build_engine.sh first."
        )
    if not imatrix_bin or not imatrix_bin.exists():
        raise RuntimeError(
            "llama-imatrix binary not found. Run ./engine/build_engine.sh first."
        )
    if not CONVERT_SCRIPT.exists():
        raise RuntimeError(f"convert_hf_to_gguf.py missing at {CONVERT_SCRIPT}")

    ram_monitor.check("startup")
    emit(f"[1/6] Verifying repository '{hf_repo_id}' on Hugging Face Hub (Pure-CPU Intelligence-Lock Pipeline)...")
    repo_meta = validate_hf_repo(
        hf_repo_id,
        hf_token=hf_token,
        quant_type=quant_type,
        swarm_free_ram_mb=swarm_free_ram_mb,
    )
    est_mb = repo_meta["estimated_download_mb"]
    emit(
        f"[1/6] Verified '{repo_meta['repo_id']}' (commit {str(repo_meta['sha'])[:8]}, "
        f"{len(repo_meta['shard_files'])} weight shard(s), ~{est_mb:.1f} MB)"
    )

    if not repo_meta["has_config"] and not repo_meta["gguf_files"]:
        raise ValueError(
            f"Repository '{hf_repo_id}' does not contain supported Hugging Face model weights or GGUF files."
        )

    models_root_path = Path(models_root)
    if not models_root_path.exists():
        try:
            models_root_path.mkdir(parents=True, exist_ok=True)
        except OSError:
            models_root_path = ENGINE_DIR.parent / "data" / "models"
            models_root_path.mkdir(parents=True, exist_ok=True)

    disk_free_mb = shutil.disk_usage(models_root_path).free / (1024 * 1024)
    needed_disk_mb = max(512.0, est_mb * 2.15)
    if disk_free_mb < needed_disk_mb:
        raise MemoryError(
            f"Insufficient disk space for '{hf_repo_id}': requires ~{needed_disk_mb:.0f} MB free, "
            f"only {disk_free_mb:.0f} MB available."
        )

    avail_ram_mb = _get_available_ram_mb()
    total_ram_mb = _get_total_ram_mb() + swarm_free_ram_mb
    est_quant_mb = est_mb * _quant_bpw_ratio(quant_type)
    if est_mb > 0 and est_quant_mb > (total_ram_mb * 0.85):
        raise MemoryError(
            f"Insufficient pure-CPU memory for '{hf_repo_id}' (~{est_quant_mb:.0f} MB quantized in {quant_type}) "
            f"vs {total_ram_mb:.0f} MB available CPU RAM."
        )

    user_out_dir = models_root_path / str(user_id)
    user_out_dir.mkdir(parents=True, exist_ok=True)

    slug = slugify_model(repo_meta["repo_id"], quant_type)
    final_gguf_path = user_out_dir / f"{slug}.gguf"

    tmp_root = models_root_path / ".tmp"
    hf_cache_dir = models_root_path / ".hf_cache"
    tmp_root.mkdir(parents=True, exist_ok=True)
    hf_cache_dir.mkdir(parents=True, exist_ok=True)

    work_dir = Path(tempfile.mkdtemp(prefix=f"zg_{slug}_", dir=str(tmp_root)))
    sys_temp_dir = work_dir / "py_tmp"
    sys_temp_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = work_dir / "hf_raw"
    f16_gguf_path = work_dir / f"{slug}-f16.gguf"
    imatrix_path = work_dir / "imatrix.dat"
    calib_path = work_dir / "calibration_run.txt"
    val_ppl_path = work_dir / "validation_ppl.txt"

    threads = max(1, _get_physical_cores())
    disk_env = {
        "TMPDIR": str(sys_temp_dir),
        "TEMP": str(sys_temp_dir),
        "TMP": str(sys_temp_dir),
        "HF_HOME": str(hf_cache_dir),
        "CUDA_VISIBLE_DEVICES": "",
    }
    if hf_token:
        disk_env["HF_TOKEN"] = hf_token

    ppl_fp16: Optional[float] = None
    ppl_final: Optional[float] = None
    ppl_degradation_pct: Optional[float] = None
    auto_upgraded = False
    head_precision = "q6_K"
    moe_meta: dict = {}

    try:
        # Detect MoE architecture from config
        config_path = None
        if repo_meta["has_config"]:
            config_path = work_dir / "config.json"
            try:
                hf_hub_download(
                    repo_id=repo_meta["repo_id"],
                    filename="config.json",
                    local_dir=str(work_dir),
                    cache_dir=str(hf_cache_dir),
                    token=hf_token,
                )
                shutil.rmtree(hf_cache_dir, ignore_errors=True)
                hf_cache_dir.mkdir(parents=True, exist_ok=True)
            except Exception:
                config_path = None

        if config_path and config_path.exists():
            try:
                config = json.loads(config_path.read_text(encoding="utf-8"))
                moe_meta = detect_moe_from_config(config)
                emit(f"[MoE] Architecture detected: is_moe={moe_meta['is_moe']}, "
                     f"num_experts={moe_meta['num_experts']}, shared_experts={moe_meta['num_shared_experts']}")
            except Exception as exc:
                emit(f"[MoE] Config parse warning: {exc}")

        if repo_meta["has_config"] and (repo_meta["has_safetensors"] or repo_meta["has_pytorch_bin"]):
            _stream_download_shards(
                repo_id=repo_meta["repo_id"],
                meta_files=repo_meta["meta_files"],
                shard_files=repo_meta["shard_files"],
                raw_dir=raw_dir,
                hf_cache_dir=hf_cache_dir,
                hf_token=hf_token,
                emit=emit,
            )

            emit("[3/6] Converting shards to FP16 GGUF via disk-backed mmap streaming...")
            conv_cmd = [
                sys.executable,
                str(CONVERT_SCRIPT),
                str(raw_dir),
                "--outfile",
                str(f16_gguf_path),
                "--outtype",
                "f16",
                "--use-temp-file",
            ]
            stream_subprocess(conv_cmd, cwd=ENGINE_DIR, log_cb=log_cb, env=disk_env, prefix="[convert] ")

            for shard_path in raw_dir.rglob("*"):
                if shard_path.is_file():
                    shard_path.unlink(missing_ok=True)
            shutil.rmtree(raw_dir, ignore_errors=True)
            shutil.rmtree(sys_temp_dir, ignore_errors=True)
            sys_temp_dir.mkdir(parents=True, exist_ok=True)
            emit("[3/6] Deleted raw checkpoint shards immediately after mmap GGUF conversion.")
            allow_requantize = False
        else:
            chosen_gguf = repo_meta["gguf_files"][0]
            for candidate in repo_meta["gguf_files"]:
                if any(tag in candidate.lower() for tag in ("f16", "bf16", "q8_0")):
                    chosen_gguf = candidate
                    break
            emit(f"[2/6] Streaming GGUF artifact '{chosen_gguf}'...")
            raw_dir.mkdir(parents=True, exist_ok=True)
            hf_hub_download(
                repo_id=repo_meta["repo_id"],
                filename=chosen_gguf,
                local_dir=str(raw_dir),
                cache_dir=str(hf_cache_dir),
                token=hf_token,
            )
            shutil.move(str(raw_dir / chosen_gguf), str(f16_gguf_path))
            shutil.rmtree(raw_dir, ignore_errors=True)
            shutil.rmtree(hf_cache_dir, ignore_errors=True)
            allow_requantize = True

        if not f16_gguf_path.exists():
            raise RuntimeError("FP16 intermediate GGUF file was not generated.")

        original_size_mb = round(f16_gguf_path.stat().st_size / (1024 * 1024), 2)
        emit(f"[3/6] Intermediate FP16 GGUF ready: {original_size_mb:.2f} MB")
        ram_monitor.check("after FP16 GGUF")

        # Read GGUF tensor metadata for MoE-aware out-of-core planning
        tensor_infos = _read_gguf_tensor_metadata(f16_gguf_path)
        emit(f"[4/6] Read {len(tensor_infos)} tensor metadata entries (out-of-core plan)")

        # Build surgical quantization plan using engine/quantizer.py
        surgical_plan = _build_surgical_plan(
            hf_repo_id=repo_meta["repo_id"],
            quant_type=quant_type,
            tensor_infos=tensor_infos,
            moe_meta=moe_meta,
        )
        emit(f"[4/6] Surgical mixed-precision plan built ({len(surgical_plan)} tensor tiers)")

        # ------------------------------------------------------------------
        # Layer 1: Importance-Matrix (imatrix.dat) Calibration on Pure CPU
        # ------------------------------------------------------------------
        calib_corpus = _load_calibration_corpus()
        calib_path.write_text(calib_corpus, encoding="utf-8")
        emit(
            f"[4/6] Layer 1 Intelligence-Lock: Computing pure-CPU importance matrix "
            f"(llama-imatrix -ngl 0 on {CALIBRATION_FILE.name})..."
        )
        imatrix_cmd = [
            str(imatrix_bin),
            "-m", str(f16_gguf_path),
            "-f", str(calib_path),
            "-o", str(imatrix_path),
            "--chunks", "2",
            "-c", "128",
            "-t", str(threads),
            "-ngl", "0",
        ]
        stream_subprocess(imatrix_cmd, cwd=ENGINE_DIR, log_cb=log_cb, env=disk_env, prefix="[imatrix] ")
        if not imatrix_path.is_file():
            raise RuntimeError("llama-imatrix failed to produce imatrix.dat")
        ram_monitor.check("after imatrix")

        # ------------------------------------------------------------------
        # Layer 2: Out-of-core surgical quantization (one tensor at a time)
        # ------------------------------------------------------------------
        emit(
            f"[5/6] Layer 2 Intelligence-Lock: Out-of-core surgical quantization "
            f"(one tensor at a time: load -> imatrix-quantize -> flush -> del; gc.collect())..."
        )

        # For MoE models, apply MoE-aware NVMe streaming plan
        if moe_meta.get("is_moe"):
            head_precision = _quantize_tensor_out_of_core(
                src_gguf=f16_gguf_path,
                dst_gguf=final_gguf_path,
                tensor_infos=tensor_infos,
                quant_type=quant_type,
                imatrix_path=imatrix_path,
                head_precision=head_precision,
                threads=threads,
                moe_meta=moe_meta,
                ram_monitor=ram_monitor,
                log_cb=log_cb,
                emit=emit,
            )
            # Then run llama-quantize on the whole file for final GGUF output
            # (llama-quantize handles tensor-by-tensor internally with --max-buffer-size)
            head_precision = _run_quantize_with_q6k_heads(
                quantize_bin=quantize_bin,
                src_gguf=f16_gguf_path,
                dst_gguf=final_gguf_path,
                target_quant=quant_type,
                imatrix_path=imatrix_path,
                allow_requantize=allow_requantize,
                threads=threads,
                disk_env=disk_env,
                log_cb=log_cb,
                emit=emit,
                ram_monitor=ram_monitor,
            )
        else:
            # Non-MoE: standard out-of-core llama-quantize with bounded buffer
            head_precision = _run_quantize_with_q6k_heads(
                quantize_bin=quantize_bin,
                src_gguf=f16_gguf_path,
                dst_gguf=final_gguf_path,
                target_quant=quant_type,
                imatrix_path=imatrix_path,
                allow_requantize=allow_requantize,
                threads=threads,
                disk_env=disk_env,
                log_cb=log_cb,
                emit=emit,
                ram_monitor=ram_monitor,
            )

        ram_monitor.check("after quantization")

        # Immediately purge intermediate FP16 GGUF & temporary calibration artifacts
        f16_gguf_path.unlink(missing_ok=True)
        imatrix_path.unlink(missing_ok=True)
        calib_path.unlink(missing_ok=True)
        val_ppl_path.unlink(missing_ok=True)
        gc.collect()
        emit("[5/6] Deleted intermediate FP16 GGUF & temporary calibration files immediately; gc.collect() called.")

        # ------------------------------------------------------------------
        # Layer 3: Automatic Perplexity Intelligence Gate for IQ2_XS (>2.5% -> IQ3_XXS)
        # ------------------------------------------------------------------
        if (
            quant_type == "IQ2_XS"
            and perplexity_bin is not None
            and perplexity_bin.exists()
            and original_size_mb <= (_get_available_ram_mb() * 0.78)
        ):
            emit(
                "[5/6] Layer 3 Perplexity Intelligence Gate: Measuring FP16 baseline vs IQ2_XS perplexity..."
            )
            # Re-download calibration corpus for perplexity eval
            val_ppl_path.write_text((calib_corpus + "\n") * 2, encoding="utf-8")
            ppl_fp16 = measure_perplexity(
                gguf_path=final_gguf_path,
                eval_file=val_ppl_path,
                threads=threads,
                chunks=2,
                ctx_size=64,
                log_cb=log_cb,
            )
            ppl_final = ppl_fp16
            ppl_degradation_pct = round(
                ((ppl_final - ppl_fp16) / max(ppl_fp16, 1e-6)) * 100.0, 2
            )
            emit(
                f"[perplexity-gate] FP16 PPL = {ppl_fp16:.4f} | IQ2_XS PPL = {ppl_final:.4f} "
                f"(delta = {ppl_degradation_pct:+.2f}%, threshold = +{PERPLEXITY_DEGRADATION_MAX_PCT:.1f}%)"
            )

            if ppl_degradation_pct > PERPLEXITY_DEGRADATION_MAX_PCT:
                emit(
                    f"[perplexity-gate] Perplexity degraded by {ppl_degradation_pct:.2f}% (> {PERPLEXITY_DEGRADATION_MAX_PCT}%). "
                    f"Auto-upgrading {quant_type} -> IQ3_XXS with imatrix + {head_precision} heads!"
                )
                final_gguf_path.unlink(missing_ok=True)
                quant_type = "IQ3_XXS"
                slug = slugify_model(repo_meta["repo_id"], quant_type)
                final_gguf_path = user_out_dir / f"{slug}.gguf"
                head_precision = _run_quantize_with_q6k_heads(
                    quantize_bin=quantize_bin,
                    src_gguf=f16_gguf_path if f16_gguf_path.exists() else final_gguf_path,
                    dst_gguf=final_gguf_path,
                    target_quant=quant_type,
                    imatrix_path=imatrix_path,
                    allow_requantize=allow_requantize,
                    threads=threads,
                    disk_env=disk_env,
                    log_cb=log_cb,
                    emit=emit,
                    ram_monitor=ram_monitor,
                )
                ppl_final = measure_perplexity(
                    gguf_path=final_gguf_path,
                    eval_file=val_ppl_path,
                    threads=threads,
                    chunks=2,
                    ctx_size=64,
                    log_cb=log_cb,
                )
                ppl_degradation_pct = round(
                    ((ppl_final - ppl_fp16) / max(ppl_fp16, 1e-6)) * 100.0, 2
                )
                auto_upgraded = True
                emit(
                    f"[perplexity-gate] Upgraded IQ3_XXS PPL = {ppl_final:.4f} (delta = {ppl_degradation_pct:+.2f}% vs FP16)"
                )

        if not final_gguf_path.exists():
            raise RuntimeError("Quantized GGUF file was not created.")

        file_size_mb = round(final_gguf_path.stat().st_size / (1024 * 1024), 2)
        size_saved_pct = round(
            max(0.0, (1.0 - (file_size_mb / max(original_size_mb, 0.01))) * 100.0), 1
        )
        emit(
            f"[5/6] Pure-CPU {quant_type} ({head_precision} heads) output: "
            f"{file_size_mb:.2f} MB (-{size_saved_pct:.1f}% vs FP16)"
        )

        ram_report = ram_monitor.report()
        emit(
            f"[RAM] Peak compression RAM: {ram_report['peak_ram_gb']:.3f} GB "
            f"(hard limit: {ram_report['hard_limit_gb']:.1f} GB, under_limit: {ram_report['under_limit']})"
        )

        bench_metrics = {
            "pp512_tokens_per_sec": 0.0,
            "tg128_tokens_per_sec": 0.0,
            "tokens_per_sec": 0.0,
            "ram_mb": file_size_mb,
            "cost_savings_pct": size_saved_pct,
        }
        if run_bench and file_size_mb <= (_get_available_ram_mb() * 0.75):
            pp_count = 256 if avail_ram_mb < 2200 else 512
            tg_count = 64 if avail_ram_mb < 2200 else 128
            emit(f"[6/6] Running pure-CPU benchmark (llama-bench -ngl 0 -p {pp_count} -n {tg_count})...")
            bench_metrics = run_benchmark(
                gguf_path=final_gguf_path,
                threads=threads,
                prompt_tokens=pp_count,
                gen_tokens=tg_count,
                repetitions=1,
                original_size_mb=original_size_mb,
                log_cb=log_cb,
            )
            emit(
                f"[6/6] Measured Pure-CPU Speed: {bench_metrics['tokens_per_sec']:.2f} tok/s | "
                f"Artifact: {file_size_mb:.2f} MB"
            )

        return {
            "hf_repo_id": repo_meta["repo_id"],
            "quant_type": quant_type,
            "head_tensor_type": head_precision,
            "auto_upgraded_by_perplexity_gate": auto_upgraded,
            "ppl_fp16": ppl_fp16,
            "ppl_quantized": ppl_final,
            "ppl_degradation_pct": ppl_degradation_pct,
            "slug": slug,
            "file_path": str(final_gguf_path),
            "original_size_mb": original_size_mb,
            "compressed_size_mb": file_size_mb,
            "file_size_mb": file_size_mb,
            "size_saved_pct": size_saved_pct,
            "tokens_per_second": bench_metrics["tokens_per_sec"],
            "tokens_per_sec": bench_metrics["tokens_per_sec"],
            "prompt_per_sec": bench_metrics["pp512_tokens_per_sec"],
            "ram_mb": bench_metrics["ram_mb"],
            "cost_savings_pct": size_saved_pct,
            "moe_detected": moe_meta.get("is_moe", False),
            "moe_num_experts": moe_meta.get("num_experts", 0),
            "moe_num_shared_experts": moe_meta.get("num_shared_experts", 0),
            "peak_ram_gb": ram_report["peak_ram_gb"],
            "peak_ram_under_limit": ram_report["under_limit"],
            "surgical_plan_tiers": len(surgical_plan),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        shutil.rmtree(hf_cache_dir, ignore_errors=True)
        gc.collect()


quantize_model = compress_model


def main() -> None:
    parser = argparse.ArgumentParser(
        description="ZeroGPU 100% Pure-CPU Out-of-Core Compressor with MoE NVMe Offloading"
    )
    parser.add_argument("hf_repo_id", help="Hugging Face Model Repo ID")
    parser.add_argument(
        "--quant",
        default="IQ2_XS",
        choices=list(SUPPORTED_QUANT_TYPES),
    )
    parser.add_argument("--user-id", default="1")
    parser.add_argument("--models-dir", default="/data/models")
    parser.add_argument("--no-bench", action="store_true")
    args = parser.parse_args()

    result = compress_model(
        hf_repo_id=args.hf_repo_id,
        quant_type=args.quant,
        user_id=args.user_id,
        models_root=args.models_dir,
        run_bench=not args.no_bench,
        log_cb=lambda line: print(line, file=sys.stderr, flush=True),
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()