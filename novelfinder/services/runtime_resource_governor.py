"""Real-time CPU/GPU resource guard: policy persistence, live snapshots, and
the global VRAM admission gate (resource_lease) that GPU-classified job
lanes wait on before starting synthesis/FFmpeg work.

Two related-but-distinct systems live in this codebase: this module is
NovelFinder's own worker-count/hard-cap policy and admission gate; the
separate novelfinder.services.system_safety_supervisor tracks independent
machine-wide CPU/RAM/GPU pressure for the "Freios e Contrapesos" panel, and
novelfinder.services.resource_budget_manager layers a second, dynamic
per-call budget on top of this module's coarse worker caps.
"""
from __future__ import annotations

import itertools
import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterator, Optional

try:
    import psutil
except ImportError:
    psutil = None  # type: ignore


ROOT = Path(__file__).resolve().parents[2]


def _root(root: Any = None) -> Path:
    return Path(root).resolve() if root else ROOT


# ── policy ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ResourceGuardPolicy:
    enabled: bool = True
    cpu_hard_cap_percent: int = 90
    cpu_start_threshold_percent: int = 70
    cpu_resume_threshold_percent: int = 60
    gpu_soft_temperature_c: int = 80
    gpu_hard_temperature_c: int = 88
    max_cpu_workers: int = 2
    max_network_workers: int = 4
    max_ffmpeg_workers: int = 1
    max_gpu_workers: int = 1


def _policy_path(root: Any = None) -> Path:
    return _root(root) / "data" / "config" / "resource_guard_policy.json"


def load_policy(root: Any = None) -> ResourceGuardPolicy:
    """Values of the wrong type (a switch written as text, a number as text)
    fall back to the default instead of being coerced."""
    from novelfinder.services.settings_file_guard import read_object, typed_values

    raw, _problem = read_object(_policy_path(root))
    good, _refused = typed_values(raw or {}, asdict(ResourceGuardPolicy()))
    return ResourceGuardPolicy(**good)


def save_policy(root: Any = None, **updates: Any) -> ResourceGuardPolicy:
    """Explicit save: an existing file that cannot be read is left untouched
    (SettingsFileError); unknown keys in it are kept."""
    from novelfinder.services.settings_file_guard import update_or_refuse

    allowed = asdict(ResourceGuardPolicy())
    values = update_or_refuse(_policy_path(root), allowed, {k: v for k, v in updates.items() if k in allowed})
    return ResourceGuardPolicy(**values)


def install_resource_guard(root: Any = None) -> dict[str, Any]:
    policy = load_policy(root)
    return {"ok": True, "policy": policy, "windows_cpu_cap": {"applied": False}}


# ── worker-count admission (local, in-process) ───────────────────────────────

def safe_worker_limits(
    requested_cpu: int = 1,
    requested_network: int = 1,
    requested_gpu: int = 1,
    requested_ffmpeg: int = 1,
    root: Any = None,
) -> dict[str, int]:
    policy = load_policy(root)
    cpu_count = os.cpu_count() or 4
    return {
        "cpu": max(1, min(int(requested_cpu), int(policy.max_cpu_workers), cpu_count)),
        "network": max(1, min(int(requested_network), int(policy.max_network_workers))),
        "gpu": max(1, min(int(requested_gpu), int(policy.max_gpu_workers))),
        "ffmpeg": max(1, min(int(requested_ffmpeg), int(policy.max_ffmpeg_workers))),
    }


_GPU_RESOURCE_KEYS = {"gpu", "cuda", "kokoro", "chatterbox", "xtts", "torch_gpu", "neural_gpu", "whisper_gpu"}


def _is_gpu_lane(key: str) -> bool:
    """All GPU aliases (including device-suffixed gpu:0/cuda:0) share one lane."""
    return key in _GPU_RESOURCE_KEYS or key.split(":", 1)[0] in _GPU_RESOURCE_KEYS


def _lane_for(key: str) -> str:
    return "gpu" if _is_gpu_lane(key) else key


def _adaptive_resource_for_pressure(resource: str, root: Any = None) -> tuple[str, dict[str, Any]]:
    key = str(resource or "cpu").strip().casefold()
    if not _is_gpu_lane(key):
        return key, {"reason": "not_gpu_lane"}
    policy = load_policy(root)
    snapshot = resource_snapshot(root)
    gpu = snapshot.get("gpu") or {}
    temp = gpu.get("temperature_c")
    if temp is not None and temp >= policy.gpu_soft_temperature_c:
        return "cpu", {"reason": "gpu_thermal_pressure", "temperature_c": temp}
    return key, {"reason": "no_pressure"}


# ── global VRAM admission gate ────────────────────────────────────────────────

class ResourceGuardPause(Exception):
    def __init__(self, message: str = "", *, resource: str = "", retry_after_seconds: Optional[float] = None) -> None:
        self.resource = resource
        self.retry_after_seconds = retry_after_seconds
        super().__init__(message or f"RESOURCE_GUARD_PAUSE: recursos insuficientes para '{resource or 'recurso'}'")


