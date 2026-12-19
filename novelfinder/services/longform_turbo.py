from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import json
import os
import time
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

VERSION = "A1.4.3-adaptive-edge"
_MKDIR_CACHE: set[str] = set()
NON_GPU_RESOURCES = {
    "edge", "network", "cpu", "ffmpeg", "piper", "sapi", "rhvoice", "remote",
    "io", "disk", "audio", "tts_cpu",
}
GPU_RESOURCES = {
    "gpu", "cuda", "kokoro", "chatterbox", "xtts", "torch_gpu", "neural_gpu", "whisper_gpu",
}


def _int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(str(os.getenv(name, default)).strip())
    except Exception:
        value = default
    return max(minimum, min(maximum, value))


def _bool_env(name: str, default: bool = False) -> bool:
    raw = str(os.getenv(name, "1" if default else "0") or "").strip().casefold()
    return raw in {"1", "true", "yes", "sim", "on"}


# LONGFORM_ADAPTIVE_EDGE_A143
# Edge TTS is network I/O. Scheduler may keep up to 3 ready workers, while this
# health gate dynamically controls actual simultaneous websocket synthesis.
_EDGE_COND = threading.Condition(threading.RLock())
_EDGE_STATE = {
    "active": 0,
    "limit": 2,
    "healthy_streak": 0,
    "transport_failures": 0,
    "cooldown_until": 0.0,
    "last_error": "",
    "updated_at": time.time(),
}


def _edge_gate_max() -> int:
    # Four concurrent websocket requests passed the production-host canary at
    # 1.577 utterances/s.  Keep the adaptive failure gate below: any transport
    # error still collapses the lane to one worker for the cooldown window.
    return _int_env("NOVELFINDER_LONGFORM_EDGE_MAX", 3, 1, 4)


def _edge_state_path() -> Path:
    root = derive_project_root()
    return root / "data" / "diagnostics" / "adaptive_edge_state_a143.json"


def _write_edge_state() -> None:
    try:
        target = _edge_state_path()
        _wes_pd = str(target.parent)
        if _wes_pd not in _MKDIR_CACHE:
            target.parent.mkdir(parents=True, exist_ok=True)
            _MKDIR_CACHE.add(_wes_pd)
        payload = dict(_EDGE_STATE)
        payload["version"] = "A1.4.3-adaptive-edge"
        payload["max_limit"] = _edge_gate_max()
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)
    except Exception:
        pass


def adaptive_edge_state() -> dict[str, Any]:
    with _EDGE_COND:
        return dict(_EDGE_STATE)


@contextmanager
def adaptive_edge_slot() -> Iterator[dict[str, Any]]:
    with _EDGE_COND:
        while True:
            now = time.time()
            if int(_EDGE_STATE["limit"]) <= 1 and now >= float(_EDGE_STATE["cooldown_until"]):
                # Re-open cautiously after the cooldown. A healthy streak can later
                # raise it to 3 without restarting the dubbing job.
                _EDGE_STATE["limit"] = min(2, _edge_gate_max())
                _EDGE_STATE["healthy_streak"] = 0
                _EDGE_STATE["transport_failures"] = 0
                _EDGE_STATE["updated_at"] = now
                _write_edge_state()
            if int(_EDGE_STATE["active"]) < max(1, int(_EDGE_STATE["limit"])):
                _EDGE_STATE["active"] = int(_EDGE_STATE["active"]) + 1
                _EDGE_STATE["updated_at"] = now
                break
            _EDGE_COND.wait(timeout=0.75)
        snapshot = dict(_EDGE_STATE)
    try:
        yield snapshot
    finally:
        with _EDGE_COND:
            _EDGE_STATE["active"] = max(0, int(_EDGE_STATE["active"]) - 1)
            _EDGE_STATE["updated_at"] = time.time()
            _EDGE_COND.notify_all()


def _edge_transport_error(exc: BaseException | str) -> bool:
    text = str(exc or "").casefold()
    signals = (
        "noaudioreceived", "no audio was received", "status code: 429", " 429",
        "status code: 503", " 503", "too many requests", "service unavailable",
        "timeout", "timed out", "websocket", "connection", "temporarily unavailable",
        "temporariamente_indisponivel",
    )
    return any(signal in text for signal in signals)


def note_edge_failure(exc: BaseException | str) -> dict[str, Any]:
    if not _edge_transport_error(exc):
        return adaptive_edge_state()
    with _EDGE_COND:
        now = time.time()
        _EDGE_STATE["transport_failures"] = int(_EDGE_STATE["transport_failures"]) + 1
        _EDGE_STATE["healthy_streak"] = 0
        _EDGE_STATE["last_error"] = (type(exc).__name__ + ": " + str(exc))[-900:]
        # One transport failure is enough to stop a thundering herd. The next calls
        # serialize for 90 s, preserving already completed TTS cache entries.
        _EDGE_STATE["limit"] = 1
        _EDGE_STATE["cooldown_until"] = max(float(_EDGE_STATE["cooldown_until"]), now + 90.0)
        _EDGE_STATE["updated_at"] = now
        _write_edge_state()
        _EDGE_COND.notify_all()
        return dict(_EDGE_STATE)


