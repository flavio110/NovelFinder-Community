from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import os
from typing import Any


NEURAL_WORKERS_VERSION = "1.0.0"


def worker_plan(*, gpu_free_mb: int = 0, cpu_count: int | None = None, profile: str = "balanced") -> dict[str, Any]:
    cpus = max(1, int(cpu_count or os.cpu_count() or 2))
    mode = str(profile or "balanced").casefold()
    tts = min(4 if mode == "turbo" else 2, max(1, cpus // 3))
    neural = 1 if int(gpu_free_mb or 0) >= 1800 else 0
    return {
        "version": NEURAL_WORKERS_VERSION,
        "tts_workers": tts,
        "neural_workers": neural,
        "download_fragments": 1,
        "heavy_serialized": True,
    }

