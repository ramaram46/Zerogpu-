#!/usr/bin/env python3
"""
ZeroGPU Pure-CPU Background Watchdog (/scripts/worker_watchdog.py)
Managed by supervisord alongside FastAPI and Nginx.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import init_db  # noqa: E402
from app.services.worker_watchdog import (  # noqa: E402
    cleanup_old_temp_dirs,
    purge_expired_models_and_tokens,
    recover_stale_jobs_on_boot,
)


def main() -> None:
    print("[zerogpu-watchdog] Pure-CPU 7-day retention & orphan watchdog online.", flush=True)
    init_db()
    recover_stale_jobs_on_boot()
    while True:
        cleanup_old_temp_dirs()
        purge_expired_models_and_tokens()
        time.sleep(300)


if __name__ == "__main__":
    main()
