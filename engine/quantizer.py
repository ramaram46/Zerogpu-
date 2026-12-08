"""Thin compatibility wrapper delegating to engine.compressor."""
from .compressor import (  # noqa: F401
    compress_model,
    quantize_model,
    slugify_model,
    validate_hf_repo,
    main,
)

if __name__ == "__main__":
    main()
