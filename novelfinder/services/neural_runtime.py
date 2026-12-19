from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import importlib.util
from typing import Any


NEURAL_RUNTIME_VERSION = "1.0.0-hf2"


def neural_capability_registry() -> dict[str, Any]:
    modules = {
        name: importlib.util.find_spec(name) is not None
        for name in ("torch", "speechbrain", "librosa", "faster_whisper", "cv2")
    }
    gpu = False  # runtime capability: conservative until torch proves CUDA is available
    free_mb = 0
    try:
        import torch

        gpu = bool(torch.cuda.is_available())
        if gpu:
            free_bytes, _ = torch.cuda.mem_get_info()
            free_mb = int(free_bytes // (1024 * 1024))
    except Exception:
        pass
    return {
        "version": NEURAL_RUNTIME_VERSION,
        "modules": modules,
        "gpu_available": gpu,
        "gpu_free_mb": free_mb,
        "heavy_ready": bool(gpu and free_mb >= 1800),
    }

