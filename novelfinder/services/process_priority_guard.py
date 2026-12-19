"""Lowers this process's OS scheduling priority so NovelFinder's background
work yields to the user's other programs, and caps thread pools used by
numeric libraries (numpy/torch/onnxruntime) to avoid oversubscription."""
from __future__ import annotations

import os
from typing import Any

try:
    import psutil
except ImportError:
    psutil = None  # type: ignore


def apply_background_priority() -> dict[str, Any]:
    if psutil is None:
        return {"ok": False, "reason": "psutil indisponível"}
    try:
        process = psutil.Process()
        if os.name == "nt":
            process.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        else:
            process.nice(10)
        return {"ok": True, "platform": os.name}
    except Exception as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}


def safe_thread_environment(worker_count: int) -> dict[str, Any]:
    worker_count = max(1, int(worker_count))
    applied: dict[str, str] = {}
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ.setdefault(var, str(worker_count))
        applied[var] = os.environ[var]
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    applied["TOKENIZERS_PARALLELISM"] = os.environ["TOKENIZERS_PARALLELISM"]
    return {"ok": True, "applied": applied}
