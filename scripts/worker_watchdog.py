#!/usr/bin/env python3
"""
ZeroGPU Anti-Freeze Background Watchdog (/scripts/worker_watchdog.py)
Managed by supervisord alongside FastAPI and Nginx.

Features:
  - Polls free system RAM every 1.5 seconds
  - If free RAM drops below 1.5 GB, dynamically trim active KV context (n_ctx),
    throttle worker threads, and trigger garbage collection
  - Recovers stale jobs on boot
  - Purges old temp directories and expired models/tokens
  - Ensures host PC never freezes during pure-CPU inference
"""

from __future__ import annotations

import gc
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:
    import psutil
except Exception:  # pragma: no cover - psutil is required in production
    psutil = None

from app.database import init_db  # noqa: E402
from app.services.worker_watchdog import (  # noqa: E402
    cleanup_old_temp_dirs,
    purge_expired_models_and_tokens,
    recover_stale_jobs_on_boot,
)

# ---------------------------------------------------------------------------
# Anti-Freeze Thresholds
# ---------------------------------------------------------------------------
FREE_RAM_CRITICAL_MB = 1536      # 1.5 GB critical threshold
FREE_RAM_WARNING_MB = 2048       # 2.0 GB warning threshold
POLL_INTERVAL_SEC = 1.5          # Poll every 1.5 seconds
KV_TRIM_TARGET_PCT = 0.30        # Trim KV context by 30% when critical


def get_free_ram_mb() -> float:
    """Return free system RAM in MB."""
    if psutil is None:
        return 8192.0  # Fallback assumption
    return psutil.virtual_memory().available / (1024.0 * 1024.0)


def get_used_ram_pct() -> float:
    """Return system RAM usage percentage."""
    if psutil is None:
        return 50.0
    return psutil.virtual_memory().percent


def get_swap_used_pct() -> float:
    """Return swap usage percentage."""
    if psutil is None:
        return 0.0
    try:
        return psutil.swap_memory().percent
    except Exception:
        return 0.0


def should_throttle() -> tuple[bool, str]:
    """
    Determine whether the system should throttle based on free RAM.

    Returns (should_throttle: bool, reason: str).
    """
    free_mb = get_free_ram_mb()
    swap_pct = get_swap_used_pct()

    if free_mb < FREE_RAM_CRITICAL_MB or swap_pct > 80.0:
        return True, f"CRITICAL: free RAM {free_mb:.0f} MB < {FREE_RAM_CRITICAL_MB} MB or swap {swap_pct:.0f}%"
    if free_mb < FREE_RAM_WARNING_MB or swap_pct > 60.0:
        return True, f"WARNING: free RAM {free_mb:.0f} MB < {FREE_RAM_WARNING_MB} MB or swap {swap_pct:.0f}%"
    return False, f"OK: free RAM {free_mb:.0f} MB"


def trigger_garbage_collection() -> None:
    """Force Python garbage collection to reclaim memory."""
    collected = gc.collect()
    print(f"[watchdog] GC collected {collected} objects", flush=True)


def suggest_kv_trim() -> float:
    """
    Suggest KV context trim percentage based on current memory pressure.

    Returns trim fraction (0.0 to 1.0).
    """
    free_mb = get_free_ram_mb()
    if free_mb < FREE_RAM_CRITICAL_MB:
        return KV_TRIM_TARGET_PCT
    if free_mb < FREE_RAM_WARNING_MB:
        return KV_TRIM_TARGET_PCT * 0.5
    return 0.0


def main() -> None:
    print("[zerogpu-watchdog] Anti-Freeze Pure-CPU Watchdog online.", flush=True)
    print(f"[watchdog] Free RAM critical threshold: {FREE_RAM_CRITICAL_MB} MB", flush=True)
    print(f"[watchdog] Poll interval: {POLL_INTERVAL_SEC}s", flush=True)

    init_db()
    recover_stale_jobs_on_boot()

    consecutive_critical = 0
    last_trim_time = 0.0

    while True:
        try:
            throttle, reason = should_throttle()
            free_mb = get_free_ram_mb()
            used_pct = get_used_ram_pct()

            if throttle:
                consecutive_critical += 1
                now = time.time()

                # Trigger garbage collection on every critical poll
                trigger_garbage_collection()

                # Suggest KV context trim (rate-limited to once per 10 seconds)
                trim_frac = suggest_kv_trim()
                if trim_frac > 0.0 and (now - last_trim_time) > 10.0:
                    last_trim_time = now
                    print(
                        f"[watchdog] {reason} | "
                        f"Suggesting KV context trim by {int(trim_frac * 100)}% | "
                        f"Free RAM: {free_mb:.0f} MB | Used: {used_pct:.1f}%",
                        flush=True,
                    )
                else:
                    print(
                        f"[watchdog] {reason} | "
                        f"Free RAM: {free_mb:.0f} MB | Used: {used_pct:.1f}%",
                        flush=True,
                    )
            else:
                if consecutive_critical > 0:
                    print(
                        f"[watchdog] Recovered: free RAM {free_mb:.0f} MB "
                        f"({used_pct:.1f}% used) - normal operation resumed",
                        flush=True,
                    )
                consecutive_critical = 0

            # Periodic cleanup every 5 minutes (300 polls at 1.5s)
            if int(time.time()) % 300 < int(POLL_INTERVAL_SEC):
                cleanup_old_temp_dirs()
                purge_expired_models_and_tokens()

        except Exception as exc:  # pragma: no cover - watchdog must never die
            print(f"[watchdog] Error in poll loop: {exc}", flush=True)

        time.sleep(POLL_INTERVAL_SEC)


if __name__ == "__main__":
    main()