def note_edge_success() -> dict[str, Any]:
    with _EDGE_COND:
        now = time.time()
        _EDGE_STATE["healthy_streak"] = int(_EDGE_STATE["healthy_streak"]) + 1
        # A long healthy streak earns the configured deadline-mode capacity.
        if int(_EDGE_STATE["limit"]) >= 2 and int(_EDGE_STATE["healthy_streak"]) >= 24:
            _EDGE_STATE["limit"] = _edge_gate_max()
            _EDGE_STATE["transport_failures"] = 0
        _EDGE_STATE["updated_at"] = now
        _write_edge_state()
        _EDGE_COND.notify_all()
        return dict(_EDGE_STATE)
# LONGFORM_ADAPTIVE_EDGE_A143_END


def edge_worker_limit(config: Any, safe: dict[str, Any] | None = None) -> int:
    """Use the UI/network request while keeping a conservative Edge cap.

    Old behavior hard-coded Edge to 1 worker, making long videos serial even when
    Turbo requested more network workers. The cap can be adjusted without code
    changes through NOVELFINDER_LONGFORM_EDGE_MAX (1..4).
    """
    safe = safe or {}
    try:
        requested = max(1, int(getattr(config, "network_workers", 1) or 1))
    except Exception:
        requested = 1
    try:
        safe_network = policy_dynamic_value('dyn_097f1e02f49f9502d1d7df55', max(1, int(safe.get("network", requested) or requested)))
    except Exception:
        safe_network = policy_dynamic_value('dyn_553d3f7d5c4ba3369fcb6786', requested)
    cap = policy_dynamic_value('dyn_09a419f20a5487bcc5bf9857', _int_env("NOVELFINDER_LONGFORM_EDGE_MAX", 3, 1, 4))
    return max(1, min(requested, safe_network, cap))


def preserve_non_gpu_lane(requested: str, selected: str) -> str:
    """Never offload a CPU/network TTS lane to GPU just because CPU is busy."""
    req = str(requested or "cpu").strip().casefold()
    sel = str(selected or req).strip().casefold()
    if req in NON_GPU_RESOURCES:
        return req
    return sel


def resource_requires_vram(resource: str) -> bool:
    key = str(resource or "").strip().casefold()
    return key in GPU_RESOURCES or key.startswith("gpu") or key.startswith("cuda")


# LONGFORM_RESOURCE_LEASE_RECOVERY_WAIT_A145
@contextmanager
def scheduler_resource_lease(
    resource: str,
    *,
    owner: str = "",
    root: Path | str | None = None,
    timeout: float = 2.0,
    progress: Any = None,
recovery_wait: bool = True,
) -> Iterator[dict[str, Any]]:
    """Resource lease that does not make network/CPU TTS wait for free VRAM.

    JobScheduler already owns a bounded local semaphore per resource. For non-GPU
    jobs we keep that scheduler limit and avoid the global VRAM admission gate.
    GPU lanes still use the existing runtime_resource_governor unchanged.
    """
    key = str(resource or "cpu").strip().casefold()
    if not resource_requires_vram(key):
        yield {
            "allowed": True,
            "resource": key,
            "owner": str(owner or ""),
            "longform_non_gpu_lane": True,
            "vram_gate": False,
        }
        return
    from novelfinder.services.runtime_resource_governor import resource_lease as _base_resource_lease
    with _base_resource_lease(
        key,
        owner=owner,
        root=root,
        timeout=timeout,
        progress=progress,
        recovery_wait=recovery_wait,
    ) as lease:
        yield lease


def longform_chunk_minutes(duration_seconds: float) -> float:
    hours = max(0.0, float(duration_seconds or 0.0)) / 3600.0
    if hours >= 8.0:
        return 20.0
    if hours >= 4.0:
        return 15.0
    if hours >= 1.0:
        return 10.0
    return 5.0


