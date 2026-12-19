"""Visual scene analysis used by the multimedia stage (subtitles, dubbing pacing
hints, YouTube thumbnails).

Local, always available (OpenCV + ffmpeg):
  * cut detection: HSV-histogram Bhattacharyya distance between low-resolution
    frames that ffmpeg samples at config.sample_fps (hardware decode when the
    machine offers it);
  * per scene: a keyframe JPEG, motion, faces (OpenCV's frontal-face Haar
    cascade — trained on realistic faces, so stylized 2D art can go unseen),
    a mouth-movement proxy on close faces, speech coverage from the transcript,
    a rule-based scene type with its confidence, near-duplicate shots, and a
    suggested speech-rate change derived from the scene's speech density.

Optional visual AI (modes adaptive/smart/maximum): with torch + transformers
installed, SmolVLM2 re-labels only the least confident scenes — at most
config.ai_max_scenes keyframes, never the whole video. Any AI failure is
recorded in report["visual_ai"]["errors"] and the local result stands.

The report is written to <output_dir>/scene_analysis.json and reused while the
video, the transcript and the analysis settings stay the same.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import re
import statistics
import subprocess
import tempfile
import time
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

SCENE_ANALYSIS_VERSION = "1.0.3-ollama-vision-1"
DEFAULT_VISUAL_AI_MODEL = "HuggingFaceTB/SmolVLM2-500M-Video-Instruct"
REPORT_NAME = "scene_analysis.json"
SCENE_TYPES = ("dialogue", "action", "narration", "crowd", "establishing", "transition", "other")

ProgressCallback = Callable[[str, float], None]

_SAMPLE_WIDTH, _SAMPLE_HEIGHT = 160, 90
_KEYFRAME_MAX_WIDTH = 960
_DUPLICATE_DISTANCE = 0.12
_CLOSE_FACE_AREA = 0.035
_TIMESTAMP_RE = re.compile(r"^\[(\d+):(\d{2}):(\d{2}(?:[.,]\d+)?)\]\s*(.*)$")
_AI_PROMPT = (
    "This is a frame from an animated series. Which one word best describes the scene: "
    "dialogue, action, narration, crowd, establishing, transition or other? Answer with one word."
)
_AI_SYNONYMS = {
    "conversation": "dialogue", "talking": "dialogue", "speaking": "dialogue",
    "fight": "action", "fighting": "action", "battle": "action", "combat": "action",
    "landscape": "establishing", "scenery": "establishing", "establishing shot": "establishing",
    "group": "crowd", "people": "crowd",
}


@dataclass(frozen=True)
class SceneAnalysisConfig:
    mode: str = "adaptive"
    sample_fps: float = 2.0
    cut_threshold: float = 0.42
    min_scene_seconds: float = 0.8
    max_scenes: int = 400
    detect_faces: bool = True
    ai_enabled: bool = False
    ai_max_scenes: int = 12
    ai_model: str = DEFAULT_VISUAL_AI_MODEL
    ai_confidence_below: float = 0.5

    @classmethod
    def for_mode(cls, mode: str, *, ai_max_scenes: int = 12, ai_model: str = "") -> "SceneAnalysisConfig":
        """The UI's depth choices: off; light (local only, coarser sampling);
        adaptive (local + AI only on very uncertain scenes); smart (AI on every
        doubtful scene); maximum (finer cuts and the widest AI review)."""
        name = str(mode or "adaptive").casefold()
        model = str(ai_model or DEFAULT_VISUAL_AI_MODEL)
        limit = max(1, min(60, int(ai_max_scenes or 12)))
        if name == "off":
            return cls(mode="off", detect_faces=False, ai_max_scenes=0, ai_model=model)
        if name == "light":
            return cls(mode="light", sample_fps=1.0, ai_max_scenes=0, ai_model=model)
        if name == "smart":
            return cls(mode="smart", ai_enabled=True, ai_max_scenes=limit, ai_model=model, ai_confidence_below=0.7)
        if name == "maximum":
            return cls(
                mode="maximum", sample_fps=4.0, cut_threshold=0.35, min_scene_seconds=0.5, max_scenes=800,
                ai_enabled=True, ai_max_scenes=limit, ai_model=model, ai_confidence_below=0.8,
            )
        return cls(mode="adaptive", ai_enabled=True, ai_max_scenes=limit, ai_model=model, ai_confidence_below=0.5)

    def cache_key(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)


# ── report I/O ──────────────────────────────────────────────────────────────


def load_scene_analysis(scene_analysis_path: Optional[Path]) -> dict[str, Any]:
    """The saved report, or {} when there is none (or it is unreadable)."""
    if not scene_analysis_path:
        return {}
    try:
        data = json.loads(Path(scene_analysis_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def scene_boundaries_from_report(scene_analysis_path: Optional[Path]) -> list[float]:
    """Scene start times (seconds) for translation.py's subtitle splitting; an
    empty list when no report exists."""
    boundaries: list[float] = []
    for scene in load_scene_analysis(scene_analysis_path).get("scenes") or []:
        value = scene.get("start_seconds") or scene.get("start") or scene.get("timestamp") if isinstance(scene, dict) else scene
        try:
            if value is not None:
                boundaries.append(float(value))
        except (TypeError, ValueError):
            continue
    return sorted(set(boundaries))


def scene_analysis_summary(report: Optional[dict[str, Any]]) -> dict[str, Any]:
    report = report or {}
    scenes = [scene for scene in report.get("scenes") or [] if isinstance(scene, dict)]
    by_type: dict[str, int] = {}
    for scene in scenes:
        key = str(scene.get("scene_type") or "other")
        by_type[key] = by_type.get(key, 0) + 1
    visual_ai = report.get("visual_ai") or {}
    confidences = [float(scene.get("confidence") or 0.0) for scene in scenes]
    return {
        "scene_count": len(scenes),
        "face_scene_count": sum(1 for scene in scenes if int(scene.get("people_visible") or 0) > 0),
        "close_face_scene_count": sum(1 for scene in scenes if scene.get("close_face")),
        "dialogue_scene_count": by_type.get("dialogue", 0),
        "scene_types": by_type,
        "duplicate_count": sum(1 for scene in scenes if scene.get("duplicate_of")),
        "average_confidence": round(statistics.fmean(confidences), 3) if confidences else 0.0,
        "ai_available": bool(visual_ai.get("available")),
        "ai_candidate_scenes": int(visual_ai.get("candidate_scenes") or 0),
        "ai_completed_scenes": int(visual_ai.get("completed_scenes") or 0),
        "ai_errors": len(visual_ai.get("errors") or []),
        "duration_seconds": float(report.get("duration_seconds") or 0.0),
        "mode": report.get("mode") or "",
    }


def _file_fingerprint(path: Optional[Path]) -> str:
    try:
        stat = Path(path).stat()  # type: ignore[arg-type]
    except (OSError, TypeError):
        return ""
    return f"{stat.st_size}:{stat.st_mtime_ns}"


def _content_fingerprint(path: Optional[Path]) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()  # type: ignore[arg-type]
    except (OSError, TypeError):
        return ""


def cached_scene_analysis_report(
    *, video_path: Path, transcript_path: Optional[Path], output_dir: Path, config: SceneAnalysisConfig,
) -> dict[str, Any]:
    """The saved report when it was made for this exact video, transcript and
    settings; {} otherwise (the caller then runs analyze_video_scenes)."""
    report = load_scene_analysis(Path(output_dir) / REPORT_NAME)
    if (
        report.get("version") != SCENE_ANALYSIS_VERSION
        or report.get("config_key") != config.cache_key()
        or report.get("video_fingerprint") != _file_fingerprint(video_path)
        or report.get("transcript_fingerprint") != _content_fingerprint(transcript_path)
        or not report.get("scenes")
    ):
        return {}
    return report


def scene_analysis_issues(
    report: Optional[dict[str, Any]], *, video_path: Path, transcript_path: Optional[Path],
    config: SceneAnalysisConfig,
) -> list[str]:
    """Why a report cannot count as validated for this video, transcript and
    settings; [] when it can. Visual AI is optional: its errors are not issues."""
    if not isinstance(report, dict):
        return ["SCENE_REPORT_MISSING"]
    issues: list[str] = []
    if report.get("version") != SCENE_ANALYSIS_VERSION:
        issues.append("SCENE_REPORT_VERSION_MISMATCH")
    if report.get("config_key") != config.cache_key():
        issues.append("SCENE_REPORT_CONFIG_MISMATCH")
    video_fingerprint = _file_fingerprint(video_path)
    if not video_fingerprint or report.get("video_fingerprint") != video_fingerprint:
        issues.append("SCENE_REPORT_VIDEO_CHANGED")
    if report.get("transcript_fingerprint") != _content_fingerprint(transcript_path):
        issues.append("SCENE_REPORT_TRANSCRIPT_CHANGED")
    scenes = report.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        return issues + ["SCENE_REPORT_NO_SCENES"]
    if "scene_count" in report and report.get("scene_count") != len(scenes):
        issues.append("SCENE_REPORT_COUNT_MISMATCH")
    try:
        duration = float(report.get("duration_seconds") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    previous_end = None
    for scene in scenes:
        start = scene.get("start") if isinstance(scene, dict) else None
        end = scene.get("end") if isinstance(scene, dict) else None
        if not all(type(value) in (int, float) and math.isfinite(value) for value in (start, end)) or end <= start:
            issues.append("SCENE_TIMING_INVALID")
            break
        if (previous_end is not None and start < previous_end - 0.05) or (duration > 0 and end > duration + 1.0):
            issues.append("SCENE_TIMING_INVALID")
            break
        previous_end = end
        if scene.get("scene_type") not in SCENE_TYPES:
            issues.append("SCENE_TYPE_UNKNOWN")
            break
        confidence = scene.get("confidence")
        if type(confidence) not in (int, float) or not 0.0 <= confidence <= 1.0:
            issues.append("SCENE_CONFIDENCE_INVALID")
            break
    return issues


def scene_analysis_receipt(
    report: Optional[dict[str, Any]], *, video_path: Path, transcript_path: Optional[Path],
    config: SceneAnalysisConfig,
) -> Optional[dict[str, Any]]:
    """Validator receipt for a current, coherent report; None leaves the stage unvalidated."""
    if scene_analysis_issues(report, video_path=video_path, transcript_path=transcript_path, config=config):
        return None
    from novelfinder.services.autonomous_accept_reject import validator_receipt

    visual_ai = report.get("visual_ai") or {}
    scenes_sha256 = hashlib.sha256(
        json.dumps(report["scenes"], sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()
    return validator_receipt("scene_analysis_issues", passed=True, evidence={
        "version": report.get("version"),
        "config_key": report.get("config_key"),
        "video_fingerprint": report.get("video_fingerprint"),
        "transcript_fingerprint": report.get("transcript_fingerprint"),
        "scene_count": len(report["scenes"]),
        "scenes_sha256": scenes_sha256,
        "ai_completed_scenes": int(visual_ai.get("completed_scenes") or 0),
        "ai_errors": len(visual_ai.get("errors") or []),
    })


# ── visual AI ───────────────────────────────────────────────────────────────


@lru_cache(maxsize=8)
def _visual_ai_status(model: str) -> tuple[tuple[str, Any], ...]:
    missing = [name for name in ("torch", "transformers", "PIL") if importlib.util.find_spec(name) is None]
    if missing:
        return (("available", False), ("model", model), ("device", ""), ("download_required_maybe", True),
                ("reason", "Pacotes ausentes: " + ", ".join(missing)))

    # UI/status must not load PyTorch, CUDA or cuDNN. The real visual worker
    # validates and imports torch lazily in _VisualLabeler when execution starts.
    device = "cpu"
    try:
        probe = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=1.5,
        )
        if probe.returncode == 0 and probe.stdout.strip():
            device = "cuda"
    except Exception:
        pass

    cached = False
    try:
        from huggingface_hub import try_to_load_from_cache
        cached = isinstance(try_to_load_from_cache(model, "config.json"), str)
    except Exception:
        cached = False
    return (("available", True), ("model", model), ("device", device),
            ("download_required_maybe", not cached), ("reason", ""))

def visual_ai_status(model: str = "") -> dict[str, Any]:
    """Whether the optional visual AI can run here (packages importable), on
    which device, and whether the model still has to be downloaded."""
    return dict(_visual_ai_status(str(model or DEFAULT_VISUAL_AI_MODEL)))


def _parse_ai_label(text: str) -> str:
    value = str(text or "").casefold()
    for phrase, label in _AI_SYNONYMS.items():
        if phrase in value:
            return label
    for label in SCENE_TYPES:
        if re.search(rf"\b{label}\b", value):
            return label
    return ""


def _ollama_vision_model() -> str:
    """Return an installed Ollama vision model, preferring the project default."""
    from http.client import HTTPConnection

    conn = HTTPConnection("127.0.0.1", 11434, timeout=2.5)
    try:
        conn.request("GET", "/api/tags")
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            return ""
        payload = json.loads(response.read().decode("utf-8"))
        names = [str(item.get("name") or "") for item in payload.get("models") or []]
    except Exception:
        return ""
    finally:
        conn.close()
    preferred = ('qwen3-vl:2b-instruct', 'qwen3-vl', 'qwen2.5-vl', 'llava')
    for wanted in preferred:
        for name in names:
            if name == wanted or name.startswith(wanted + ':'):
                return name
    return ''


class _OllamaVisualLabeler:
    """Small local vision labeler using Ollama's multimodal chat API."""

    def __init__(self, model_id: str) -> None:
        self.model_id = str(model_id)

    def label(self, image_path: str) -> tuple[str, str]:
        import base64
        import urllib.request
        encoded = base64.b64encode(Path(image_path).read_bytes()).decode('ascii')
        payload = {
            'model': self.model_id,
            'stream': False,
            'think': False,
            'messages': [{
                'role': 'user',
                'content': _AI_PROMPT + ' Answer with exactly one word from the allowed list.',
                'images': [encoded],
            }],
            'options': {'temperature': 0.0, 'num_predict': 16},
        }
        from http.client import HTTPConnection

        conn = HTTPConnection("127.0.0.1", 11434, timeout=90)
        try:
            conn.request(
                "POST",
                "/api/chat",
                body=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            if not 200 <= response.status < 300:
                raise RuntimeError(f"OLLAMA_HTTP_STATUS_{response.status}")
            envelope = json.loads(response.read().decode("utf-8"))
        finally:
            conn.close()
        raw = str((envelope.get('message') or {}).get('content') or '').strip()
        return _parse_ai_label(raw), raw


class _VisualLabeler:
    """SmolVLM2 through transformers' image-text-to-text classes."""

    def __init__(self, model_id: str, device: str) -> None:
        import torch
        from transformers import AutoProcessor

        try:
            from transformers import AutoModelForImageTextToText as model_class
        except ImportError:  # older transformers
            from transformers import AutoModelForVision2Seq as model_class
        self.torch = torch
        self.device = device or "cpu"
        self.dtype = torch.float16 if self.device == "cuda" else torch.float32
        self.processor = AutoProcessor.from_pretrained(model_id)
        self.model = model_class.from_pretrained(model_id, torch_dtype=self.dtype).to(self.device)
        self.model.eval()

    def label(self, image_path: str) -> tuple[str, str]:
        from PIL import Image

        image = Image.open(image_path).convert("RGB")
        messages = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": _AI_PROMPT}]}]
        prompt = self.processor.apply_chat_template(messages, add_generation_prompt=True)
        inputs = self.processor(text=prompt, images=[image], return_tensors="pt")
        try:
            inputs = inputs.to(self.device, dtype=self.dtype)
        except TypeError:
            inputs = inputs.to(self.device)
        with self.torch.inference_mode():
            generated = self.model.generate(**inputs, do_sample=False, max_new_tokens=12)
        new_tokens = generated[:, inputs["input_ids"].shape[1]:]
        text = self.processor.batch_decode(new_tokens, skip_special_tokens=True)[0].strip()
        return _parse_ai_label(text), text


def _review_with_visual_ai(
    scenes: list[dict[str, Any]], config: SceneAnalysisConfig,
    reservation_factory: Optional[Callable[[], Any]], progress: Optional[ProgressCallback],
) -> dict[str, Any]:
    uncertain = [scene for scene in scenes if float(scene["confidence"]) < config.ai_confidence_below]
    report: dict[str, Any] = {
        "enabled": bool(config.ai_enabled), "available": False, "model": config.ai_model, "device": "",
        "candidate_scenes": len(uncertain) if config.ai_enabled else 0,
        "attempted_scenes": 0, "completed_scenes": 0, "errors": [], "backend": "",
    }
    if not config.ai_enabled:
        return report
    ollama_model = _ollama_vision_model()
    status = visual_ai_status(config.ai_model)
    if ollama_model:
        report.update(available=True, model=ollama_model, device="ollama", backend="ollama_vision")
    else:
        report.update(available=bool(status["available"]), device=status.get("device") or "", backend="transformers_smolvlm")
        if not status["available"]:
            report["reason"] = status.get("reason") or ""
            return report
    targets = sorted(
        (scene for scene in uncertain if scene.get("keyframe_path")), key=lambda scene: float(scene["confidence"]),
    )[: max(0, int(config.ai_max_scenes))]
    if not targets:
        return report
    try:
        reservation = reservation_factory() if callable(reservation_factory) else None
    except Exception as exc:
        report["errors"].append(f"GPU indisponível para a IA visual: {exc}"[:300])
        return report
    try:
        with reservation if reservation is not None else nullcontext():
            if progress:
                progress(f"IA visual: carregando {report['model']}...", 0.9)
            labeler = _OllamaVisualLabeler(ollama_model) if ollama_model else _VisualLabeler(config.ai_model, report["device"])
            for position, scene in enumerate(targets, start=1):
                if progress:
                    progress(f"IA visual: conferindo cena {position}/{len(targets)}...", 0.9 + 0.08 * position / len(targets))
                report["attempted_scenes"] += 1
                try:
                    label, raw = labeler.label(str(scene["keyframe_path"]))
                except Exception as exc:
                    report["errors"].append(f"cena {scene['scene_id']}: {exc}"[:300])
                    continue
                scene["ai_checked"] = True
                scene["ai_answer"] = raw[:120]
                if label:
                    scene["ai_label"] = label
                    scene["scene_type"] = label
                    scene["confidence"] = round(max(float(scene["confidence"]), 0.75), 3)
                    report["completed_scenes"] += 1
    except Exception as exc:
        report["errors"].append(f"IA visual indisponível: {exc}"[:300])
    return report


# ── local analysis ──────────────────────────────────────────────────────────


def _ffmpeg() -> str:
    from novelfinder.services.dubbing import resolve_ffmpeg_executable

    executable = resolve_ffmpeg_executable()
    if not executable:
        raise RuntimeError("ffmpeg não encontrado; instale o ffmpeg para analisar cenas.")
    return str(executable)


def _video_duration(video_path: Path) -> float:
    import cv2

    capture = cv2.VideoCapture(str(video_path))
    try:
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
        frames = float(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
    finally:
        capture.release()
    return frames / fps if fps > 0 and frames > 0 else 0.0


def _sample_frames(video_path: Path, fps: float) -> Iterator[tuple[float, Any]]:
    """Low-resolution BGR frames at `fps`, decoded by ffmpeg in one pass."""
    import numpy as np

    frame_bytes = _SAMPLE_WIDTH * _SAMPLE_HEIGHT * 3
    command = [
        _ffmpeg(), "-v", "error", "-nostdin", "-hwaccel", "auto", "-i", str(video_path), "-an", "-sn",
        "-vf", f"fps={fps},scale={_SAMPLE_WIDTH}:{_SAMPLE_HEIGHT}", "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1",
    ]
    with tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=stderr)
        index = 0
        try:
            assert process.stdout is not None
            while True:
                buffer = process.stdout.read(frame_bytes)
                if len(buffer) < frame_bytes:
                    break
                yield index / fps, np.frombuffer(buffer, dtype=np.uint8).reshape(_SAMPLE_HEIGHT, _SAMPLE_WIDTH, 3)
                index += 1
        finally:
            if process.stdout:
                process.stdout.close()
            code = process.wait()
        if index == 0:
            stderr.seek(0)
            detail = stderr.read().decode("utf-8", "replace").strip()[-400:]
            raise RuntimeError(f"ffmpeg não leu nenhum frame do vídeo (código {code}). {detail}".strip())


def _speech_segments(transcript_path: Optional[Path]) -> list[tuple[float, float, str]]:
    if not transcript_path:
        return []
    transcript_path = Path(transcript_path)
    sidecar = transcript_path.with_suffix(".segments.json")
    try:
        payload = json.loads(sidecar.read_text(encoding="utf-8"))
        segments = [
            (float(item["start"]), float(item["end"]), str(item.get("text") or ""))
            for item in payload.get("segments") or [] if isinstance(item, dict) and "start" in item and "end" in item
        ]
        if segments:
            return segments
    except (OSError, ValueError, KeyError, TypeError):
        pass
    starts: list[tuple[float, str]] = []
    try:
        lines = transcript_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        match = _TIMESTAMP_RE.match(line.strip())
        if match:
            seconds = int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3).replace(",", "."))
            starts.append((seconds, match.group(4)))
    return [
        (start, starts[index + 1][0] if index + 1 < len(starts) else start + 4.0, text)
        for index, (start, text) in enumerate(starts)
    ]


