"""Shared admission for participating background services and durable dispatch.

This is an inter-process lease and adaptive admission check, not a Windows CPU
or RAM hard cap. Synchronous callers which do not acquire this lease are outside
its exclusion contract.
"""
from __future__ import annotations

from contextlib import contextmanager, closing
import math
from pathlib import Path
import sqlite3
import time
from typing import Any, Iterator

from filelock import FileLock, Timeout

LEASE_NAME = "local_inference.lock"


@contextmanager
def shared_inference_lease(root: Path | str) -> Iterator[bool]:
    path = Path(root) / "data" / "runtime" / LEASE_NAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = FileLock(str(path), timeout=0)
        lock.acquire()
    except (Timeout, OSError):
        yield False
        return
    try:
        yield True
    finally:
        lock.release()


def pipeline_activity(root: Path | str) -> dict[str, Any]:
    """Read both durable jobs and direct activity; uncertainty defers work."""
    root = Path(root)
    checks = (
        (root / "data/job_server/jobs.sqlite",
         "SELECT 1 FROM jobs WHERE state IN ('queued','running','waiting_resource') LIMIT 1", ()),
        (root / "data/runtime_activity.sqlite",
         "SELECT 1 FROM activity WHERE state IN ('running','active','processing') AND updated_at>=? LIMIT 1",
         (time.time() - 90.0,)),
    )
    for path, query, parameters in checks:
        if not path.is_file():
            return {"busy": True, "known": False, "reason": "activity_store_missing"}
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25)) as conn:
                conn.execute("PRAGMA query_only=ON")
                if conn.execute(query, parameters).fetchone():
                    return {"busy": True, "known": True, "reason": "pipeline_active_or_queued"}
        except (sqlite3.Error, OSError):
            return {"busy": True, "known": False, "reason": "activity_store_unreadable"}
    return {"busy": False, "known": True, "reason": "pipeline_idle"}


def measured_resources(root: Path | str) -> dict[str, Any]:
    from novelfinder.services.runtime_resource_governor import resource_snapshot
    resources = dict(resource_snapshot(root, force=True))
    try:
        import psutil
        memory = psutil.virtual_memory()
        resources["ram_available_gb"] = memory.available / (1024 ** 3)
        resources["ram_percent"] = memory.percent
    except (ImportError, OSError):
        resources["ram_available_gb"] = None
    return resources


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def resource_admission(resources: dict[str, Any], settings: dict[str, Any], *,
                       inference: bool = False) -> dict[str, Any]:
    cpu = _finite(resources.get("cpu_ewma_percent"))
    if cpu is None:
        cpu = _finite(resources.get("cpu_percent"))
    ram = _finite(resources.get("ram_available_gb"))
    ram_percent = _finite(resources.get("ram_percent"))
    cpu_limit = min(70.0, max(10.0, _finite(settings.get("max_cpu_percent")) or 70.0))
    minimum_ram = 8.0 if inference else 2.0
    reason = ""
    if cpu is None or ram is None or ram_percent is None:
        reason = "resource_measurement_unavailable"
    elif cpu > cpu_limit:
        reason = "cpu_pressure"
    elif ram < minimum_ram or ram_percent > 88.0:
        reason = "ram_pressure"
    gpu = resources.get("gpu") or {}
    if not reason and gpu.get("available"):
        utilization = _finite(gpu.get("utilization_ewma_percent"))
        if utilization is None:
            utilization = _finite(gpu.get("utilization_percent"))
        temperature = _finite(gpu.get("temperature_ewma_c"))
        if temperature is None:
            temperature = _finite(gpu.get("temperature_c"))
        limit = min(74.0, max(55.0, _finite(settings.get("max_gpu_temperature_c")) or 74.0))
        gpu_limit = min(65.0, max(10.0, _finite(settings.get("max_gpu_utilization")) or 65.0))
        if temperature is not None and temperature > limit:
            reason = "gpu_temperature"
        elif inference and settings.get("use_gpu") and (utilization is None or utilization > gpu_limit):
            reason = "gpu_pressure"
    return {"allowed": not reason, "reason": reason or "resources_admitted",
            "cpu_percent": cpu, "cpu_limit": cpu_limit, "ram_available_gb": ram,
            "minimum_ram_gb": minimum_ram, "hard_cap": False}


def cooldown_seconds(settings: dict[str, Any]) -> float:
    profile = str(settings.get("profile") or "balanced")
    default = {"light": 900.0, "balanced": 600.0, "aggressive": 300.0}.get(profile, 600.0)
    requested = _finite(settings.get("work_cooldown_seconds"))
    return max(300.0, min(3600.0, requested if requested is not None else default))
