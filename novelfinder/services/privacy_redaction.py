from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from novelfinder.services.safe_io import atomic_write_json

PRIVACY_REDACTION_VERSION = "0.9.11.4-r7.3"
# Brazilian legacy and Mercosul plate-like tokens. Matching is intentionally a review cue,
# not proof that a token is a real plate.
_PLATE_RE = re.compile(r"(?<![A-Z0-9])(?:[A-Z]{3}[- ]?\d[A-Z0-9]\d{2}|[A-Z]{3}[- ]?\d{4})(?![A-Z0-9])", re.I)


@dataclass(frozen=True)
class RedactionRegion:
    start_seconds: float
    end_seconds: float
    left: float
    top: float
    right: float
    bottom: float
    reason: str = "possible_license_plate"
    confidence: float = 0.0

    def normalized(self) -> "RedactionRegion":
        left, right = sorted((max(0.0, min(1.0, self.left)), max(0.0, min(1.0, self.right))))
        top, bottom = sorted((max(0.0, min(1.0, self.top)), max(0.0, min(1.0, self.bottom))))
        return RedactionRegion(
            start_seconds=max(0.0, self.start_seconds), end_seconds=max(self.start_seconds, self.end_seconds),
            left=left, top=top, right=right, bottom=bottom, reason=self.reason,
            confidence=max(0.0, min(1.0, self.confidence)),
        )


def _ffmpeg_timeout() -> float:
    """Mesma convenção de dubbing_core/ffmpeg.py: NOVELFINDER_FFMPEG_TIMEOUT_SECONDS, padrão 3600."""
    try:
        value = float(os.getenv("NOVELFINDER_FFMPEG_TIMEOUT_SECONDS", "3600"))
    except ValueError:
        value = 3600.0
    return value if value > 0 else 3600.0


def detect_plate_text(text: object) -> list[str]:
    return [item.upper().replace(" ", "").replace("-", "-") for item in _PLATE_RE.findall(str(text or "").upper())]


def regions_from_ocr_records(records: Iterable[dict[str, Any]], *, hold_seconds: float = 2.0) -> list[RedactionRegion]:
    """Create reviewable blur suggestions from OCR detections with normalized boxes."""
    output: list[RedactionRegion] = []
    for record in records:
        timestamp = float(record.get("timestamp_seconds") or 0.0)
        for item in record.get("detections") if isinstance(record.get("detections"), list) else []:
            if not isinstance(item, dict) or not detect_plate_text(item.get("text")):
                continue
            bbox = item.get("normalized_bbox") if isinstance(item.get("normalized_bbox"), dict) else {}
            try:
                region = RedactionRegion(
                    start_seconds=timestamp,
                    end_seconds=timestamp + max(0.2, hold_seconds),
                    left=float(bbox["left"]), top=float(bbox["top"]),
                    right=float(bbox["right"]), bottom=float(bbox["bottom"]),
                    confidence=float(item.get("confidence") or 0.0),
                ).normalized()
            except (KeyError, TypeError, ValueError):
                continue
            if region.right - region.left >= 0.005 and region.bottom - region.top >= 0.005:
                output.append(region)
    return output


def build_privacy_redaction_report(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    regions = regions_from_ocr_records(records)
    return {
        "version": PRIVACY_REDACTION_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source": "OCR local com coordenadas",
        "automatic_action": "nenhuma; regiões aguardam aplicação em cópia derivada",
        "regions": [asdict(item) for item in regions],
        "summary": {"possible_license_plates": len(regions), "requires_review": bool(regions)},
    }


def write_privacy_redaction_report(path: Path | str, records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    report = build_privacy_redaction_report(records)
    atomic_write_json(Path(path), report)
    return report


def apply_privacy_redactions(
    *,
    source_video_path: Path | str,
    output_video_path: Path | str,
    regions: Iterable[RedactionRegion | dict[str, Any]],
    ffmpeg_path: str | None = None,
) -> dict[str, Any]:
    """Blur approved regions into a new video file; source media is never modified."""
    import os
    import shutil
    import subprocess
    import tempfile

    source = Path(source_video_path).resolve()
    output = Path(output_video_path).resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Vídeo não encontrado: {source}")
    if source == output:
        raise ValueError("A cópia protegida deve usar um caminho diferente do vídeo-fonte.")
    parsed: list[RedactionRegion] = []
    for item in regions:
        try:
            parsed.append(item.normalized() if isinstance(item, RedactionRegion) else RedactionRegion(**item).normalized())
        except (TypeError, ValueError):
            continue
    if not parsed:
        raise ValueError("Nenhuma região de privacidade válida foi informada.")
    executable = ffmpeg_path or shutil.which("ffmpeg")
    if not executable:
        raise RuntimeError("FFmpeg é necessário para preservar o áudio na cópia protegida.")
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError("OpenCV indisponível para aplicar o desfoque.") from exc

    capture = cv2.VideoCapture(str(source))
    if not capture.isOpened():
        raise RuntimeError("OpenCV não conseguiu abrir o vídeo-fonte.")
    fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0) or 30.0
    width, height = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)), int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if width < 2 or height < 2:
        capture.release()
        raise RuntimeError("Dimensões de vídeo inválidas.")
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix="novelfinder_privacy_", suffix=".mp4", dir=str(output.parent))
    os.close(descriptor)
    temporary = Path(temporary_name)
    writer = cv2.VideoWriter(str(temporary), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    if not writer.isOpened():
        capture.release()
        temporary.unlink(missing_ok=True)
        raise RuntimeError("OpenCV não conseguiu criar a cópia protegida.")
    frame_index = 0
    applied_frames = 0
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            current = frame_index / fps
            changed = False
            for region in parsed:
                if not region.start_seconds <= current <= region.end_seconds:
                    continue
                x1, x2 = int(region.left * width), int(region.right * width)
                y1, y2 = int(region.top * height), int(region.bottom * height)
                if x2 - x1 < 2 or y2 - y1 < 2:
                    continue
                roi = frame[y1:y2, x1:x2]
                kernel = max(3, (min(roi.shape[:2]) // 3) | 1)
                frame[y1:y2, x1:x2] = cv2.GaussianBlur(roi, (kernel, kernel), 0)
                changed = True
            if changed:
                applied_frames += 1
            writer.write(frame)
            frame_index += 1
    finally:
        writer.release()
        capture.release()
    command = [str(executable), "-y", "-i", str(temporary), "-i", str(source), "-map", "0:v:0", "-map", "1:a?", "-c:v", "copy", "-c:a", "copy", "-movflags", "+faststart", str(output)]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   timeout=_ffmpeg_timeout(), check=False)
    except subprocess.TimeoutExpired:
        temporary.unlink(missing_ok=True)
        output.unlink(missing_ok=True)
        raise RuntimeError(f"FFmpeg excedeu {int(_ffmpeg_timeout())} s na cópia protegida: {source}") from None
    temporary.unlink(missing_ok=True)
    if completed.returncode != 0 or not output.is_file() or output.stat().st_size == 0:
        output.unlink(missing_ok=True)
        raise RuntimeError("FFmpeg não conseguiu finalizar a cópia protegida: " + (completed.stderr or completed.stdout)[-600:])
    return {
        "version": PRIVACY_REDACTION_VERSION,
        "source_video_path": str(source),
        "output_video_path": str(output),
        "source_preserved": True,
        "regions_applied": len(parsed),
        "frames_with_redaction": applied_frames,
    }
