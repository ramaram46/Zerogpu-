from __future__ import annotations

import asyncio
import queue
import re
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncGenerator, Optional

from ..config import settings
from ..database import SessionLocal
from ..models import CompressedModel
from .inference_engine import model_cache

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_HF_TOKEN_REDACT_RE = re.compile(r"hf_[A-Za-z0-9]{8,}")


def _redact_secrets(text: str) -> str:
    if not text:
        return text
    return _HF_TOKEN_REDACT_RE.sub("hf_***REDACTED***", text)


@dataclass
class CompressionQueueItem:
    model_id: int
    user_id: int
    hf_repo_id: str
    quant_type: str
    hf_token: Optional[str] = None


class JobLogBroker:
    """In-process pub/sub log broker + strict Single-Worker FIFO Queue for OOM-safe compression."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._logs: dict[int, list[dict]] = {}
        self._subscribers: dict[int, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = {}
        self._finished: set[int] = set()
        self._fifo_queue: queue.Queue[CompressionQueueItem] = queue.Queue()
        self._active_model_id: Optional[int] = None
        self._worker_started = False

    def ensure_worker_started(self) -> None:
        with self._lock:
            if self._worker_started:
                return
            self._worker_started = True
            t = threading.Thread(
                target=self._fifo_worker_loop,
                name="zerogpu-single-fifo-compressor",
                daemon=True,
            )
            t.start()

    def is_busy(self) -> bool:
        with self._lock:
            return self._active_model_id is not None or not self._fifo_queue.empty()

    def queue_depth(self) -> int:
        return self._fifo_queue.qsize()

    def append_log(self, model_id: int, line: str, kind: str = "log") -> None:
        safe_line = _redact_secrets(line)
        entry = {
            "ts": datetime.now(timezone.utc).strftime("%H:%M:%S"),
            "type": kind,
            "message": safe_line,
        }
        with self._lock:
            buf = self._logs.setdefault(model_id, [])
            buf.append(entry)
            if len(buf) > 600:
                del buf[:100]
            subs = list(self._subscribers.get(model_id, []))

        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, entry)
            except Exception:
                pass

    def mark_finished(
        self, model_id: int, status: str, payload: dict | None = None
    ) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).strftime("%H:%M:%S"),
            "type": "done",
            "status": status,
            "model": payload or {},
            "message": f"Compression finished with status: {status}",
        }
        with self._lock:
            self._finished.add(model_id)
            buf = self._logs.setdefault(model_id, [])
            buf.append(entry)
            subs = list(self._subscribers.get(model_id, []))

        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, entry)
            except Exception:
                pass

    def reset(self, model_id: int) -> None:
        with self._lock:
            self._logs.pop(model_id, None)
            self._finished.discard(model_id)
            self._subscribers.pop(model_id, None)

    def get_logs(self, model_id: int) -> list[dict]:
        with self._lock:
            return list(self._logs.get(model_id, []))

    async def subscribe(self, model_id: int) -> AsyncGenerator[dict, None]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        with self._lock:
            history = list(self._logs.get(model_id, []))
            already_done = model_id in self._finished
            if not already_done:
                self._subscribers.setdefault(model_id, []).append((loop, q))

        try:
            for item in history:
                yield item
            if already_done:
                return
            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield item
                    if item.get("type") == "done":
                        break
                except asyncio.TimeoutError:
                    yield {
                        "type": "ping",
                        "ts": datetime.now(timezone.utc).strftime("%H:%M:%S"),
                    }
        finally:
            with self._lock:
                subs = self._subscribers.get(model_id, [])
                if (loop, q) in subs:
                    subs.remove((loop, q))

    def enqueue(self, item: CompressionQueueItem) -> int:
        """Enqueue a compression job into the single-worker FIFO queue."""
        self.ensure_worker_started()
        self.reset(item.model_id)
        ahead = self._fifo_queue.qsize() + (1 if self._active_model_id is not None else 0)
        if ahead > 0:
            self.append_log(
                item.model_id,
                f"[ZeroGPU] Added job #{item.model_id} ({item.hf_repo_id} · {item.quant_type}) to single-worker FIFO queue ({ahead} ahead).",
            )
        else:
            self.append_log(
                item.model_id,
                f"[ZeroGPU] Dispatched job #{item.model_id} ({item.hf_repo_id} · {item.quant_type}) to single-worker FIFO engine.",
            )
        self._fifo_queue.put(item)
        return ahead

    def _fifo_worker_loop(self) -> None:
        """Process compression jobs strictly one-at-a-time in FIFO order to prevent OOM."""
        while True:
            item = self._fifo_queue.get()
            with self._lock:
                self._active_model_id = item.model_id
            try:
                self._process_single_job(item)
            finally:
                with self._lock:
                    self._active_model_id = None
                self._fifo_queue.task_done()

    def _process_single_job(self, item: CompressionQueueItem) -> None:
        from engine.compressor import compress_model

        t0 = time.perf_counter()

        # Mark status=COMPRESSING in SQLite if it was QUEUED (or verify model wasn't deleted while queued)
        db = SessionLocal()
        try:
            rec = (
                db.query(CompressedModel)
                .filter(CompressedModel.id == item.model_id)
                .first()
            )
            if not rec:
                return
            if rec.status != "COMPRESSING":
                rec.status = "COMPRESSING"
                db.commit()
        finally:
            db.close()

        # Evict cached inference model from RAM during heavy quantization so RAM stays well within container limits
        if model_cache.max_models <= 1:
            for cached_path in list(model_cache._cache.keys()):
                model_cache.evict(cached_path)

        def _log_callback(line: str) -> None:
            self.append_log(item.model_id, line, kind="log")

        models_root = (
            Path("/data/models")
            if Path("/data/models").exists()
            else Path(settings.MODELS_DIR)
        )
        effective_token = (item.hf_token or "").strip() or settings.HF_TOKEN.strip() or None
        swarm_ram_mb = 0.0
        db_s = SessionLocal()
        try:
            from .cpu_swarm import get_online_swarm_summary
            swarm_ram_mb = float(get_online_swarm_summary(db_s).get("free_ram_mb") or 0.0)
        except Exception:
            swarm_ram_mb = 0.0
        finally:
            db_s.close()

        try:
            result = compress_model(
                hf_repo_id=item.hf_repo_id,
                quant_type=item.quant_type,
                user_id=item.user_id,
                models_root=models_root,
                hf_token=effective_token,
                swarm_free_ram_mb=swarm_ram_mb,
                run_bench=True,
                log_cb=_log_callback,
            )

            elapsed = round(time.perf_counter() - t0, 1)
            from .storage_sync import is_r2_configured, upload_gguf_to_r2

            if is_r2_configured() and result.get("file_path"):
                self.append_log(
                    item.model_id,
                    "[ZeroGPU] Syncing quantized .gguf artifact to Cloudflare R2 / S3 object storage...",
                )
                synced = upload_gguf_to_r2(result["file_path"], item.user_id)
                if synced:
                    self.append_log(item.model_id, "[ZeroGPU] R2 / S3 backup complete.")

            db = SessionLocal()
            try:
                rec = (
                    db.query(CompressedModel)
                    .filter(CompressedModel.id == item.model_id)
                    .first()
                )
                if rec:
                    rec.hf_repo_id = result["hf_repo_id"]
                    rec.quant_type = result.get("quant_type", rec.quant_type)
                    rec.file_path = result["file_path"]
                    rec.original_size_mb = result["original_size_mb"]
                    rec.compressed_size_mb = result["compressed_size_mb"]
                    rec.tokens_per_sec = result["tokens_per_sec"]
                    rec.prompt_per_sec = result["prompt_per_sec"]
                    rec.ram_mb = result["ram_mb"]
                    rec.cost_savings_pct = result["cost_savings_pct"]
                    rec.status = "READY"
                    rec.error_log = None
                    db.commit()
                    db.refresh(rec)
                    payload = {
                        "id": rec.id,
                        "hf_repo_id": rec.hf_repo_id,
                        "quant_type": rec.quant_type,
                        "original_size_mb": rec.original_size_mb,
                        "compressed_size_mb": rec.compressed_size_mb,
                        "tokens_per_sec": rec.tokens_per_sec,
                        "prompt_per_sec": rec.prompt_per_sec,
                        "ram_mb": rec.ram_mb,
                        "cost_savings_pct": rec.cost_savings_pct,
                        "status": rec.status,
                    }
                else:
                    payload = result
            finally:
                db.close()

            self.append_log(
                item.model_id,
                f"[ZeroGPU] Ready in {elapsed}s — /v1/chat/completions ({result['tokens_per_sec']:.2f} tok/s)",
            )
            self.mark_finished(item.model_id, "READY", payload)

        except Exception as exc:
            err_msg = _redact_secrets(str(exc))
            self.append_log(item.model_id, f"[ERROR] {err_msg}", kind="error")
            db = SessionLocal()
            try:
                rec = (
                    db.query(CompressedModel)
                    .filter(CompressedModel.id == item.model_id)
                    .first()
                )
                if rec:
                    rec.status = "FAILED"
                    rec.error_log = err_msg[:4000]
                    db.commit()
            finally:
                db.close()
            self.mark_finished(
                item.model_id,
                "FAILED",
                {"id": item.model_id, "status": "FAILED", "error_log": err_msg},
            )


job_broker = JobLogBroker()


async def run_compression_job(
    model_id: int,
    user_id: int,
    hf_repo_id: str,
    quant_type: str,
    hf_token: Optional[str] = None,
) -> None:
    """Backwards-compatible helper that enqueues into the single-worker FIFO queue."""
    job_broker.enqueue(
        CompressionQueueItem(
            model_id=model_id,
            user_id=user_id,
            hf_repo_id=hf_repo_id,
            quant_type=quant_type,
            hf_token=hf_token,
        )
    )
