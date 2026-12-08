"""
ZeroGPU Single-Job FIFO Queue (/backend/app/services/job_queue.py)
Strict single-worker FIFO queue so concurrent compression jobs never exhaust pure-CPU RAM.
"""

from .compression_worker import (  # noqa: F401
    CompressionQueueItem,
    JobLogBroker,
    job_broker,
    run_compression_job,
)