def _histogram(frame: Any) -> Any:
    import cv2

    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    histogram = cv2.calcHist([hsv], [0, 1], None, [32, 32], [0, 180, 0, 256])
    cv2.normalize(histogram, histogram)
    return histogram


def _distance(first: Any, second: Any) -> float:
    import cv2

    return float(cv2.compareHist(first, second, cv2.HISTCMP_BHATTACHARYYA))


@lru_cache(maxsize=1)
def _face_cascade() -> Any:
    """None when this OpenCV build has no Haar cascades (OpenCV 5 moved them
    out of the main package, and a second opencv-python install pulled in by
    another library can shadow the pinned 4.x one)."""
    import cv2

    classifier = getattr(cv2, "CascadeClassifier", None)
    folder = getattr(getattr(cv2, "data", None), "haarcascades", "")
    if classifier is None or not folder:
        return None
    cascade = classifier(str(Path(folder) / "haarcascade_frontalface_default.xml"))
    return None if cascade.empty() else cascade


def _read_frames_at(capture: Any, seconds: float, count: int, step: int) -> list[Any]:
    import cv2

    capture.set(cv2.CAP_PROP_POS_MSEC, max(0.0, seconds) * 1000.0)
    frames: list[Any] = []
    for index in range(count * step):
        ok, frame = capture.read()
        if not ok:
            break
        if index % step == 0:
            frames.append(frame)
    return frames


