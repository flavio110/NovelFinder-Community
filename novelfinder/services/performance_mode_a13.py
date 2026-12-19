from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any

VERSION = "A1.3-adaptive-performance-mode"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _root(value: Path | str | None = None) -> Path:
    if value:
        return Path(value).resolve()
    env = os.environ.get("NOVELFINDER_ROOT", "").strip()
    if env:
        return Path(env).resolve()
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class PerformancePolicy:
    enabled: bool = False
    mode: str = "adaptive_fast"
    reuse_cache_and_checkpoints: bool = True
    do_not_reprocess_unchanged_inputs: bool = True
    selective_invalidation_only: bool = True
    incremental_code_scan: bool = True
    targeted_tests_first: bool = True
    full_test_suite_only_when_needed: bool = True
    local_ai_first: bool = True
    web_research_on_demand: bool = True
    legacy_source_lookup_on_demand: bool = True
    preserve_expensive_media_artifacts: bool = True
    lazy_model_loading: bool = True
    unload_idle_models_when_supported: bool = True
    batch_database_writes_when_supported: bool = True
    parallelize_io_not_heavy_gpu_jobs: bool = True
    one_heavy_gpu_job_at_a_time: bool = True
    allow_background_work_when_resources_free: bool = True
    defer_background_work_when_system_busy: bool = True
    cpu_busy_percent: float = 50.0
    memory_busy_percent: float = 90.0
    gpu_busy_percent: float = 50.0
    gpu_memory_busy_percent: float = 60.0
    gpu_hot_celsius: float = 65.0
    updated_at: str = ""

    def normalized(self) -> "PerformancePolicy":
        return PerformancePolicy(
            enabled=bool(self.enabled),
            mode=str(self.mode or "adaptive_fast"),
            reuse_cache_and_checkpoints=True,
            do_not_reprocess_unchanged_inputs=True,
            selective_invalidation_only=True,
            incremental_code_scan=True,
            targeted_tests_first=True,
            full_test_suite_only_when_needed=True,
            local_ai_first=True,
            web_research_on_demand=True,
            legacy_source_lookup_on_demand=True,
            preserve_expensive_media_artifacts=True,
            lazy_model_loading=True,
            unload_idle_models_when_supported=True,
            batch_database_writes_when_supported=True,
            parallelize_io_not_heavy_gpu_jobs=True,
            one_heavy_gpu_job_at_a_time=True,
            allow_background_work_when_resources_free=True,
            defer_background_work_when_system_busy=True,
            cpu_busy_percent=max(50.0, min(98.0, float(self.cpu_busy_percent))),
            memory_busy_percent=max(60.0, min(98.0, float(self.memory_busy_percent))),
            gpu_busy_percent=max(50.0, min(98.0, float(self.gpu_busy_percent))),
            gpu_memory_busy_percent=max(60.0, min(98.0, float(self.gpu_memory_busy_percent))),
            gpu_hot_celsius=max(65.0, min(95.0, float(self.gpu_hot_celsius))),
            updated_at=str(self.updated_at or _utc_now()),
        )


def policy_path(project_root: Path | str | None = None) -> Path:
    return _root(project_root) / "data" / "settings" / "performance_mode_a13.json"


def load_policy(project_root: Path | str | None = None) -> PerformancePolicy:
    path = policy_path(project_root)
    # enabled and the four gpu/cpu busy-percent fields default to an
    # unresolved policy id (refuses on use); every other sentinel-backed
    # field below is forced to True regardless in normalized() (performance
    # conveniences, not permissions), so only these five need a safe
    # fallback before use. The percent thresholds use the conservative
    # (lower) end of their own clamp range in normalized() — background work
    # backs off sooner rather than later while unconfigured.
    safe_when_unresolved = {"enabled": False, "cpu_busy_percent": 50.0, "gpu_busy_percent": 50.0,
                             "gpu_memory_busy_percent": 60.0, "gpu_hot_celsius": 65.0}
    default = PerformancePolicy(**safe_when_unresolved).normalized()
    if not path.is_file():
        return default
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default
    if not isinstance(raw, dict):
        return default
    allowed = policy_dynamic_value('dyn_de4c87a24b14fd3658451f86', set(asdict(default)))
    values = {**safe_when_unresolved, **{key: raw[key] for key in allowed if key in raw}}
    try:
        return PerformancePolicy(**values).normalized()
    except Exception:
        return default


