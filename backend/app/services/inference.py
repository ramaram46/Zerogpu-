"""Alias module re-exporting pure-CPU mmap & RPC swarm inference functions."""
from .inference_engine import (  # noqa: F401
    LRUModelCache,
    evaluate_model_ram_routing,
    model_cache,
    run_chat_completion_stream,
    run_chat_completion_sync,
)
