from __future__ import annotations
from novelfinder.core.config import derive_project_root

import hashlib
import importlib
import inspect
import json
import os
import traceback
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


VERSION = "A1.33.0"
ROOT = derive_project_root()

DIAG_ROOT = (
    ROOT
    / "data"
    / "diagnostics"
    / "a133_unified_capability_runtime"
    / "runtime"
)

EVENT_FILE = DIAG_ROOT / "runtime_events.jsonl"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def emit(event: str, **fields: Any) -> None:
    payload = {
        "timestamp": utc_now(),
        "version": VERSION,
        "event": event,
        **fields,
    }

    try:
        DIAG_ROOT.mkdir(parents=True, exist_ok=True)
        with EVENT_FILE.open(
            "a",
            encoding="utf-8",
        ) as handle:
            handle.write(
                json.dumps(
                    payload,
                    ensure_ascii=False,
                    default=str,
                )
                + "\n"
            )
    except Exception:
        pass


@dataclass
class CapabilitySpec:
    name: str
    module: str
    symbol: str
    method: str | None = None
    required: bool = False
    category: str = ""
    description: str = ""


@dataclass
class CapabilityState:
    name: str
    status: str
    module: str
    symbol: str
    method: str | None
    error: str | None = None
    callable: bool = False


CAPABILITIES: dict[str, CapabilitySpec] = {
    "research": CapabilitySpec(
        name="research",
        module="novelfinder.services.research_brain",
        symbol="build_explainable_research_plan",
        category="intelligence",
        description="Native research planning",
    ),
    "translation": CapabilitySpec(
        name="translation",
        module="novelfinder.services.local_translation",
        symbol="translate_m2m100_batch",
        category="language",
        description="Native M2M100 translation",
    ),
    "vision_ocr": CapabilitySpec(
        name="vision_ocr",
        module="novelfinder.services.ocr",
        symbol="run_ocr",
        category="vision",
        description="OCR engine",
    ),
    "audio_asr": CapabilitySpec(
        name="audio_asr",
        module="novelfinder.services.transcription",
        symbol="transcribe_video",
        category="audio",
        description="Video/audio transcription",
    ),
    "tts_dubbing": CapabilitySpec(
        name="tts_dubbing",
        module="novelfinder.services.dubbing_api",
        symbol="create_dubbed_video_minimal_reviewed",
        category="audio",
        description="Production dubbing pipeline with hash-bound semantic review",
    ),
    "semantic": CapabilitySpec(
        name="semantic",
        module="novelfinder.services.semantic",
        symbol="semantic_available",
        category="intelligence",
        description="Semantic capability probe",
    ),
    "agents": CapabilitySpec(
        name="agents",
        module="novelfinder.services.autonomous_research",
        symbol="AutonomousResearchAgent",
        method="plan_round",
        category="agents",
        description="Autonomous research planner",
    ),
    "media": CapabilitySpec(
        name="media",
        module="novelfinder.services.global_media",
        symbol="prepare_multilingual_media",
        category="media",
        description="Global media orchestration",
    ),
    "adult_media": CapabilitySpec(
        name="adult_media",
        module="novelfinder.services.adult_creative_studio",
        symbol="generate_local_image",
        category="media",
        description="Local creative studio",
    ),
}


_CACHE: dict[str, Any] = {}


def _resolve(spec: CapabilitySpec) -> Any:
    cache_key = (
        spec.module
        + "::"
        + spec.symbol
        + "::"
        + str(spec.method or "")
    )

    if cache_key in _CACHE:
        return _CACHE[cache_key]

    module = importlib.import_module(spec.module)
    target = getattr(module, spec.symbol)

    if spec.method:
        target = getattr(target, spec.method)

    _CACHE[cache_key] = target
    return target


def capability_state(name: str) -> CapabilityState:
    spec = CAPABILITIES[name]

    try:
        target = _resolve(spec)

        return CapabilityState(
            name=name,
            status="AVAILABLE",
            module=spec.module,
            symbol=spec.symbol,
            method=spec.method,
            callable=callable(target),
        )

    except Exception as exc:
        return CapabilityState(
            name=name,
            status="UNAVAILABLE",
            module=spec.module,
            symbol=spec.symbol,
            method=spec.method,
            error=f"{type(exc).__name__}: {exc}",
            callable=False,
        )


def capability_matrix() -> dict[str, dict[str, Any]]:
    return {
        name: asdict(capability_state(name))
        for name in CAPABILITIES
    }


