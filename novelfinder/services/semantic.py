"""Semantic reranking availability check."""
from __future__ import annotations

import importlib.util


def semantic_available() -> bool:
    """Return True if sentence-transformers is importable."""
    return importlib.util.find_spec("sentence_transformers") is not None