def _resize_to_width(frame: Any, width: int) -> Any:
    import cv2

    height, current = frame.shape[:2]
    if current <= width:
        return frame
    return cv2.resize(frame, (width, int(height * width / current)), interpolation=cv2.INTER_AREA)


def _faces_and_mouth(frames: list[Any]) -> tuple[int, bool, float]:
    """Faces on the first frame; for the largest one, how much its mouth
    region changes across the following frames (0 still … 1 lots)."""
    import cv2
    import numpy as np

    cascade = _face_cascade()
    if cascade is None or not frames:
        return 0, False, 0.0
    first = _resize_to_width(frames[0], 640)
    gray = cv2.cvtColor(first, cv2.COLOR_BGR2GRAY)
    height, width = gray.shape[:2]
    side = max(24, width // 20)
    faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(side, side))
    if len(faces) == 0:
        return 0, False, 0.0
    x, y, w, h = max(faces, key=lambda box: int(box[2]) * int(box[3]))
    close = (w * h) / float(width * height) >= _CLOSE_FACE_AREA
    mouth = (slice(y + int(h * 0.65), y + h), slice(x + int(w * 0.2), x + int(w * 0.8)))
    crops = []
    for frame in frames:
        frame_gray = cv2.cvtColor(_resize_to_width(frame, 640), cv2.COLOR_BGR2GRAY)
        if frame_gray.shape[:2] == (height, width):
            crops.append(frame_gray[mouth].astype(np.int16))
    changes = [float(np.mean(np.abs(later - earlier))) for earlier, later in zip(crops, crops[1:]) if later.size]
    activity = min(1.0, (statistics.fmean(changes) / 255.0) * 6.0) if changes else 0.0
    return int(len(faces)), bool(close), round(activity, 3)