def tune_dubbing_parameters(
    *,
    video_duration_seconds: float,
    backend: str,
    turbo_network_workers: int,
    turbo_cpu_workers: int,
    turbo_piper_workers: int,
    merge_gap_seconds: float,
    merge_max_chars: int,
    progressive_chunk_minutes: float,
    lip_sync_mode: str,
) -> dict[str, Any]:
    duration = max(0.0, float(video_duration_seconds or 0.0))
    hours = duration / 3600.0
    enabled = policy_dynamic_value('dyn_b7fbd18d3e37c311e192b28a', not _bool_env("NOVELFINDER_LONGFORM_TURBO_DISABLE", False))
    active = bool(enabled and hours >= 1.0)
    backend_key = str(backend or "").strip().casefold()

    if not active:
        return {
            "version": VERSION,
            "active": False,
            "duration_hours": round(hours, 3),
            "network_workers": max(1, int(turbo_network_workers or 1)),
            "cpu_workers": max(1, int(turbo_cpu_workers or 1)),
            "piper_workers": max(1, int(turbo_piper_workers or 1)),
            "merge_gap_seconds": max(0.0, float(merge_gap_seconds or 0.0)),
            "merge_max_chars": max(40, int(merge_max_chars or 40)),
            "merge_max_seconds": 10.0,
            "progressive_chunk_minutes": max(2.0, float(progressive_chunk_minutes or 5.0)),
            "lip_sync_mode": str(lip_sync_mode or "precise"),
        }

    edge_cap = policy_dynamic_value('dyn_daed880f8558371df9ff99d0', _int_env("NOVELFINDER_LONGFORM_EDGE_MAX", 3, 1, 4))
    requested_network = policy_dynamic_value('dyn_ed27a1da127c05814c42fea7', max(1, int(turbo_network_workers or 1)))
    if backend_key == "edge":
        network_workers = policy_dynamic_value('dyn_62b14c9fc29393d0ca83962d', max(2, min(edge_cap, max(requested_network, 3))))
    else:
        network_workers = policy_dynamic_value('dyn_dfb0e2dcfc97262f27e68368', max(1, min(6, max(requested_network, 3))))

    cpu_workers = policy_dynamic_value('dyn_3823a58f4585f1f46cd682d2', max(2, min(6, max(int(turbo_cpu_workers or 1), 4 if hours >= 4 else 3))))
    piper_workers = policy_dynamic_value('dyn_445bd3b55427c1bffba4e22c', max(1, min(2, int(turbo_piper_workers or 1))))

    if hours >= 8.0:
        gap = max(float(merge_gap_seconds or 0.0), 0.60)
        chars = max(int(merge_max_chars or 0), 480)
        max_seconds = 20.0
    elif hours >= 4.0:
        gap = max(float(merge_gap_seconds or 0.0), 0.55)
        chars = max(int(merge_max_chars or 0), 420)
        max_seconds = 18.0
    elif hours >= 2.0:
        gap = max(float(merge_gap_seconds or 0.0), 0.45)
        chars = max(int(merge_max_chars or 0), 360)
        max_seconds = 15.0
    else:
        gap = max(float(merge_gap_seconds or 0.0), 0.35)
        chars = max(int(merge_max_chars or 0), 300)
        max_seconds = 12.0

    current_sync = str(lip_sync_mode or "precise").strip().casefold()
    if hours >= 6.0 and current_sync == "precise":
        tuned_sync = "fast" if _bool_env("NOVELFINDER_LONGFORM_FAST_SYNC", False) else "balanced"
    else:
        tuned_sync = current_sync or "balanced"

    result = {
        "version": VERSION,
        "active": True,
        "duration_hours": round(hours, 3),
        "backend": backend_key,
        "network_workers": network_workers,
        "cpu_workers": cpu_workers,
        "piper_workers": piper_workers,
        "merge_gap_seconds": round(gap, 3),
        "merge_max_chars": min(500, chars),
        "merge_max_seconds": max_seconds,
        "progressive_chunk_minutes": longform_chunk_minutes(duration),
        "lip_sync_mode": tuned_sync,
        "resume_final_mux": True,
        "progressive_video_join": True,
        "final_mix_mode": "fast",
        "stream_copy_first": True,
        "selective_resume": True,
    }
    _write_last_profile(result)
    return result


def _write_last_profile(profile: dict[str, Any]) -> None:
    try:
        root = derive_project_root()
        target = root / "data" / "diagnostics" / "longform_turbo_a14_last_profile.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(profile)
        payload["written_at"] = time.time()
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)
    except Exception:
        pass


def status_for_hours(hours: float = 10.0, backend: str = "edge") -> dict[str, Any]:
    return tune_dubbing_parameters(
        video_duration_seconds=float(hours) * 3600.0,
        backend=backend,
        turbo_network_workers=4,
        turbo_cpu_workers=4,
        turbo_piper_workers=1,
        merge_gap_seconds=0.30,
        merge_max_chars=240,
        progressive_chunk_minutes=5.0,
        lip_sync_mode="precise",
    )


if __name__ == "__main__":
    profile = status_for_hours(float(os.getenv("NOVELFINDER_LONGFORM_STATUS_HOURS", "10") or 10))
    print("LONGFORM_TURBO_VERSION=" + VERSION)
    for key, value in profile.items():
        print(f"{key.upper()}={value}")
