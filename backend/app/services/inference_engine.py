"""
ZeroGPU 100% Pure-CPU Inference Engine (/backend/app/services/inference_engine.py)
- Enforces use_mmap=True, use_mlock=False, n_gpu_layers=0, and LRU single-model RAM caching.
- Checks psutil.virtual_memory().available * 0.75 before loading a model:
  * Fits locally -> runs via pure-CPU OpenBLAS/SIMD Llama instance (use_mmap=True).
  * Exceeds local RAM (e.g. 70B to 1T–2T MoE) -> distributes layers across connected
    pure-CPU `rpc-server` workers (`--rpc host1:50052,...`) with `--mmap`, OR raises HTTP 400
    showing exact RAM required vs. available.
"""

from __future__ import annotations

import gc
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

import psutil
from fastapi import HTTPException, status
from llama_cpp import Llama

from .cpu_swarm import rpc_bridge


@dataclass
class CachedLlamaEntry:
    file_path: str
    llm: Llama
    infer_lock: threading.Lock
    loaded_at: float


class LRUModelCache:
    """Thread-safe single-model LRU cache with deterministic pure-CPU RAM reclamation."""

    def __init__(self, max_models: int = 1):
        self.max_models = max(1, int(max_models))
        self._cache: OrderedDict[str, CachedLlamaEntry] = OrderedDict()
        self._cache_lock = threading.Lock()

    def is_cached(self, file_path: str) -> bool:
        try:
            resolved = str(Path(file_path).resolve())
        except Exception:
            resolved = file_path
        with self._cache_lock:
            return resolved in self._cache

    def evict_all(self) -> None:
        with self._cache_lock:
            while self._cache:
                _, evicted = self._cache.popitem(last=False)
                self._dispose_entry(evicted)

    def get_or_load(self, file_path: str) -> CachedLlamaEntry:
        resolved = str(Path(file_path).resolve())
        if not Path(resolved).exists():
            raise FileNotFoundError(f"Quantized GGUF file missing on disk: {resolved}")

        with self._cache_lock:
            if resolved in self._cache:
                self._cache.move_to_end(resolved)
                return self._cache[resolved]

            while len(self._cache) >= self.max_models:
                _, evicted = self._cache.popitem(last=False)
                self._dispose_entry(evicted)

            threads = max(1, os.cpu_count() or 2)
            llm = Llama(
                model_path=resolved,
                n_ctx=2048,
                n_threads=threads,
                n_threads_batch=threads,
                n_batch=256,
                n_gpu_layers=0,
                use_mmap=True,
                use_mlock=False,
                verbose=False,
            )
            entry = CachedLlamaEntry(
                file_path=resolved,
                llm=llm,
                infer_lock=threading.Lock(),
                loaded_at=time.time(),
            )
            self._cache[resolved] = entry
            return entry

    def evict(self, file_path: str | None) -> None:
        if not file_path:
            return
        try:
            resolved = str(Path(file_path).resolve())
        except Exception:
            resolved = file_path
        with self._cache_lock:
            entry = self._cache.pop(resolved, None)
            if entry:
                self._dispose_entry(entry)

    @staticmethod
    def _dispose_entry(entry: CachedLlamaEntry) -> None:
        with entry.infer_lock:
            try:
                close_fn = getattr(entry.llm, "close", None)
                if callable(close_fn):
                    close_fn()
            except Exception:
                pass
            del entry.llm
        gc.collect()


model_cache = LRUModelCache(max_models=1)