def _classify(
    *, index: int, duration: float, speech_ratio: float, faces: int, close_face: bool, movement: float,
) -> tuple[str, float]:
    """Rule-based scene type with a confidence in [0, 1]; low-confidence
    scenes are the ones the visual AI may re-check."""
    if index > 0 and duration < 1.0 and speech_ratio < 0.2:
        return "transition", 0.55
    if faces >= 3:
        return "crowd", min(0.9, 0.6 + 0.05 * (faces - 3))
    if speech_ratio >= 0.35 and faces >= 1:
        return "dialogue", min(0.95, 0.6 + 0.25 * min(1.0, speech_ratio) + (0.1 if close_face else 0.0))
    if movement >= 0.45:
        return "action", min(0.9, 0.45 + 0.45 * movement)
    if speech_ratio >= 0.35:
        # Speech with no detected face: narration, or dialogue with faces the
        # cascade missed (stylized art) — deliberately left uncertain.
        return "narration", 0.45
    if speech_ratio < 0.1 and movement < 0.2 and (index == 0 or duration >= 2.0):
        return "establishing", 0.5
    return "other", 0.3


def _cut_points(histograms: list[Any], times: list[float], config: SceneAnalysisConfig) -> list[int]:
    cuts: list[tuple[float, int]] = []
    last_cut_time = 0.0
    for index in range(1, len(histograms)):
        distance = _distance(histograms[index - 1], histograms[index])
        if distance >= config.cut_threshold and times[index] - last_cut_time >= config.min_scene_seconds:
            cuts.append((distance, index))
            last_cut_time = times[index]
    if len(cuts) + 1 > config.max_scenes:
        cuts = sorted(cuts, reverse=True)[: max(0, config.max_scenes - 1)]
    return sorted(index for _, index in cuts)


