"""Fail-closed recovery of fully validated MP4s blocked at final Windows rename.

A recovery is reusable only when its source video, mixed speech audio,
optional background track, render settings and previous destination match.
No partial mux, orphan without manifest, or changed artifact is promoted.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from novelfinder.services.safe_io import atomic_replace_file, atomic_write_json

PROTOCOL = "novelfinder_verified_mux_recovery_v1"
SUFFIX = ".validated-recovery.mp4"
_STAGE_NAME = re.compile(r"^\.[^.]+\.[0-9a-f]{32}\.nfstage\.mp4$")


def clean_abandoned_render_stages(destination: Path, *, minimum_age_seconds: float = 86400.0,
                                  now: float | None = None) -> list[str]:
    """Conservatively remove old orphaned stage files for one destination.

    Do not touch verified recoveries, final MP4s, symlinks or young stages.
    This is a maintenance operation, not proof that a renderer is gone.
    """
    dest = Path(destination).resolve()
    age = max(86400.0, float(minimum_age_seconds))
    clock = time.time() if now is None else float(now)
    removed: list[str] = []
    if not dest.parent.is_dir():
        return removed
    prefix = "." + dest.stem + "."
    for candidate in dest.parent.glob(prefix + "*.nfstage.mp4"):
        if not _STAGE_NAME.fullmatch(candidate.name) or not candidate.name.startswith(prefix):
            continue
        try:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            stat = candidate.stat()
            if clock - stat.st_mtime < age:
                continue
            # Re-check immediately before unlink; skip if another writer touched it.
            fresh = candidate.stat()
            if fresh.st_mtime_ns != stat.st_mtime_ns or fresh.st_size != stat.st_size:
                continue
            candidate.unlink()
            removed.append(str(candidate))
        except (OSError, PermissionError):
            continue
    return removed


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(data)
    return h.hexdigest()


def _media_content(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.is_symlink():
        raise ValueError("RECOVERY_SOURCE_MISSING_OR_LINK")
    size = path.stat().st_size
    if size <= 0:
        raise ValueError("RECOVERY_SOURCE_EMPTY")
    return {"size": size, "sha256": _sha(path)}


def _prior_destination(path: Path) -> dict[str, Any]:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("RECOVERY_UNEXPECTED_DESTINATION")
    return {"exists": path.is_file(), "sha256": _sha(path) if path.is_file() else None}


def _scene_fill_identity(video: Path, *, actual_only: bool = False) -> dict[str, Any] | None:
    try:
        from novelfinder.services.dubbing_core.ffmpeg import scene_fill_state_for

        state = scene_fill_state_for(video)
    except Exception:
        return None
    if not state:
        return None
    if actual_only and not state.get("applied"):
        # A plain mux produced after a failed fill is a plain render; it must
        # never be recovered as if the scene effect had been applied.
        return None
    return {
        "assets": [
            {
                "path": str(asset.get("path") or ""),
                "start": float(asset.get("start") or 0.0),
                "duration_seconds": float(asset.get("duration_seconds") or 0.0),
            }
            for asset in (state.get("assets") or [])
        ]
    }


def _inputs(video: Path, audio: Path, original_volume: float, options: dict[str, Any],
            *, _scene_fill_actual_only: bool = False) -> dict[str, Any]:
    background = options.get("vocal_removed_background_audio")
    parameters = {k: v for k, v in options.items() if k not in ("timeout", "vocal_removed_background_audio")}
    parameters["original_volume"] = float(original_volume)
    parameters["uses_separated_background"] = bool(background)
    scene_identity = _scene_fill_identity(video, actual_only=_scene_fill_actual_only)
    if scene_identity is not None:
        parameters["scene_fill"] = scene_identity
    blob = json.dumps(parameters, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return {
        "source_video": _media_content(Path(video)),
        "mixed_audio": _media_content(Path(audio)),
        "background_audio": _media_content(Path(background)) if background else None,
        "render_parameters_sha256": hashlib.sha256(blob.encode("utf-8")).hexdigest(),
    }


def _manifest_path(recovery: Path) -> Path:
    return recovery.with_name(recovery.name + ".json")


def save_validated_recovery(*, recovery: Path, destination: Path, video: Path, audio: Path,
                            original_volume: float, options: dict[str, Any]) -> Path:
    """The caller must have successfully completed ffmpeg.mux before this."""
    if not recovery.is_file() or recovery.stat().st_size <= 0:
        raise ValueError("RECOVERY_EMPTY_RENDER")
    _scene_state = None
    try:
        from novelfinder.services.dubbing_core.ffmpeg import scene_fill_state_for

        _scene_state = scene_fill_state_for(video)
    except Exception:
        _scene_state = None
    manifest = {
        "protocol": PROTOCOL,
        "destination": str(destination.resolve()),
        "previous_destination": _prior_destination(destination),
        "scene_fill_applied": bool(_scene_state and _scene_state.get("applied")),
        "inputs": _inputs(video, audio, original_volume, options, _scene_fill_actual_only=True),
        "verified_render": _media_content(recovery),
        "status": "render_validated_rename_pending",
        "may_publish_without_validation": False,
    }
    path = _manifest_path(recovery)
    if path.exists():
        raise ValueError("RECOVERY_MANIFEST_ALREADY_EXISTS")
    atomic_write_json(path, manifest, attempts=5, delay_seconds=0.15)
    return path


def _probe_matches_source(video: Path, recovery: Path) -> bool:
    """Recheck the candidate video and audio durations independently."""
    from novelfinder.services.dubbing_core import ffmpeg

    source = ffmpeg.probe(video)
    candidate = ffmpeg.probe(recovery)
    try:
        source_seconds = float(source.get("duration") or 0)
        video_seconds = float(candidate.get("duration") or 0)
        audio_seconds = candidate.get("audio_duration")
        audio_seconds = float(audio_seconds) if audio_seconds is not None else None
    except (ValueError, TypeError):
        return False
    if source_seconds <= 0 or video_seconds <= 0 or video_seconds < source_seconds - 0.5:
        return False
    if not candidate.get("has_audio"):
        return False
    if candidate.get("probe_source") == "ffprobe" and audio_seconds is None:
        return False
    return audio_seconds is None or audio_seconds >= source_seconds - 0.5


def resume_verified_render(*, destination: Path, video: Path, audio: Path,
                           original_volume: float, options: dict[str, Any]) -> Path | None:
    """Promote only a matching completed render; never re-use an orphan/stale MP4."""
    dest = Path(destination).resolve()
    if not dest.parent.is_dir():
        return None
    prefix = "." + dest.stem + "."
    candidates = sorted(
        (p for p in dest.parent.glob(prefix + "*" + SUFFIX)
         if p.name.startswith(prefix) and p.name.endswith(SUFFIX) and not p.is_symlink()),
        key=lambda p: p.stat().st_mtime_ns,
        reverse=True,
    )
    if not candidates:
        return None
    # Do not hash large source files unless there is a manifest to compare.
    material: dict[str, Any] | None = None
    for candidate in candidates[:12]:
        record_path = _manifest_path(candidate)
        if not record_path.is_file() or record_path.is_symlink():
            continue
        try:
            if not 0 < record_path.stat().st_size < 20_000:
                continue
            record = json.loads(record_path.read_text(encoding="utf-8"))
            if (record.get("protocol") != PROTOCOL
                or record.get("status") != "render_validated_rename_pending"
                or record.get("destination") != str(dest)
                or record.get("may_publish_without_validation") is not False):
                continue
            if record.get("previous_destination") != _prior_destination(dest):
                continue
            if material is None:
                material = _inputs(video, audio, original_volume, options)
            if material != record.get("inputs"):
                continue
            if _media_content(candidate) != record.get("verified_render"):
                continue
            if not _probe_matches_source(Path(video), candidate):
                continue
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            continue
        # Recheck before the final rename: another process might have changed
        # the previous MP4 during the potentially expensive probe and hashes.
        if record["previous_destination"] != _prior_destination(dest):
            continue
        try:
            atomic_replace_file(candidate, dest, attempts=4, delay_seconds=0.15)
        except PermissionError as exc:
            raise RuntimeError(f"RENDER_PUBLISH_LOCKED_RECOVERY:{candidate}") from exc
        try:
            record_path.unlink(missing_ok=True)
        except OSError:
            pass  # The committed MP4 remains valid even if audit cleanup fails.
        if record.get("scene_fill_applied") is True:
            try:
                from novelfinder.services.dubbing_core.ffmpeg import scene_fill_state_for

                _state = scene_fill_state_for(video)
                if _state is not None:
                    _state.update({
                        "status": "applied", "applied": True,
                        "applied_via": "verified_recovery", "error": "",
                    })
            except Exception:
                pass
        return dest
    return None