_semaphore_lock = threading.Lock()
_semaphores: dict[str, Any] = {}


class _AdmissionPool:
    """One shared lane whose limit is read from the current policy per caller.

    A fixed-size semaphore cannot honour a policy limit that changes while
    leases are held: raising the limit must admit one more lease and lowering
    it must block the next one, without replacing the pool (which would let
    old and new holders overlap past either limit).
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._active = 0

    def acquire(self, *, limit: int, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._condition:
            while self._active >= max(1, int(limit)):
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return False
                self._condition.wait(remaining)
            self._active += 1
            return True

    def release(self) -> None:
        with self._condition:
            self._active = max(0, self._active - 1)
            self._condition.notify_all()


def _semaphore_for(key: str, policy: ResourceGuardPolicy) -> _AdmissionPool:
    lane = _lane_for(key)
    with _semaphore_lock:
        pool = _semaphores.get(lane)
        if pool is None:
            pool = _AdmissionPool()
            _semaphores[lane] = pool
        return pool


_leases_lock = threading.Lock()
_active_leases: dict[int, dict[str, Any]] = {}
_lease_seq = itertools.count(1)


@contextmanager
def resource_lease(
    resource: str,
    *,
    owner: str = "",
    root: Any = None,
    timeout: float = 90.0,
    progress: Any = None,
    recovery_wait: bool = True,
) -> Iterator[dict[str, Any]]:
    key = str(resource or "cpu").strip().casefold()
    policy = load_policy(root)
    semaphore = _semaphore_for(key, policy)
    deadline = time.monotonic() + max(0.0, float(timeout))
    gpu_lane = _is_gpu_lane(key)

    def _gpu_temperature(*, force: bool = False) -> Any:
        gpu = resource_snapshot(root, force=force).get("gpu") or {}
        return gpu.get("temperature_c")

    if recovery_wait and gpu_lane:
        # Fail closed even at timeout=0: a hot GPU never enters the lane.
        while True:
            temp = _gpu_temperature()
            if temp is None or temp < policy.gpu_soft_temperature_c:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                raise ResourceGuardPause(resource=key, retry_after_seconds=5.0)
            if progress:
                try:
                    progress(f"Aguardando GPU esfriar ({temp:.0f}°C)...", 0.0)
                except Exception:
                    pass
            time.sleep(min(2.0, remaining))

    limit = int(policy.max_gpu_workers) if gpu_lane else max(1, os.cpu_count() or 4)
    remaining = max(0.0, deadline - time.monotonic())
    if not semaphore.acquire(limit=limit, timeout=remaining):
        raise ResourceGuardPause(resource=key, retry_after_seconds=5.0)

    lease_id = next(_lease_seq)
    lease = {"allowed": True, "resource": key, "owner": str(owner or ""), "vram_gate": True, "granted_at": time.time()}
    try:
        if recovery_wait and gpu_lane:
            # Fresh measurement after any admission wait: heat that arrived
            # while queued (or a probe failure) releases the slot again.
            temp = _gpu_temperature(force=True)
            if temp is not None and temp >= policy.gpu_soft_temperature_c:
                raise ResourceGuardPause(resource=key, retry_after_seconds=5.0)
        with _leases_lock:
            _active_leases[lease_id] = lease
        yield lease
    finally:
        with _leases_lock:
            _active_leases.pop(lease_id, None)
        semaphore.release()


def wait_for_headroom(root: Any = None, *, resource: str = "gpu", timeout: float = 60.0, poll_interval: float = 1.0) -> bool:
    policy = load_policy(root)
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        gpu = resource_snapshot(root).get("gpu") or {}
        temp = gpu.get("temperature_c")
        if temp is None or temp < policy.gpu_soft_temperature_c:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(max(0.05, poll_interval))


# ── snapshots ──────────────────────────────────────────────────────────────

_SNAPSHOT_CACHE_SECONDS = 1.0
_snapshot_lock = threading.Lock()
_snapshot_cache: Optional[tuple[float, dict[str, Any], int]] = None
_snapshot_sequence = itertools.count()
_snapshot_inflight: Optional[Future[dict[str, Any]]] = None
_cpu_ewma: Optional[float] = None
_gpu_util_ewma: Optional[float] = None
_gpu_temp_ewma: Optional[float] = None
_EWMA_ALPHA = 0.3


def _ewma(previous: Optional[float], new_value: Optional[float]) -> Optional[float]:
    if new_value is None:
        return previous
    if previous is None:
        return new_value
    return _EWMA_ALPHA * new_value + (1 - _EWMA_ALPHA) * previous


def _gpu_raw() -> dict[str, Any]:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu,memory.total,memory.used,memory.free",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=1.5,
        )
        if result.returncode == 0 and result.stdout.strip():
            util, temp, total, used, free = (float(p.strip()) for p in result.stdout.strip().splitlines()[0].split(","))
            return {"available": True, "utilization_percent": util, "temperature_c": temp,
                     "memory_total_mb": total, "memory_used_mb": used, "memory_free_mb": free}
    except Exception:
        pass
    return {"available": False, "utilization_percent": None, "temperature_c": None,
             "memory_total_mb": None, "memory_used_mb": None, "memory_free_mb": None}


def _sample_machine() -> dict[str, Any]:
    cpu_percent = psutil.cpu_percent(interval=0.1) if psutil else 0.0
    ram_percent = psutil.virtual_memory().percent if psutil else 0.0
    gpu_raw = _gpu_raw()

    gpu = {
        "available": gpu_raw.get("available", False),
        "memory_total_mb": gpu_raw.get("memory_total_mb"),
        "memory_used_mb": gpu_raw.get("memory_used_mb"),
        "memory_free_mb": gpu_raw.get("memory_free_mb"),
        "utilization_percent": gpu_raw.get("utilization_percent"),
        "temperature_c": gpu_raw.get("temperature_c"),
    }
    return {
        "cpu_percent": cpu_percent,
        "ram_percent": ram_percent,
        "gpu_memory_free_mb": gpu.get("memory_free_mb"),
        "gpu": gpu,
        "at": time.time(),
    }


def _machine_snapshot(*, force: bool) -> dict[str, Any]:
    """Coalesce concurrent readers without extending the sample's freshness."""
    global _snapshot_cache, _snapshot_inflight
    global _cpu_ewma, _gpu_util_ewma, _gpu_temp_ewma
    with _snapshot_lock:
        now = time.monotonic()
        if not force and _snapshot_cache is not None and now - _snapshot_cache[0] < _SNAPSHOT_CACHE_SECONDS:
            return _snapshot_cache[1]
        owner = force or _snapshot_inflight is None
        if owner:
            sequence = next(_snapshot_sequence)
            future: Future[dict[str, Any]] = Future()
            if not force:
                _snapshot_inflight = future
        else:
            future = _snapshot_inflight
    if not owner:
        assert future is not None
        return future.result()
    try:
        sample = _sample_machine()
        with _snapshot_lock:
            # Windows monotonic() can assign the same tick to two starts.
            # Only a newer sample may advance the shared moving averages.
            if _snapshot_cache is not None and sequence < _snapshot_cache[2]:
                sample["cpu_ewma_percent"] = _cpu_ewma
                sample["gpu"]["utilization_ewma_percent"] = _gpu_util_ewma
                sample["gpu"]["temperature_ewma_c"] = _gpu_temp_ewma
            else:
                gpu = sample["gpu"]
                _cpu_ewma = _ewma(_cpu_ewma, sample["cpu_percent"])
                _gpu_util_ewma = _ewma(_gpu_util_ewma, gpu["utilization_percent"])
                _gpu_temp_ewma = _ewma(_gpu_temp_ewma, gpu["temperature_c"])
                sample["cpu_ewma_percent"] = _cpu_ewma
                gpu["utilization_ewma_percent"] = _gpu_util_ewma
                gpu["temperature_ewma_c"] = _gpu_temp_ewma
                _snapshot_cache = (now, sample, sequence)
            if _snapshot_inflight is future:
                _snapshot_inflight = None
    except BaseException as exc:
        with _snapshot_lock:
            if _snapshot_inflight is future:
                _snapshot_inflight = None
        future.set_exception(exc)
        raise
    future.set_result(sample)
    return sample