def safe_call(
    capability: str,
    *args: Any,
    **kwargs: Any,
) -> dict[str, Any]:

    started = utc_now()

    try:
        target = _resolve(CAPABILITIES[capability])

        result = target(
            *args,
            **kwargs,
        )

        emit(
            "CAPABILITY_CALL_PASS",
            capability=capability,
        )

        return {
            "status": "PASS",
            "capability": capability,
            "started_at": started,
            "result": result,
        }

    except Exception as exc:
        emit(
            "CAPABILITY_CALL_FAILED",
            capability=capability,
            error_type=type(exc).__name__,
            error=str(exc)[:1000],
        )

        return {
            "status": "PARTIAL",
            "capability": capability,
            "started_at": started,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }


def _sample_frames(
    video_path: Path,
    *,
    maximum: int = 12,
) -> list[Any]:

    try:
        import cv2
    except Exception:
        return []

    frames: list[Any] = []

    cap = cv2.VideoCapture(str(video_path))

    if not cap.isOpened():
        return frames

    try:
        fps = float(
            cap.get(cv2.CAP_PROP_FPS)
            or 25.0
        )

        total = int(
            cap.get(cv2.CAP_PROP_FRAME_COUNT)
            or 0
        )

        if total > 0:
            indexes = [
                int(
                    i
                    * max(1, total - 1)
                    / max(1, maximum - 1)
                )
                for i in range(maximum)
            ]

            for index in indexes:
                cap.set(
                    cv2.CAP_PROP_POS_FRAMES,
                    index,
                )

                ok, frame = cap.read()

                if ok and frame is not None:
                    frames.append(frame)

        else:
            step = max(
                1,
                int(fps * 3.0),
            )

            index = 0

            while len(frames) < maximum:
                ok, frame = cap.read()

                if not ok:
                    break

                if index % step == 0:
                    frames.append(frame)

                index += 1

    finally:
        cap.release()

    return frames


def _temporal_fallback(
    video_path: Path,
    *,
    maximum_samples: int = 48,
) -> dict[str, Any]:

    try:
        import cv2
        import numpy as np

    except Exception as exc:
        return {
            "status": "UNAVAILABLE",
            "reason": (
                f"{type(exc).__name__}: {exc}"
            ),
            "engine": "temporal_fallback",
        }

    cap = cv2.VideoCapture(
        str(video_path)
    )

    if not cap.isOpened():
        return {
            "status": "FAIL",
            "reason": "VIDEO_OPEN_FAILED",
            "engine": "temporal_fallback",
        }

    events: list[dict[str, Any]] = []
    prev = None

    try:
        fps = float(
            cap.get(cv2.CAP_PROP_FPS)
            or 25.0
        )

        total = int(
            cap.get(cv2.CAP_PROP_FRAME_COUNT)
            or 0
        )

        duration = (
            total / fps
            if total > 0 and fps > 0
            else None
        )

        step = max(
            1,
            int(fps * 2.0),
        )

        index = 0
        samples = 0

        while (
            cap.isOpened()
            and samples < maximum_samples
        ):
            ok, frame = cap.read()

            if not ok:
                break

            if index % step:
                index += 1
                continue

            gray = cv2.cvtColor(
                frame,
                cv2.COLOR_BGR2GRAY,
            )

            gray = cv2.resize(
                gray,
                (320, 180),
            )

            energy = 0.0

            if prev is not None:
                flow = cv2.calcOpticalFlowFarneback(
                    prev,
                    gray,
                    None,
                    0.5,
                    3,
                    15,
                    3,
                    5,
                    1.2,
                    0,
                )

                mag, _ = cv2.cartToPolar(
                    flow[..., 0],
                    flow[..., 1],
                )

                energy = float(
                    np.median(mag)
                )

            if energy < 0.35:
                label = "low_motion"
            elif energy < 1.1:
                label = "medium_motion"
            else:
                label = "high_motion"

            events.append(
                {
                    "start_s": round(
                        index / fps,
                        4,
                    ),
                    "motion_energy": round(
                        energy,
                        6,
                    ),
                    "action_label": label,
                }
            )

            prev = gray
            samples += 1
            index += 1

    finally:
        cap.release()

    mean_energy = (
        sum(
            float(
                item["motion_energy"]
            )
            for item in events
        )
        / max(1, len(events))
    )

    return {
        "status": "PASS",
        "engine": "opencv_optical_flow_fallback",
        "samples": len(events),
        "duration_s": duration,
        "mean_motion_energy": round(
            mean_energy,
            6,
        ),
        "timeline": events,
        "face_tracking": "UNAVAILABLE_OPTIONAL",
        "semantic_action_claimed": False,
        "age_inference": False,
        "identity_inference": False,
    }


