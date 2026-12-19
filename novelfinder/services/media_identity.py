from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from novelfinder.services.subtitle_quality import (
    legacy_translation_content_fingerprint,
    translation_content_fingerprint,
)


MEDIA_IDENTITY_VERSION = "0.9.11.4-r7.1"
FILE_SAMPLE_BYTES = 256 * 1024
FILE_SAMPLE_POINTS = 17


def sampled_file_fingerprint(
    path: Path | str,
    *,
    sample_bytes: int = FILE_SAMPLE_BYTES,
) -> str:
    """Identify large media quickly without hashing an entire multi-GB video."""
    selected = Path(path)
    if not selected.is_file():
        return ""
    size = selected.stat().st_size
    chunk = max(4096, int(sample_bytes))
    last_offset = max(0, size - chunk)
    offsets = sorted(
        {
            int(round(last_offset * index / max(1, FILE_SAMPLE_POINTS - 1)))
            for index in range(FILE_SAMPLE_POINTS)
        }
    )
    digest = hashlib.sha256()
    digest.update(f"{MEDIA_IDENTITY_VERSION}|{size}|".encode("ascii"))
    with selected.open("rb") as stream:
        for offset in offsets:
            stream.seek(offset)
            block = stream.read(min(chunk, max(0, size - offset)))
            digest.update(f"{offset}|{len(block)}|".encode("ascii"))
            digest.update(block)
    return digest.hexdigest()


def load_translation_payload(artifacts: dict[str, Any] | None) -> dict[str, Any]:
    value = artifacts if isinstance(artifacts, dict) else {}
    path = Path(str(value.get("json_path") or ""))
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def current_translation_fingerprint(
    artifacts: dict[str, Any] | None,
) -> str:
    value = artifacts if isinstance(artifacts, dict) else {}
    payload = load_translation_payload(value)
    segments = payload.get("segments") if isinstance(payload, dict) else None
    target = str(
        (payload.get("target_language") if payload else "")
        or value.get("target_language")
        or ""
    )
    if isinstance(segments, list) and target:
        return translation_content_fingerprint(
            segments,
            target_language=target,
        )
    return str(value.get("translation_content_fingerprint") or "")


def compatible_translation_fingerprints(
    artifacts: dict[str, Any] | None,
    *,
    legacy_quality_versions: list[str] | tuple[str, ...] = (),
) -> set[str]:
    value = artifacts if isinstance(artifacts, dict) else {}
    output = {
        item
        for item in (
            current_translation_fingerprint(value),
            str(value.get("translation_content_fingerprint") or ""),
        )
        if item
    }
    payload = load_translation_payload(value)
    segments = payload.get("segments") if isinstance(payload, dict) else None
    target = str(
        (payload.get("target_language") if payload else "")
        or value.get("target_language")
        or ""
    )
    if not isinstance(segments, list) or not target:
        return output
    versions = {
        str(item or "")
        for item in (
            *legacy_quality_versions,
            value.get("stored_translation_quality_version"),
            payload.get("translation_quality_version"),
        )
        if str(item or "")
    }
    for version in versions:
        output.add(
            legacy_translation_content_fingerprint(
                segments,
                target_language=target,
                quality_version=version,
            )
        )
    return output


def dubbing_dependency_status(
    *,
    translation: dict[str, Any] | None,
    dubbing: dict[str, Any] | None,
    video_path: Path | str,
) -> dict[str, Any]:
    translated = translation if isinstance(translation, dict) else {}
    dubbed = dubbing if isinstance(dubbing, dict) else {}
    expected_translation = current_translation_fingerprint(translated)
    actual_translation = str(
        dubbed.get("translation_content_fingerprint") or ""
    )
    expected_video = sampled_file_fingerprint(video_path)
    actual_video = str(dubbed.get("source_video_fingerprint") or "")
    reasons: list[str] = []
    if not expected_translation:
        reasons.append("identidade da legenda indisponível")
    elif actual_translation != expected_translation:
        reasons.append("a legenda mudou depois da dublagem")
    if not expected_video:
        reasons.append("vídeo de origem indisponível")
    elif not actual_video:
        reasons.append("a dublagem antiga não registrou a identidade do vídeo")
    elif actual_video != expected_video:
        reasons.append("o vídeo do projeto mudou depois da dublagem")
    return {
        "version": MEDIA_IDENTITY_VERSION,
        "ready": not reasons,
        "requires_regeneration": bool(reasons),
        "reasons": reasons,
        "translation_fingerprint": expected_translation,
        "source_video_fingerprint": expected_video,
    }