def analyze_video_scenes(
    *, video_path: Path, transcript_path: Optional[Path], output_dir: Path, config: SceneAnalysisConfig,
    progress: Optional[ProgressCallback] = None, force: bool = False,
    visual_ai_reservation: Optional[Callable[[], Any]] = None,
) -> dict[str, Any]:
    import cv2
    import numpy as np

    video_path, output_dir = Path(video_path), Path(output_dir)
    if not force:
        cached = cached_scene_analysis_report(
            video_path=video_path, transcript_path=transcript_path, output_dir=output_dir, config=config,
        )
        if cached:
            return cached
    if config.mode == "off":
        return {"version": SCENE_ANALYSIS_VERSION, "mode": "off", "scenes": [], "scene_count": 0, "visual_ai": {}}
    if not video_path.is_file():
        raise FileNotFoundError(f"Vídeo não encontrado: {video_path}")

    def emit(message: str, value: float) -> None:
        if progress:
            progress(message, max(0.0, min(1.0, value)))

    started = time.monotonic()
    duration = _video_duration(video_path)
    emit("Lendo o vídeo para detectar cortes de cena...", 0.02)
    times: list[float] = []
    histograms: list[Any] = []
    motions: list[float] = [0.0]
    previous_gray = None
    for seconds, frame in _sample_frames(video_path, config.sample_fps):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if previous_gray is not None:
            motions.append(float(np.mean(cv2.absdiff(gray, previous_gray))) / 255.0)
        previous_gray = gray
        times.append(seconds)
        histograms.append(_histogram(frame))
        if duration and len(times) % 50 == 0:
            emit(f"Detectando cortes: {int(seconds)}s de {int(duration)}s...", 0.05 + 0.45 * seconds / duration)
    duration = max(duration, (times[-1] + 1.0 / config.sample_fps) if times else 0.0)

    cuts = _cut_points(histograms, times, config)
    bounds = list(zip([0, *cuts], [*cuts, len(times)]))
    speech = _speech_segments(transcript_path)
    keyframes_dir = output_dir / "scene_keyframes"
    keyframes_dir.mkdir(parents=True, exist_ok=True)
    for stale in keyframes_dir.glob("scene_*.jpg"):
        stale.unlink(missing_ok=True)

    capture = cv2.VideoCapture(str(video_path))
    native_fps = float(capture.get(cv2.CAP_PROP_FPS) or 24.0)
    mouth_step = max(1, int(round(native_fps * 0.15)))
    scenes: list[dict[str, Any]] = []
    try:
        for scene_index, (first, last) in enumerate(bounds):
            start = times[first]
            end = min(duration, times[last] if last < len(times) else duration)
            length = max(0.0, end - start)
            middle = start + length / 2.0
            spoken = 0.0
            characters = 0
            for seg_start, seg_end, text in speech:
                overlap = min(end, seg_end) - max(start, seg_start)
                if overlap > 0:
                    spoken += overlap
                    characters += int(len(re.sub(r"\s+", "", text)) * overlap / max(0.001, seg_end - seg_start))
            speech_ratio = min(1.0, spoken / length) if length else 0.0
            scene_motion = motions[first + 1:last] if last - first > 1 else []
            movement = min(1.0, statistics.fmean(scene_motion) * 5.0) if scene_motion else 0.0

            frames = _read_frames_at(capture, middle, count=4, step=mouth_step)
            keyframe_path = ""
            faces, close_face, mouth_activity = 0, False, 0.0
            if frames:
                keyframe = keyframes_dir / f"scene_{scene_index + 1:04d}.jpg"
                if cv2.imwrite(str(keyframe), _resize_to_width(frames[0], _KEYFRAME_MAX_WIDTH), [cv2.IMWRITE_JPEG_QUALITY, 88]):
                    keyframe_path = str(keyframe)
                if config.detect_faces:
                    faces, close_face, mouth_activity = _faces_and_mouth(frames)
            scene_type, confidence = _classify(
                index=scene_index, duration=length, speech_ratio=speech_ratio, faces=faces,
                close_face=close_face, movement=movement,
            )
            scenes.append({
                "scene_id": scene_index + 1, "start": round(start, 3), "end": round(end, 3),
                "duration": round(length, 3), "scene_type": scene_type, "confidence": round(confidence, 3),
                "people_visible": faces, "close_face": close_face, "mouth_activity": mouth_activity,
                "movement": round(movement, 3), "speech_ratio": round(speech_ratio, 3),
                "speech_chars_per_second": round(characters / length, 3) if length else 0.0,
                "keyframe_path": keyframe_path, "duplicate_of": None, "rate_adjustment_percent": 0,
                "_histogram": histograms[(first + last - 1) // 2] if last > first else histograms[first],
            })
            if scene_index % 5 == 0:
                emit(f"Analisando cena {scene_index + 1}/{len(bounds)}...", 0.5 + 0.38 * (scene_index + 1) / len(bounds))
    finally:
        capture.release()

    for index, scene in enumerate(scenes):
        for earlier in scenes[: max(0, index - 1)]:
            if _distance(earlier["_histogram"], scene["_histogram"]) < _DUPLICATE_DISTANCE:
                scene["duplicate_of"] = earlier["scene_id"]
                break
    densities = [scene["speech_chars_per_second"] for scene in scenes if scene["speech_chars_per_second"] > 0]
    median_density = statistics.median(densities) if densities else 0.0
    for scene in scenes:
        scene.pop("_histogram", None)
        if median_density and scene["speech_chars_per_second"] > 0:
            # Denser speech than the video's typical scene -> the dub must speak faster there.
            ratio = scene["speech_chars_per_second"] / median_density
            scene["rate_adjustment_percent"] = int(max(-15, min(15, round((ratio - 1.0) * 50))))

    visual_ai = _review_with_visual_ai(scenes, config, visual_ai_reservation, progress)
    report = {
        "version": SCENE_ANALYSIS_VERSION, "mode": config.mode, "config": asdict(config),
        "config_key": config.cache_key(), "video_path": str(video_path),
        "video_fingerprint": _file_fingerprint(video_path), "transcript_fingerprint": _content_fingerprint(transcript_path),
        "duration_seconds": round(duration, 3), "sample_fps": config.sample_fps, "sampled_frames": len(times),
        "face_detection": bool(config.detect_faces and _face_cascade() is not None),
        "scene_count": len(scenes), "scenes": scenes, "visual_ai": visual_ai,
        "elapsed_seconds": round(time.monotonic() - started, 2), "created_at_unix": time.time(),
    }
    from novelfinder.services.safe_io import atomic_write_json

    atomic_write_json(output_dir / REPORT_NAME, report)
    ai_completed = int((visual_ai or {}).get("completed_scenes") or 0)
    if config.ai_enabled and ai_completed <= 0:
        reason = str((visual_ai or {}).get("reason") or "").strip()
        errors = (visual_ai or {}).get("errors") or []
        detail = reason or (str(errors[0]) if errors else "nenhuma cena foi concluida pela IA visual")
        emit(f"Analise local concluida, mas IA visual indisponivel: {detail}", 1.0)
    elif config.ai_enabled:
        emit(f"Analise visual com IA concluida: {len(scenes)} cenas; {ai_completed} revisadas por {visual_ai.get('model') or 'IA visual'}.", 1.0)
    else:
        emit(f"Analise visual local concluida: {len(scenes)} cenas (IA visual desativada pelo modo).", 1.0)
    return report
