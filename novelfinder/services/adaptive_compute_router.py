"""Read-only diagnostics for adaptive CPU/GPU routing, plus a pure decision
function for whether a GPU-heavy task should run locally, on a recommended
Runpod GPU, or be blocked pending human approval."""
from __future__ import annotations

import shutil
import subprocess
from typing import Any, Optional


def _cuda_available() -> bool:
    """UI-safe CUDA probe without importing PyTorch."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=1.5,
        )
        return bool(result.returncode == 0 and result.stdout.strip())
    except Exception:
        return False


def _nvenc_available() -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    try:
        result = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=3)
        return "nvenc" in result.stdout.casefold()
    except Exception:
        return False


def _gpu_utilization() -> dict[str, Any]:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=1.5,
        )
        if result.returncode == 0 and result.stdout.strip():
            util_text, temp_text = (part.strip() for part in result.stdout.strip().splitlines()[0].split(","))
            return {"available": True, "util_percent": float(util_text), "temp_c": float(temp_text)}
    except Exception:
        pass
    return {"available": False, "util_percent": 0.0, "temp_c": None}


def diagnostics(*, probe_nvenc: bool = False) -> dict[str, Any]:
    return {
        "cuda_available": _cuda_available(),
        "nvenc_available": _nvenc_available() if probe_nvenc else None,
        "nvenc_probe_deferred": not probe_nvenc,
        "gpu": _gpu_utilization(),
    }


_CPU_HEAVY_RESOURCES = {"cpu", "analysis", "translation", "research", "scene"}


def choose_resource(resource: str, cpu_pressure: bool = False) -> dict[str, Any]:
    """Offload a CPU-heavy resource key to GPU when the system is under CPU
    pressure and a CUDA device is actually available; otherwise keep it put."""
    key = str(resource or "cpu").strip().casefold()
    if not cpu_pressure or key not in _CPU_HEAVY_RESOURCES or not _cuda_available():
        return {"requested": key, "selected": key, "offloaded": False, "reason": "sem alternativa disponível" if cpu_pressure else "sem pressão"}
    return {"requested": key, "selected": "gpu", "offloaded": True, "reason": "cpu_pressure_offload_to_gpu"}


def route_task(
    task: dict[str, Any],
    local_resource_profile: dict[str, Any],
    runpod_market: Optional[dict[str, Any]] = None,
    cloud_policy: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    required_vram_gb = float(task.get("required_vram_gb") or 0)
    requires_gpu = bool(task.get("requires_gpu"))
    local_vram_gb = float((local_resource_profile or {}).get("vram_gb") or 0)

    if not requires_gpu or local_vram_gb >= required_vram_gb:
        return {"route": "LOCAL", "candidate": None, "pod_creation_authorized": False, "cloud_spend_authorized": False}

    cloud_policy = cloud_policy or {}
    if not cloud_policy.get("runpod_allowed"):
        return {"route": "BLOCKED_REQUIRES_APPROVAL", "candidate": None, "pod_creation_authorized": False, "cloud_spend_authorized": False}

    max_price = float(cloud_policy.get("max_runpod_usd_hour") or 0.0)
    priced = list((runpod_market or {}).get("priced") or [])
    eligible = [
        item for item in priced
        if isinstance(item, dict)
        and float(item.get("vram_gb") or 0) >= required_vram_gb
        and float(item.get("lowest_price_usd_hour") or float("inf")) <= max_price
    ]
    if not eligible:
        return {"route": "BLOCKED_REQUIRES_APPROVAL", "candidate": None, "pod_creation_authorized": False, "cloud_spend_authorized": False}

    eligible.sort(key=lambda item: float(item.get("lowest_price_usd_hour") or float("inf")))
    candidate = eligible[0]
    return {
        "route": "RUNPOD_RECOMMENDATION",
        "candidate": candidate,
        "pod_creation_authorized": not bool(cloud_policy.get("human_approval")),
        "cloud_spend_authorized": True,
    }