def _safe_ocr(
    video_path: Path,
) -> dict[str, Any]:

    state = capability_state(
        "vision_ocr"
    )

    if state.status != "AVAILABLE":
        return {
            "status": "UNAVAILABLE",
            "reason": state.error,
        }

    frames = _sample_frames(
        video_path,
        maximum=8,
    )

    if not frames:
        return {
            "status": "UNAVAILABLE",
            "reason": "NO_SAMPLE_FRAMES",
        }

    try:
        target = _resolve(
            CAPABILITIES["vision_ocr"]
        )

        signature = inspect.signature(
            target
        )

        kwargs: dict[str, Any] = {}

        if "frames" in signature.parameters:
            kwargs["frames"] = frames

        if "languages" in signature.parameters:
            kwargs["languages"] = [
                "ch_sim",
                "en",
            ]

        if "progress" in signature.parameters:
            kwargs["progress"] = None

        if "use_paddle" in signature.parameters:
            kwargs["use_paddle"] = True

        if "paddle_device" in signature.parameters:
            kwargs["paddle_device"] = "cpu"

        if "subtitle_first" in signature.parameters:
            kwargs["subtitle_first"] = True

        result = target(
            **kwargs
        )

        return {
            "status": "PASS",
            "result": result,
        }

    except Exception as exc:
        return {
            "status": "PARTIAL",
            "error_type": type(exc).__name__,
            "error": str(exc),
        }


def analyze_video_full_safe(
    graph: Any,
    video_path: str | Path,
    *args: Any,
    **kwargs: Any,
) -> dict[str, Any]:

    path = Path(video_path)

    emit(
        "UNIFIED_VIDEO_ANALYSIS_ENTERED",
        path=str(path),
        exists=path.exists(),
        size=(
            path.stat().st_size
            if path.is_file()
            else None
        ),
    )

    original: Any = None
    original_error: dict[str, Any] | None = None

    try:
        original = graph.analyze_video_full(
            path,
            *args,
            **kwargs,
        )

    except Exception as exc:
        original_error = {
            "type": type(exc).__name__,
            "error": str(exc),
            "traceback": traceback.format_exc()[-5000:],
        }

        emit(
            "LEGACY_GRAPH_PARTIAL_FAILURE",
            error_type=type(exc).__name__,
            error=str(exc)[:1500],
        )

    temporal = None

    should_fallback = (
        original_error is not None
        or not isinstance(original, dict)
        or str(
            original.get(
                "status",
                "",
            )
        ).upper()
        in {
            "FAIL",
            "UNAVAILABLE",
            "ERROR",
        }
    )

    if should_fallback:
        temporal = _temporal_fallback(
            path
        )

    ocr = _safe_ocr(
        path
    )

    matrix = capability_matrix()

    if isinstance(original, dict):
        merged = dict(original)
    else:
        merged = {
            "status": "PARTIAL"
        }

    if original_error:
        merged[
            "legacy_graph_error"
        ] = original_error

    if temporal is not None:
        merged[
            "temporal_fallback"
        ] = temporal

        if (
            temporal.get("status")
            == "PASS"
        ):
            merged["status"] = "PARTIAL_PASS"

    merged[
        "ocr_runtime"
    ] = ocr

    merged[
        "capability_runtime"
    ] = {
        "version": VERSION,
        "matrix": matrix,
    }

    merged[
        "fault_isolation"
    ] = True

    merged[
        "optional_capability_failure_is_fatal"
    ] = False

    emit(
        "UNIFIED_VIDEO_ANALYSIS_COMPLETE",
        status=merged.get("status"),
        legacy_failed=(
            original_error is not None
        ),
        temporal_status=(
            temporal.get("status")
            if isinstance(
                temporal,
                dict,
            )
            else None
        ),
        ocr_status=ocr.get("status"),
    )

    return merged


def self_test() -> dict[str, Any]:

    result: dict[str, Any] = {
        "version": VERSION,
        "timestamp": utc_now(),
        "capabilities": capability_matrix(),
        "opencv": {},
    }

    try:
        import cv2

        result["opencv"] = {
            "import": True,
            "file": getattr(
                cv2,
                "__file__",
                None,
            ),
            "version": getattr(
                cv2,
                "__version__",
                None,
            ),
            "video_capture": hasattr(
                cv2,
                "VideoCapture",
            ),
            "cascade_classifier": hasattr(
                cv2,
                "CascadeClassifier",
            ),
            "optical_flow": hasattr(
                cv2,
                "calcOpticalFlowFarneback",
            ),
        }

    except Exception as exc:
        result["opencv"] = {
            "import": False,
            "error": (
                f"{type(exc).__name__}: {exc}"
            ),
        }

    return result


if __name__ == "__main__":
    print(
        json.dumps(
            self_test(),
            indent=2,
            ensure_ascii=False,
            default=str,
        )
    )
