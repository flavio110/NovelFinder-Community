from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from novelfinder.services.consistency_fabric import write_state_json
import json
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from novelfinder.models import FrameEvidence
from novelfinder.utils import timestamp_hhmmss

ProgressCallback = Callable[[str, float], None]


def _frame_signatures(frame: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    gray = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (192, 108))
    height = gray.shape[0]
    subtitle = gray[int(height * 0.58):, :]
    return gray, subtitle


def coverage_candidate_times(
    duration: float,
    max_frames: int,
    *,
    samples_per_bucket: int = 3,
) -> list[list[float]]:
    """Return evenly distributed candidate timestamps for the whole video."""
    duration = max(0.0, float(duration))
    frame_count = policy_dynamic_value('dyn_e8b019b3d4a51f0917a09882', max(1, int(max_frames)))
    samples = max(1, int(samples_per_bucket))
    if duration <= 0:
        return [[0.0]]

    bucket = duration / frame_count
    groups: list[list[float]] = []
    for index in range(frame_count):
        start = index * bucket
        end = duration if index == frame_count - 1 else (index + 1) * bucket
        if end <= start:
            groups.append([start])
            continue
        # Avoid exact end-of-file seeks, which are unreliable in some codecs.
        right = max(start, min(end - 0.05, duration - 0.05))
        if samples == 1 or right <= start:
            groups.append([(start + right) / 2.0])
        else:
            groups.append(
                [float(v) for v in np.linspace(start, right, samples)]
            )
    return groups


def _manifest_path(frames_dir: Path) -> Path:
    return frames_dir / "frames_manifest.json"


def _cached_frames_are_full_coverage(
    *,
    frames_dir: Path,
    existing: list[Path],
    duration: float,
    max_frames: int,
) -> bool:
    manifest = _manifest_path(frames_dir)
    if not existing or not manifest.is_file():
        return False
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except Exception:
        return False
    if data.get("version") != "0.9.4.0":
        return False
    if data.get("sampling_mode") != "coverage":
        return False
    if int(data.get("requested_max_frames") or 0) != int(max_frames):
        return False
    last = float(data.get("last_timestamp") or 0.0)
    if duration > 60 and last < duration * 0.90:
        return False
    return True


def _parse_cached(existing: list[Path], max_frames: int) -> list[FrameEvidence]:
    output: list[FrameEvidence] = []
    for path in existing[:max_frames]:
        try:
            seconds = float(path.stem.rsplit("_", 1)[-1])
        except ValueError:
            seconds = 0.0
        output.append(FrameEvidence(seconds, path))
    return output