def evaluate_model_ram_routing(
    file_path: str,
    swarm_rpc_arg: str = "",
    swarm_free_ram_mb: float = 0.0,
) -> tuple[str, Optional[str]]:
    """Decide whether to serve locally ('local') or distribute across pure-CPU RPC workers ('rpc').
    Raises clean HTTP 400 if model exceeds both local (75% free) and connected CPU Swarm RAM."""
    p = Path(file_path).resolve()
    if not p.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quantized GGUF artifact not found on disk.",
        )

    if model_cache.is_cached(str(p)):
        return "local", None

    model_size_mb = p.stat().st_size / (1024.0 * 1024.0)
    required_ram_mb = round(model_size_mb * 1.12 + 48.0, 1)

    avail_bytes = psutil.virtual_memory().available
    local_usable_mb = round((avail_bytes / (1024.0 * 1024.0)) * 0.75, 1)

    if required_ram_mb <= local_usable_mb:
        return "local", None

    # If evacuating LRU cache frees enough memory, evict and re-measure
    model_cache.evict_all()
    avail_bytes_after = psutil.virtual_memory().available
    local_usable_mb = round((avail_bytes_after / (1024.0 * 1024.0)) * 0.75, 1)
    if required_ram_mb <= local_usable_mb:
        return "local", None

    total_cluster_usable_mb = round(local_usable_mb + float(swarm_free_ram_mb or 0.0), 1)
    if swarm_rpc_arg and required_ram_mb <= total_cluster_usable_mb:
        return "rpc", swarm_rpc_arg

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=(
            f"Model exceeds available pure-CPU RAM: requires {required_ram_mb:.1f} MB, "
            f"local usable RAM (75% of free) is {local_usable_mb:.1f} MB, "
            f"and connected CPU RPC Swarm free RAM is {float(swarm_free_ram_mb or 0.0):.1f} MB "
            f"(total usable: {total_cluster_usable_mb:.1f} MB)."
        ),
    )


def run_chat_completion_sync(
    file_path: str,
    messages: list[dict[str, str]],
    temperature: float = 0.7,
    max_tokens: int = 512,
    swarm_rpc_arg: str = "",
    swarm_free_ram_mb: float = 0.0,
) -> tuple[str, float]:
    """Run synchronous OpenAI chat completion via pure-CPU mmap engine or distributed CPU RPC swarm."""
    mode, rpc_arg = evaluate_model_ram_routing(
        file_path=file_path,
        swarm_rpc_arg=swarm_rpc_arg,
        swarm_free_ram_mb=swarm_free_ram_mb,
    )
    clamped_temp = max(0.0, min(2.0, temperature))
    clamped_tokens = max(1, min(2048, max_tokens))

    if mode == "rpc" and rpc_arg:
        return rpc_bridge.chat_sync(
            model_path=str(Path(file_path).resolve()),
            rpc_arg=rpc_arg,
            messages=messages,
            temperature=clamped_temp,
            max_tokens=clamped_tokens,
        )

    entry = model_cache.get_or_load(file_path)
    t0 = time.perf_counter()
    with entry.infer_lock:
        resp = entry.llm.create_chat_completion(
            messages=messages,
            temperature=clamped_temp,
            max_tokens=clamped_tokens,
            stream=False,
        )
    latency_ms = (time.perf_counter() - t0) * 1000.0
    content = ""
    choices = resp.get("choices") or []
    if choices:
        content = (choices[0].get("message") or {}).get("content") or ""
    return content, latency_ms


def run_chat_completion_stream(
    file_path: str,
    messages: list[dict[str, str]],
    temperature: float = 0.7,
    max_tokens: int = 512,
    swarm_rpc_arg: str = "",
    swarm_free_ram_mb: float = 0.0,
) -> Iterator[str]:
    """Stream token deltas from pure-CPU mmap engine or distributed CPU RPC swarm."""
    mode, rpc_arg = evaluate_model_ram_routing(
        file_path=file_path,
        swarm_rpc_arg=swarm_rpc_arg,
        swarm_free_ram_mb=swarm_free_ram_mb,
    )
    clamped_temp = max(0.0, min(2.0, temperature))
    clamped_tokens = max(1, min(2048, max_tokens))

    if mode == "rpc" and rpc_arg:
        yield from rpc_bridge.chat_stream(
            model_path=str(Path(file_path).resolve()),
            rpc_arg=rpc_arg,
            messages=messages,
            temperature=clamped_temp,
            max_tokens=clamped_tokens,
        )
        return

    entry = model_cache.get_or_load(file_path)
    with entry.infer_lock:
        stream_iter = entry.llm.create_chat_completion(
            messages=messages,
            temperature=clamped_temp,
            max_tokens=clamped_tokens,
            stream=True,
        )
        for chunk in stream_iter:
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            piece = delta.get("content")
            if piece:
                yield piece
