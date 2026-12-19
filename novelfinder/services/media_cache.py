from __future__ import annotations

from novelfinder.services.consistency_fabric import write_state_json
import json
import shutil
import subprocess
from pathlib import Path
from typing import Callable

ProgressCallback = Callable[[str, float], None]


def resolve_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        candidate = imageio_ffmpeg.get_ffmpeg_exe()
        if candidate and Path(candidate).is_file():
            return str(candidate)
    except Exception:
        pass
    return None


def master_audio_path(video_path: Path) -> Path:
    return video_path.with_name(f"{video_path.stem}.nf_master_16k.flac")


def prepare_master_audio(
    video_path: Path,
    *,
    progress: ProgressCallback | None = None,
    force: bool = False,
) -> Path:
    """Extract one reusable mono 16 kHz FLAC for Whisper/acoustic analysis."""
    output = master_audio_path(video_path)
    manifest = output.with_suffix(".manifest.json")
    try:
        _mc_sz = output.stat().st_size if not force else 0
    except OSError:
        _mc_sz = 0
    if _mc_sz > 4096:
        if progress:
            progress("Media Turbo: reutilizando áudio mestre 16 kHz.", 0.205)
        return output

    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        return video_path

    if progress:
        progress("Media Turbo: preparando áudio mestre reutilizável...", 0.205)

    tmp = output.with_suffix(".partial.flac")
    tmp.unlink(missing_ok=True)
    command = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video_path),
        "-vn", "-map", "0:a:0?",
        "-ac", "1", "-ar", "16000",
        "-c:a", "flac", "-compression_level", "3",
        str(tmp),
    ]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=None,
        encoding="utf-8",
        errors="replace",
    )
    try:
        _mc_tmp_sz = tmp.stat().st_size if result.returncode == 0 else 0
    except OSError:
        _mc_tmp_sz = 0
    if _mc_tmp_sz <= 4096:
        tmp.unlink(missing_ok=True)
        return video_path

    try:
        tmp.replace(output)
    except PermissionError:
        output = output.with_name(f"{output.stem}_new{output.suffix}")
        tmp.replace(output)

    try:
        stat = video_path.stat()
        write_state_json(
            manifest,
            {
                        "version": "0.9.4.0",
                        "source": str(video_path),
                        "source_size": stat.st_size,
                        "source_mtime_ns": stat.st_mtime_ns,
                        "audio": str(output),
                        "sample_rate": 16000,
                        "channels": 1,
                        "codec": "flac",
                    },
            domain='media_cache_manifest',
            critical=False,
        )
    except OSError:
        pass
    return output