def resource_snapshot(project_root: Any = None, *, force: bool = False) -> dict[str, Any]:
    sample = _machine_snapshot(force=force)
    # Disk space belongs to the caller's volume. Never share mutable GPU
    # diagnostics or a disk value across callers, including on cache hits.
    try:
        free_disk_gb = round(shutil.disk_usage(_root(project_root)).free / (1024 ** 3), 1)
    except Exception:
        free_disk_gb = None
    return {**sample, "gpu": dict(sample["gpu"]), "free_disk_gb": free_disk_gb}


def resource_guard_diagnostics(project_root: Any = None) -> dict[str, Any]:
    policy = load_policy(project_root)
    snapshot = resource_snapshot(project_root)
    with _leases_lock:
        active_leases = list(_active_leases.values())
    capacities = {
        "cpu_count": (psutil.cpu_count(logical=True) if psutil else 1) or 1,
        "ram_total_gb": round((psutil.virtual_memory().total / (1024 ** 3)) if psutil else 0.0, 1),
        "cpu": int(policy.max_cpu_workers),
        "ffmpeg": int(policy.max_ffmpeg_workers),
        "gpu": int(policy.max_gpu_workers),
    }
    return {"capacities": capacities, "active_leases": active_leases, "active_waits": [], "snapshot": snapshot, "at": time.time()}
