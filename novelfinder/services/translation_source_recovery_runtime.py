"""Bounded, offline ASR evidence collection for translation source recovery."""
from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable


def _media_sha256(path: Path) -> str:
    """Hash the entire source media with bounded memory for ASR provenance."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def find_cached_whisper_model(project_root: Path | str | None = None) -> Path | None:
    """Find an already cached faster-whisper model without downloading one."""
    configured = str(os.environ.get("NOVELFINDER_SOURCE_RECOVERY_WHISPER_MODEL") or "").strip()
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured))
    root = Path(project_root) if project_root else Path(
        os.environ.get("NOVELFINDER_ROOT") or Path(__file__).resolve().parents[2]
    )
    candidates.extend([
        root / "models" / "faster-whisper-small",
        root / "models" / "whisper-small",
    ])
    hf_home = Path(os.environ.get("HF_HOME") or (Path.home() / ".cache" / "huggingface"))
    hub = hf_home / "hub"
    for family in (
        "models--Systran--faster-whisper-small",
        "models--Systran--faster-whisper-base",
        "models--Systran--faster-whisper-tiny",
    ):
        snapshots = hub / family / "snapshots"
        if snapshots.is_dir():
            candidates.extend(sorted(snapshots.iterdir(), reverse=True))
    for candidate in candidates:
        if candidate.is_dir() and (candidate / "model.bin").is_file():
            return candidate
    return None


def _default_model_factory(model_path: Path) -> Any:
    from faster_whisper import WhisperModel

    return WhisperModel(
        str(model_path),
        device="cpu",
        compute_type="int8",
        cpu_threads=max(2, min(6, os.cpu_count() or 4)),
        local_files_only=True,
    )


def _ffmpeg_path(project_root: Path, configured: Path | str | None) -> str:
    if configured:
        return str(configured)
    bundled = project_root / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
    return str(bundled) if bundled.is_file() else "ffmpeg"


def collect_local_asr_evidence(
    *,
    media_path: Path | str,
    windows: Iterable[tuple[float, float]],
    project_root: Path | str | None = None,
    ffmpeg: Path | str | None = None,
    model_factory: Callable[[Path], Any] | None = None,
    runner: Callable[..., Any] = subprocess.run,
    max_window_seconds: float = 12.0,
    max_windows: int = 12,
    source_intervals: Iterable[Any] | None = None,
) -> dict[str, Any]:
    """Transcribe a few short windows with a cached local model.

    The function never resolves a remote model name and never changes source
    artifacts. Every returned ASR timestamp is absolute in the source media.
    """
    media = Path(media_path)
    root = Path(project_root) if project_root else Path(
        os.environ.get("NOVELFINDER_ROOT") or Path(__file__).resolve().parents[2]
    )
    report: dict[str, Any] = {
        "schema_version": 1,
        "engine": "faster_whisper",
        "offline": True,
        "media_path": str(media),
        "media_size": int(media.stat().st_size) if media.is_file() else 0,
        "windows": [],
        "verified": False,
    }
    if not media.is_file():
        report["status"] = "media_missing"
        return report
    selected: list[tuple[float, float]] = []
    for raw_start, raw_end in windows:
        try:
            start = max(0.0, float(raw_start))
            end = float(raw_end)
        except (TypeError, ValueError):
            continue
        if end <= start or end - start > float(max_window_seconds):
            continue
        pair = (round(start, 3), round(end, 3))
        if pair not in selected:
            selected.append(pair)
        if len(selected) >= max(1, int(max_windows)):
            break
    if not selected:
        report["status"] = "no_valid_windows"
        return report
    model_path = find_cached_whisper_model(root)
    if model_path is None:
        report["status"] = "cached_model_missing"
        return report
    report["model_path"] = str(model_path)
    try:
        model = (model_factory or _default_model_factory)(model_path)
    except Exception as exc:
        report.update(status="model_load_failed", error_type=type(exc).__name__)
        return report
    try:
        original_media_sha256 = _media_sha256(media)
        original_media_stat = media.stat()
    except OSError as exc:
        report.update(status="media_hash_unavailable", error_type=type(exc).__name__)
        return report
    report["media_sha256"] = original_media_sha256
    ffmpeg_command = _ffmpeg_path(root, ffmpeg)
    completed = 0
    with tempfile.TemporaryDirectory(prefix="nf_source_recovery_") as directory:
        temp_root = Path(directory)
        for index, (start, end) in enumerate(selected):
            window: dict[str, Any] = {
                "start": start,
                "end": end,
                "status": "pending",
                "segments": [],
            }
            sample = temp_root / f"window_{index:03d}.wav"
            command = [
                ffmpeg_command, "-nostdin", "-hide_banner", "-loglevel", "error",
                "-ss", str(start), "-t", str(end - start), "-i", str(media),
                "-vn", "-ac", "1", "-ar", "16000", "-y", str(sample),
            ]
            try:
                runner(command, check=True, timeout=90, capture_output=True)
                if not sample.is_file() or sample.stat().st_size <= 0:
                    raise RuntimeError("audio_extract_missing")
                decoded, info = model.transcribe(
                    str(sample), language="zh", task="transcribe", beam_size=3,
                    word_timestamps=True, vad_filter=False,
                    condition_on_previous_text=False, temperature=0.0,
                )
                rows: list[dict[str, Any]] = []
                for segment in decoded:
                    row = {
                        "start": round(start + float(getattr(segment, "start", 0.0)), 3),
                        "end": round(start + float(getattr(segment, "end", 0.0)), 3),
                        "text": str(getattr(segment, "text", "") or "").strip(),
                        "avg_logprob": round(float(getattr(segment, "avg_logprob", 0.0)), 4),
                        "no_speech_prob": round(float(getattr(segment, "no_speech_prob", 0.0)), 4),
                        "words": [],
                    }
                    for word in (getattr(segment, "words", None) or []):
                        row["words"].append({
                            "start": round(start + float(getattr(word, "start", 0.0)), 3),
                            "end": round(start + float(getattr(word, "end", 0.0)), 3),
                            "text": str(getattr(word, "word", "") or "").strip(),
                            "probability": round(float(getattr(word, "probability", 0.0)), 4),
                        })
                    if row["text"] and row["end"] > row["start"]:
                        rows.append(row)
                window.update({
                    "status": "complete",
                    "segments": rows,
                    "language": str(getattr(info, "language", "") or ""),
                    "language_probability": round(float(getattr(info, "language_probability", 0.0)), 4),
                })
                completed += 1
            except Exception as exc:
                window.update(status="failed", error_type=type(exc).__name__)
            report["windows"].append(window)
    try:
        final_media_sha256 = _media_sha256(media)
        final_media_stat = media.stat()
    except OSError as exc:
        report.update(status="media_hash_unavailable_after_asr", error_type=type(exc).__name__)
        report["media_sha256"] = ""
        report["completed_windows"] = completed
        report["requested_windows"] = len(selected)
        return report
    media_unchanged = (
        original_media_sha256 == final_media_sha256
        and original_media_stat.st_size == final_media_stat.st_size
        and original_media_stat.st_mtime_ns == final_media_stat.st_mtime_ns
    )
    report["verified"] = completed == len(selected) and media_unchanged
    report["status"] = (
        "media_changed_during_asr" if not media_unchanged
        else "complete" if report["verified"] else "partial"
    )
    if not media_unchanged:
        report["media_sha256"] = ""
    report["completed_windows"] = completed
    report["requested_windows"] = len(selected)
    return report