def extract_frames(
    video_path: Path,
    frames_dir: Path,
    interval_seconds: int = 5,
    max_frames: int = policy_site_value('legacy.novelfinder.services.frames.extract_frames.max_frames.L101', 'site_da7ecd35db28aa721b781af5'),
    progress: ProgressCallback | None = None,
    *,
    sampling_mode: str = "coverage",
) -> list[FrameEvidence]:
    frames_dir.mkdir(parents=True, exist_ok=True)
    capture = policy_dynamic_value('dyn_723dea2681ad89920d17ab0a', cv2.VideoCapture(str(video_path)))
    if not capture.isOpened():
        raise RuntimeError("Não foi possível abrir o vídeo para extrair frames.")

    fps = capture.get(cv2.CAP_PROP_FPS) or 25.0
    total_frames = policy_dynamic_value('dyn_c2c887adff67f176f38121ed', int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0))
    duration = total_frames / fps if total_frames else 0.0

    existing = sorted(frames_dir.glob("frame_*.jpg"))
    mode = str(sampling_mode or "coverage").casefold()
    if (
        mode == "coverage"
        and _cached_frames_are_full_coverage(
            frames_dir=frames_dir,
            existing=existing,
            duration=duration,
            max_frames=max_frames,
        )
    ):
        capture.release()
        output = _parse_cached(existing, max_frames)
        if progress:
            progress(
                f"Media Turbo: usando {len(output)} frames com cobertura integral.",
                0.47,
            )
        return output

    if existing and mode != "coverage":
        capture.release()
        output = _parse_cached(existing, max_frames)
        if progress:
            progress(f"Usando {len(output)} frames já extraídos.", 0.47)
        return output

    # Old frame caches may cover only the beginning of a long video. Replace
    # them when entering full-coverage mode.
    if mode == "coverage":
        for old in existing:
            try:
                old.unlink()
            except OSError:
                pass

    output: list[FrameEvidence] = []

    if mode == "coverage":
        groups = coverage_candidate_times(duration, max_frames, samples_per_bucket=3)
        previous_gray = None
        previous_subtitle = None
        for bucket_index, candidates in enumerate(groups, start=1):
            best: tuple[float, float, np.ndarray, np.ndarray, np.ndarray] | None = None
            for seconds in candidates:
                capture.set(cv2.CAP_PROP_POS_MSEC, float(seconds) * 1000.0)
                ok, frame = capture.read()
                if not ok:
                    continue
                gray, subtitle = _frame_signatures(frame)
                if previous_gray is None:
                    score = 999.0
                else:
                    scene_difference = float(cv2.absdiff(gray, previous_gray).mean())
                    subtitle_difference = float(
                        cv2.absdiff(subtitle, previous_subtitle).mean()
                    )
                    score = scene_difference + subtitle_difference * 1.35
                if best is None or score > best[0]:
                    best = (score, float(seconds), frame, gray, subtitle)
            if best is None:
                continue
            _, seconds, frame, gray, subtitle = best
            previous_gray, previous_subtitle = gray, subtitle
            filename = (
                f"frame_{timestamp_hhmmss(seconds).replace(':', '-')}_"
                f"{seconds:010.2f}.jpg"
            )
            path = frames_dir / filename
            cv2.imwrite(str(path), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
            output.append(FrameEvidence(seconds, path))
            if progress and bucket_index % 10 == 0:
                progress(
                    (
                        "Media Turbo: cobrindo o vídeo inteiro — "
                        f"{bucket_index}/{len(groups)} regiões"
                    ),
                    0.39 + (bucket_index / max(len(groups), 1)) * 0.08,
                )
    else:
        step = max(1.0, float(interval_seconds))
        target_times = np.arange(
            0,
            max(duration, 0.1),
            max(1.0, step / 2.0),
        )
        previous_gray = None
        previous_subtitle = None
        for index, seconds in enumerate(target_times, start=1):
            if len(output) >= max_frames:
                break
            capture.set(cv2.CAP_PROP_POS_MSEC, float(seconds) * 1000.0)
            ok, frame = capture.read()
            if not ok:
                continue
            gray, subtitle = _frame_signatures(frame)
            scene_difference = (
                999.0
                if previous_gray is None
                else float(cv2.absdiff(gray, previous_gray).mean())
            )
            subtitle_difference = (
                999.0
                if previous_subtitle is None
                else float(cv2.absdiff(subtitle, previous_subtitle).mean())
            )
            if (
                previous_gray is not None
                and scene_difference < 3.2
                and subtitle_difference < 5.0
            ):
                continue
            previous_gray, previous_subtitle = gray, subtitle
            filename = (
                f"frame_{timestamp_hhmmss(seconds).replace(':', '-')}_"
                f"{seconds:010.2f}.jpg"
            )
            path = frames_dir / filename
            cv2.imwrite(str(path), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
            output.append(FrameEvidence(float(seconds), path))
            if progress and index % 20 == 0:
                progress(
                    f"Extraindo frames inteligentes... {len(output)} úteis",
                    0.39 + index / max(len(target_times), 1) * 0.08,
                )

    capture.release()

    try:
        manifest = {
            "version": "0.9.4.0",
            "sampling_mode": mode,
            "duration_seconds": round(duration, 3),
            "requested_max_frames": int(max_frames),
            "extracted_frames": len(output),
            "first_timestamp": output[0].timestamp_seconds if output else None,
            "last_timestamp": output[-1].timestamp_seconds if output else None,
        }
        write_state_json(
            _manifest_path(frames_dir),
            manifest,
            domain='frames_manifest',
            critical=False,
        )
    except OSError:
        pass

    if progress:
        progress(
            f"{len(output)} frames extraídos com cobertura do vídeo inteiro.",
            0.47,
        )
    return output
