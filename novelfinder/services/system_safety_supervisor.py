"""Independent safety supervisor: read-only CPU/RAM/GPU pressure classification
plus its own persisted thresholds. Independent from runtime_resource_governor
(NovelFinder's own worker-count policy) — this one only classifies a global
ok/pressure/recovery/emergency level for the UI to display and warn on.
"""
from __future__ import annotations

import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

try:
    import psutil
except ImportError:
    psutil = None  # type: ignore

ROOT = Path(__file__).resolve().parents[2]


def _root(root: Any = None) -> Path:
    return Path(root).resolve() if root else ROOT


_start_lock = threading.Lock()
_started = False

_state_lock = threading.Lock()
_last_level = "ok"
_last_transition_at = 0.0
_RECOVERY_COOLDOWN_SECONDS = 15.0


@dataclass
class SafetyPolicy:
    reserve_cpu_percent: int = 25
    target_novelfinder_cpu_percent: int = 50
    reserve_ram_mb: int = 2048
    gpu_soft_c: int = 75
    gpu_hard_c: int = 85
    cpu_workers_normal: int = 2
    cpu_workers_pressure: int = 1
    ffmpeg_workers: int = 1
    gpu_workers: int = 1


def _policy_path(project_root: Any = None) -> Path:
    return _root(project_root) / "data" / "config" / "safety_supervisor_policy.json"


def load_policy(project_root: Any = None) -> SafetyPolicy:
    """data/config/safety_supervisor_policy.json, strictly typed (a number
    written as text falls back to the default instead of being coerced)."""
    from novelfinder.services.settings_file_guard import read_object, typed_values

    raw, _problem = read_object(_policy_path(project_root))
    good, _refused = typed_values(raw or {}, asdict(SafetyPolicy()))
    return SafetyPolicy(**good)


def save_policy(project_root: Any = None, **updates: Any) -> SafetyPolicy:
    """Explicit save: an existing file that cannot be read is left untouched
    (SettingsFileError); unknown keys in it are kept."""
    from novelfinder.services.settings_file_guard import update_or_refuse

    allowed = asdict(SafetyPolicy())
    values = update_or_refuse(_policy_path(project_root), allowed, {k: v for k, v in updates.items() if k in allowed})
    return SafetyPolicy(**values)


def _gpu_temperature_c() -> Optional[float]:
    try:
        output = subprocess.run(
            ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=1.5,
        )
        if output.returncode == 0 and output.stdout.strip():
            return float(output.stdout.strip().splitlines()[0])
    except Exception:
        pass
    return None


def start_supervisor(project_root: Any = None) -> dict[str, Any]:
    global _started
    with _start_lock:
        if _started:
            return {"ok": True, "already_running": True}
        _started = True
    return {"ok": True, "already_running": False}


def _classify_with_hysteresis(raw_level: str) -> str:
    global _last_level, _last_transition_at
    now = time.time()
    with _state_lock:
        if raw_level in ("emergency", "pressure"):
            _last_level = raw_level
            _last_transition_at = now
            return raw_level
        if _last_level in ("emergency", "pressure") and (now - _last_transition_at) < _RECOVERY_COOLDOWN_SECONDS:
            return "recovery"
        _last_level = "ok"
        return "ok"


def current_state(project_root: Any = None) -> dict[str, Any]:
    policy = load_policy(project_root)
    try:
        disk_free_gb = round(shutil.disk_usage(_root(project_root)).free / (1024 ** 3), 1)
    except Exception:
        disk_free_gb = None
    if psutil is None:
        return {
            "level": "unknown", "system_cpu_percent": 0.0, "novelfinder_cpu_percent": 0.0,
            "gpu": {"available": False}, "ram_available_mb": 0, "disk_free_gb": disk_free_gb,
            "emergency_reasons": [], "pressure_reasons": ["psutil indisponível"],
        }
    system_cpu = psutil.cpu_percent(interval=0.1)
    try:
        novelfinder_cpu = psutil.Process().cpu_percent(interval=0.1) / max(1, psutil.cpu_count(logical=True) or 1)
    except Exception:
        novelfinder_cpu = 0.0
    ram_available_mb = int(psutil.virtual_memory().available / (1024 ** 2))
    gpu_temp = _gpu_temperature_c()
    gpu = {"available": gpu_temp is not None, "temp_c": gpu_temp}

    emergency_reasons = []
    pressure_reasons = []
    if gpu_temp is not None and gpu_temp >= policy.gpu_hard_c:
        emergency_reasons.append(f"GPU a {gpu_temp:.0f}°C (limite de emergência {policy.gpu_hard_c}°C)")
    if ram_available_mb < policy.reserve_ram_mb * 0.25:
        emergency_reasons.append(f"RAM livre crítica: {ram_available_mb} MB")
    if system_cpu >= 100 - max(5, policy.reserve_cpu_percent // 2):
        emergency_reasons.append(f"CPU do sistema em {system_cpu:.0f}%")

    if not emergency_reasons:
        if gpu_temp is not None and gpu_temp >= policy.gpu_soft_c:
            pressure_reasons.append(f"GPU a {gpu_temp:.0f}°C (limite de folga {policy.gpu_soft_c}°C)")
        if ram_available_mb < policy.reserve_ram_mb:
            pressure_reasons.append(f"RAM livre abaixo da reserva: {ram_available_mb} MB")
        if novelfinder_cpu > policy.target_novelfinder_cpu_percent:
            pressure_reasons.append(f"NovelFinder usando {novelfinder_cpu:.0f}% de CPU")
        if system_cpu > 100 - policy.reserve_cpu_percent:
            pressure_reasons.append(f"CPU do sistema em {system_cpu:.0f}%, reserva de {policy.reserve_cpu_percent}% comprometida")

    raw_level = "emergency" if emergency_reasons else ("pressure" if pressure_reasons else "ok")
    level = _classify_with_hysteresis(raw_level)
    return {
        "level": level,
        "system_cpu_percent": system_cpu,
        "novelfinder_cpu_percent": novelfinder_cpu,
        "gpu": gpu,
        "ram_available_mb": ram_available_mb,
        "disk_free_gb": disk_free_gb,
        "emergency_reasons": emergency_reasons,
        "pressure_reasons": pressure_reasons,
    }
