from __future__ import annotations
import hashlib, json, os, shutil, subprocess
from pathlib import Path
from typing import Any

def _ffprobe_timeout() -> float:
    """ffprobe é rápido; mesmo override opcional da convenção de dubbing_core/ffmpeg.py."""
    try:
        value = float(os.getenv("NOVELFINDER_FFPROBE_TIMEOUT_SECONDS", "120"))
    except ValueError:
        value = 120.0
    return value if value > 0 else 120.0


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def media_fingerprint(path: Path) -> dict[str, Any]:
    path = Path(path)
    if not path.is_file(): raise FileNotFoundError(path)
    ffprobe = shutil.which("ffprobe")
    if not ffprobe: raise RuntimeError("FFprobe não encontrado")
    timeout = _ffprobe_timeout()
    try:
        raw = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_name,codec_type", "-of", "json", str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=True)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"ffprobe excedeu {int(timeout)} s para {path}") from exc
    payload = json.loads(raw.stdout)
    streams = payload.get("streams") or []
    return {"path": str(path), "bytes": path.stat().st_size, "sha256": _sha256(path), "duration_seconds": float((payload.get("format") or {}).get("duration") or 0), "streams": [{"codec_type": s.get("codec_type"), "codec_name": s.get("codec_name")} for s in streams]}

def compare_outputs(legacy: Path, minimal: Path) -> dict[str, Any]:
    left, right = media_fingerprint(legacy), media_fingerprint(minimal)
    return {"legacy": left, "minimal": right, "duration_delta_seconds": round(right["duration_seconds"] - left["duration_seconds"], 6), "same_codecs": left["streams"] == right["streams"], "same_sha256": left["sha256"] == right["sha256"]}
