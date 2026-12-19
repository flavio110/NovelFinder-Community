from __future__ import annotations

import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from novelfinder.services.media_identity import sampled_file_fingerprint
from novelfinder.services.safe_io import atomic_write_json

PUBLIC_RELEASE_PROVENANCE_VERSION = "0.9.11.4-r7.2"


def _safe_text(value: object, default: str = "") -> str:
    text = str(value or "").strip()
    return text or default


def inspect_media_inventory(
    path: Path | str,
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Return a small, publication-safe inventory without changing the media."""
    selected = Path(path)
    if not selected.is_file():
        return {"available": False, "reason": "arquivo não encontrado", "streams": []}
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {"available": False, "reason": "ffprobe indisponível", "streams": []}
    try:
        result = runner(
            [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(selected)],
            capture_output=True,
            text=True,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        if int(getattr(result, "returncode", 1)) != 0:
            return {"available": False, "reason": "ffprobe não conseguiu ler o arquivo", "streams": []}
        import json
        raw = json.loads(str(getattr(result, "stdout", "") or "{}"))
    except (OSError, ValueError, TypeError):
        return {"available": False, "reason": "inventário técnico indisponível", "streams": []}
    format_data = raw.get("format") if isinstance(raw.get("format"), dict) else {}
    streams: list[dict[str, Any]] = []
    for item in raw.get("streams") if isinstance(raw.get("streams"), list) else []:
        if not isinstance(item, dict):
            continue
        tags = item.get("tags") if isinstance(item.get("tags"), dict) else {}
        streams.append({
            "index": item.get("index"),
            "type": _safe_text(item.get("codec_type"), "unknown"),
            "codec": _safe_text(item.get("codec_name"), "unknown"),
            "language": _safe_text(tags.get("language"), "und"),
            "title": _safe_text(tags.get("title")),
        })
    return {
        "available": True,
        "format": _safe_text(format_data.get("format_name"), "unknown"),
        "duration_seconds": _safe_text(format_data.get("duration")),
        "streams": streams,
    }


def build_public_release_provenance(
    *,
    source_video_path: Path | str,
    source_url: str = "",
    output_video_path: Path | str | None = None,
    origin_label: str = "Origem não informada",
) -> dict[str, Any]:
    """Build an audit record for a derived public release; never touches the source."""
    source = Path(source_video_path).resolve()
    output = Path(output_video_path).resolve() if output_video_path else None
    source_exists = source.is_file()
    return {
        "version": PUBLIC_RELEASE_PROVENANCE_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "purpose": "registro de procedência para publicação pública",
        "origin": {
            "label": _safe_text(origin_label, "Origem não informada"),
            "source_url": _safe_text(source_url),
            "status": "informada" if _safe_text(source_url) else "não informada",
        },
        "source": {
            "path": str(source),
            "available": source_exists,
            "size_bytes": source.stat().st_size if source_exists else 0,
            "sampled_sha256": sampled_file_fingerprint(source) if source_exists else "",
            "preserved": True,
        },
        "technical_inventory": inspect_media_inventory(source),
        "derived_public_copy": {
            "path": str(output) if output else "",
            "created": bool(output and output.is_file()),
            "source_is_unchanged": True,
            "metadata_policy": {
                "container_metadata": "remove from derived copy only",
                "chapter_metadata": "remove from derived copy only",
                "credits_and_provenance": "preserve in this audit record",
            },
        },
    }


def write_public_release_provenance(path: Path | str, **kwargs: Any) -> dict[str, Any]:
    payload = build_public_release_provenance(**kwargs)
    atomic_write_json(Path(path), payload)
    return payload
