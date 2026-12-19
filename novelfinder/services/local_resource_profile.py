"""Local GPU/VRAM detection for the adaptive resource panel."""
from __future__ import annotations

import subprocess
from typing import Any


def get_local_resource_profile() -> dict[str, Any]:
    """Best-effort GPU profile without importing PyTorch into the UI process."""
    try:
        output = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if output.returncode == 0 and output.stdout.strip():
            name, mem_mib = output.stdout.strip().splitlines()[0].split(",")
            return {
                "gpu_name": name.strip(),
                "vram_gb": round(float(mem_mib.strip()) / 1024, 1),
            }
    except Exception:
        pass
    return {}
