"""Resource policy shared by the semantic reviewer, the UI and the job server."""
from __future__ import annotations

import math

MIN_LOCAL_JUDGE_RAM_GIB = 3.0


def available_review_memory_gib() -> float | None:
    try:
        import psutil
        available = float(psutil.virtual_memory().available) / (1024 ** 3)
    except Exception:
        return None
    return available if math.isfinite(available) and available >= 0 else None


def review_memory_ready(available: float | None) -> bool:
    return available is not None and math.isfinite(available) and available >= MIN_LOCAL_JUDGE_RAM_GIB