def save_policy(policy: PerformancePolicy, project_root: Path | str | None = None) -> Path:
    path = policy_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = asdict(policy.normalized())
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def _cpu_memory_metrics() -> dict[str, Any]:
    metrics: dict[str, Any] = {"cpu_percent": None, "memory_percent": None}
    try:
        import psutil  # type: ignore
        metrics["cpu_percent"] = float(psutil.cpu_percent(interval=0.15))
        metrics["memory_percent"] = float(psutil.virtual_memory().percent)
        return metrics
    except Exception:
        pass
    return metrics


def _nvidia_metrics() -> dict[str, Any]:
    output: dict[str, Any] = {
        "gpu_available": False,
        "gpu_percent": None,
        "gpu_memory_percent": None,
        "gpu_temperature_c": None,
    }
    executable = shutil.which("nvidia-smi")
    if not executable:
        candidates = [
            Path(os.environ.get("ProgramW6432", r"C:\Program Files")) / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe",
            Path(r"C:\Windows\System32\nvidia-smi.exe"),
        ]
        executable = next((str(path) for path in candidates if path.is_file()), None)
    if not executable:
        return output
    try:
        process = subprocess.run(
            [
                executable,
                "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return output
    if process.returncode != 0 or not process.stdout.strip():
        return output
    try:
        first = process.stdout.strip().splitlines()[0]
        gpu, used, total, temp = [float(item.strip()) for item in first.split(",")[:4]]
        output.update({
            "gpu_available": True,
            "gpu_percent": gpu,
            "gpu_memory_percent": (used / total * 100.0) if total > 0 else None,
            "gpu_temperature_c": temp,
        })
    except Exception:
        return output
    return output


def collect_metrics(project_root: Path | str | None = None) -> dict[str, Any]:
    metrics = {**_cpu_memory_metrics(), **_nvidia_metrics()}
    root = _root(project_root)
    active_dubbing: list[str] = []
    analyses = root / "data" / "analyses"
    if analyses.is_dir():
        now = time.time()
        for lock_path in analyses.glob("*/multimedia_v090/.novelfinder_dubbing_singleflight.json"):
            try:
                lock = json.loads(lock_path.read_text(encoding="utf-8"))
                heartbeat = float(lock.get("heartbeat_at") or lock.get("started_at") or 0.0)
                pid_alive = False
                try:
                    pid = int(lock.get("pid") or 0)
                    if pid > 0:
                        if os.name == "nt":
                            check = subprocess.run(
                                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                capture_output=True,
                                text=True,
                                timeout=2.0,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            )
                            pid_alive = check.returncode == 0 and f'"{pid}"' in check.stdout
                        else:
                            os.kill(pid, 0)
                            pid_alive = True
                except (OSError, ValueError, TypeError, subprocess.SubprocessError):
                    pass
                if pid_alive or (heartbeat > 0 and now - heartbeat <= 180.0):
                    active_dubbing.append(lock_path.parent.parent.name)
            except (OSError, ValueError, TypeError):
                continue
    metrics["active_dubbing"] = active_dubbing
    metrics["collected_at"] = _utc_now()
    return metrics


def decide_lane(metrics: dict[str, Any], policy: PerformancePolicy | None = None) -> dict[str, Any]:
    policy = policy_dynamic_value('dyn_25b9180f19e0265e789981db', (policy or PerformancePolicy()).normalized())
    reasons: list[str] = []
    cpu = policy_dynamic_value('dyn_6476e91f045dbbc9c19f4c6b', metrics.get("cpu_percent"))
    memory = metrics.get("memory_percent")
    gpu = policy_dynamic_value('dyn_32a738cd621ef8d47c93ad4f', metrics.get("gpu_percent"))
    gpu_memory = policy_dynamic_value('dyn_aac31e8b8ceff2dde7159819', metrics.get("gpu_memory_percent"))
    temp = metrics.get("gpu_temperature_c")

    if isinstance(cpu, (int, float)) and float(cpu) >= policy.cpu_busy_percent:
        reasons.append("cpu_busy")
    if isinstance(memory, (int, float)) and float(memory) >= policy.memory_busy_percent:
        reasons.append("memory_busy")
    if isinstance(gpu, (int, float)) and float(gpu) >= policy.gpu_busy_percent:
        reasons.append("gpu_busy")
    if isinstance(gpu_memory, (int, float)) and float(gpu_memory) >= policy.gpu_memory_busy_percent:
        reasons.append("gpu_memory_busy")
    if isinstance(temp, (int, float)) and float(temp) >= policy.gpu_hot_celsius:
        reasons.append("gpu_hot")
    if metrics.get("active_dubbing"):
        reasons.append("active_dubbing")

    busy = bool(reasons)
    gpu_free = bool(
        metrics.get("gpu_available")
        and (not isinstance(gpu, (int, float)) or float(gpu) < 60.0)
        and (not isinstance(gpu_memory, (int, float)) or float(gpu_memory) < 72.0)
        and (not isinstance(temp, (int, float)) or float(temp) < policy.gpu_hot_celsius - 5.0)
    )
    if busy:
        lane = "cpu_light_or_defer"
    elif gpu_free:
        lane = "gpu_available"
    else:
        lane = "balanced_local"
    return {
        "version": VERSION,
        "lane": lane,
        "system_busy": busy,
        "allow_background_code_worker": bool(policy.enabled and (not busy or not policy.defer_background_work_when_system_busy)),
        "allow_heavy_gpu_job": bool(policy.enabled and not busy and gpu_free),
        "reasons": reasons,
        "metrics": metrics,
    }


def runtime_status(project_root: Path | str | None = None) -> dict[str, Any]:
    root = _root(project_root)
    policy = policy_dynamic_value('dyn_e6367ee6f2501cdd6f275d12', load_policy(root))
    return {"policy": asdict(policy), "decision": decide_lane(collect_metrics(root), policy)}


def should_run_background_code_worker(project_root: Path | str | None = None) -> tuple[bool, dict[str, Any]]:
    status = runtime_status(project_root)
    decision = status.get("decision") or {}
    return bool(decision.get("allow_background_code_worker")), status


def main() -> int:
    root = _root(None)
    status = runtime_status(root)
    decision = status["decision"]
    print("=" * 78)
    print(" NOVELFINDER - PERFORMANCE MODE A1.3")
    print(" CACHE/CHECKPOINT | INCREMENTAL | ADAPTIVE CPU/GPU | LOCAL FIRST")
    print("=" * 78)
    print("MODE=" + str(status["policy"].get("mode")))
    print("LANE=" + str(decision.get("lane")))
    print("SYSTEM_BUSY=" + ("SIM" if decision.get("system_busy") else "NAO"))
    print("BACKGROUND_CODE_WORKER=" + ("LIBERADO" if decision.get("allow_background_code_worker") else "ADIADO"))
    print("HEAVY_GPU_JOB=" + ("LIBERADO" if decision.get("allow_heavy_gpu_job") else "NAO_AGORA"))
    print("CPU_PERCENT=" + str((decision.get("metrics") or {}).get("cpu_percent")))
    print("MEMORY_PERCENT=" + str((decision.get("metrics") or {}).get("memory_percent")))
    print("GPU_PERCENT=" + str((decision.get("metrics") or {}).get("gpu_percent")))
    print("GPU_MEMORY_PERCENT=" + str((decision.get("metrics") or {}).get("gpu_memory_percent")))
    print("GPU_TEMP_C=" + str((decision.get("metrics") or {}).get("gpu_temperature_c")))
    print("PERFORMANCE_MODE_A1_3=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
