from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from novelfinder.services.consistency_fabric import write_state_json
from dataclasses import asdict, dataclass
import importlib.util
import json
from pathlib import Path
import time
from typing import Any


NEURAL_ENGINE_HUB_VERSION = "1.0.1-rc1-voice-foundation-3"
_MKDIR_CACHE: set[str] = set()


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ModuleNotFoundError, ImportError, ValueError):
        return False


def scene_kind(signature: "SceneSignature") -> str:
    if signature.overlap >= 0.35:
        return "overlap"
    if signature.face_ambiguity >= 0.35:
        return "ambiguous_identity"
    if signature.mouth_activity >= 0.2:
        return "dialogue_closeup"
    if signature.motion >= 0.5:
        return "action"
    return "standard"


def _historical_score(item: dict[str, Any]) -> float:
    success = float(item.get("success_rate") or 0.0)
    quality = float(item.get("quality") or 0.0)
    latency = float(item.get("latency_seconds") or 0.0)
    return quality * 0.65 + success * 0.35 - min(0.15, latency / 1000.0)


@dataclass(frozen=True)
class SceneSignature:
    scene_id: str
    overlap: float = 0.0
    face_ambiguity: float = 0.0
    motion: float = 0.0
    mouth_activity: float = 0.0


def neural_engine_status(*, gpu_free_mb: int | None = None) -> dict[str, Any]:
    runtime: dict[str, Any] = {}
    workers: dict[str, Any] = {}
    cast_status: dict[str, Any] = {}
    try:
        from novelfinder.services.neural_runtime import neural_capability_registry
        from novelfinder.services.neural_workers import worker_plan

        runtime = neural_capability_registry()
        effective_free_mb = int(gpu_free_mb or runtime.get("gpu_free_mb") or 0)
        workers = policy_dynamic_value('dyn_045d5f3b89b35513238161f7', worker_plan(gpu_free_mb=effective_free_mb))
    except Exception as exc:  # noqa: BLE001
        runtime = {"ready": False, "reason": f"{type(exc).__name__}: {exc}"[:500]}
        workers = {'download_fragments': 1, 'heavy_serialized': True}

    try:
        from novelfinder.services.neural_audio_bridge import neural_cast_engine_status

        project_root = Path(__file__).resolve().parents[2]
        cast_status = neural_cast_engine_status(project_root)
    except Exception as exc:  # noqa: BLE001
        cast_status = {
            "pyannote": {"available": False, "installed": False, "functional": False},
            "speechbrain_ecapa": {"available": False, "installed": False, "functional": False},
            "fallback": "acoustic_local",
            "fallback_ready": True,
            "error": f"{type(exc).__name__}: {exc}"[:500],
        }

    speechbrain = cast_status.get("speechbrain_ecapa") or {}
    pyannote = cast_status.get("pyannote") or {}
    return {
        "version": NEURAL_ENGINE_HUB_VERSION,
        "gpu_free_mb": int(gpu_free_mb or runtime.get("gpu_free_mb") or 0),
        "torch": bool((runtime.get("modules") or {}).get("torch") or _module_available("torch")),
        "speechbrain": bool(speechbrain.get("functional")),
        "speechbrain_installed": bool(speechbrain.get("installed")),
        "pyannote": bool(pyannote.get("functional")),
        "pyannote_installed": bool(pyannote.get("installed")),
        "heavy_models_automatic": False,
        "fallback": str(cast_status.get("fallback") or "deterministic_and_cached"),
        "fallback_ready": bool(cast_status.get("fallback_ready", True)),
        "truthful_engine_status": True,
        "runtime": runtime,
        "workers": workers,
        "voice_engines": cast_status,
    }


class SceneAdaptiveRouter:
    def __init__(self, history_path: Path | str | None = None) -> None:
        self.history_path = Path(history_path) if history_path else None

    def report(self) -> dict[str, Any]:
        if self.history_path is None or not self.history_path.is_file():
            return {"version": NEURAL_ENGINE_HUB_VERSION, "engines": []}
        try:
            payload = json.loads(self.history_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            payload = {}
        return {
            "version": NEURAL_ENGINE_HUB_VERSION,
            "engines": list(payload.get("engines") or []),
        }

    def record(
        self,
        engine: str,
        *,
        quality: float,
        success: bool,
        latency_seconds: float,
    ) -> None:
        if self.history_path is None:
            return
        report = self.report()
        report["engines"].append(
            {
                "engine": str(engine),
                "quality": max(0.0, min(1.0, float(quality))),
                "success_rate": 1.0 if success else 0.0,
                "latency_seconds": max(0.0, float(latency_seconds)),
                "created_at": time.time(),
            }
        )
        report["engines"] = report["engines"][-500:]
        _neh_pd = str(self.history_path.parent)
        if _neh_pd not in _MKDIR_CACHE:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            _MKDIR_CACHE.add(_neh_pd)
        write_state_json(
            self.history_path,
            report,
            domain='neural_engine_history',
            critical=False,
        )

    def best(self, engines: list[dict[str, Any]]) -> dict[str, Any] | None:
        return max(engines, key=_historical_score, default=None)

    def health(self, *, gpu_free_mb: int | None = None) -> dict[str, Any]:
        status = neural_engine_status(gpu_free_mb=gpu_free_mb)
        status["history"] = self.report()
        return status

    def route(
        self,
        signature: SceneSignature,
        *,
        gpu_free_mb: int | None = None,
        profile: str = "balanced",
    ) -> dict[str, Any]:
        gpu_ready = policy_dynamic_value('dyn_7ffa2eaf0e91bd78df682f74', int(gpu_free_mb or 0) >= 1800)
        ambiguous = max(signature.overlap, signature.face_ambiguity) >= 0.35
        use_heavy = str(profile).casefold() == "quality" and gpu_ready and ambiguous
        return {
            "version": NEURAL_ENGINE_HUB_VERSION,
            "scene": asdict(signature),
            "scene_kind": scene_kind(signature),
            "profile": str(profile),
            "selected": (
                ["cached_identity", "optional_neural_refinement"]
                if use_heavy
                else ["cached_identity", "deterministic_fallback"]
            ),
            "heavy_model_enabled": use_heavy,
            "reason": (
                "ambiguous scene and sufficient GPU headroom"
                if use_heavy
                else "economical deterministic route"
            ),
        }
