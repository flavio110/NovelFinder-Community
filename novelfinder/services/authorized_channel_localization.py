from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from novelfinder.services.safe_io import atomic_write_json

AUTHORIZED_CHANNEL_LOCALIZATION_VERSION = "0.9.11.4-r7.4"
_VIDEO_ID = re.compile(r"(?:[?&]v=|/video/|youtu\.be/)([A-Za-z0-9_-]{11})(?:[?&/]|$)|^([A-Za-z0-9_-]{11})$")


def canonical_youtube_channel_url(value: object) -> str:
    raw = str(value or "").strip()
    parsed = urlparse(raw if "://" in raw else "https://" + raw)
    host = parsed.netloc.casefold().removeprefix("www.")
    path = "/" + parsed.path.strip("/")
    if host not in {"youtube.com", "m.youtube.com"}:
        raise ValueError("A URL precisa apontar para youtube.com.")
    if not re.fullmatch(r"/(?:@[-A-Za-z0-9._]+|channel/UC[A-Za-z0-9_-]{20,}|c/[-A-Za-z0-9._]+|user/[-A-Za-z0-9._]+)", path):
        raise ValueError("Informe a URL da página de um canal do YouTube.")
    return "https://www.youtube.com" + path


def _video_ids(values: object) -> list[str]:
    found: list[str] = []
    for line in str(values or "").splitlines():
        match = _VIDEO_ID.search(line.strip())
        video_id = (match.group(1) or match.group(2)) if match else ""
        if video_id and video_id not in found:
            found.append(video_id)
    return found[:500]


def register_authorized_channel_localization(
    root: Path | str,
    *,
    channel_url: object,
    authorization_reference: object,
    confirmed_authorization: bool,
    target_languages: list[str] | tuple[str, ...],
    authorized_videos: object,
) -> dict[str, Any]:
    """Register a reviewable localization queue for a channel the user can use.

    This stores authorization and video identifiers only. It does not scrape,
    download, transform, or publish any channel material.
    """
    if not confirmed_authorization:
        raise ValueError("Confirme que possui autorização para localizar os vídeos do canal.")
    reference = " ".join(str(authorization_reference or "").split())[:500]
    if len(reference) < 8:
        raise ValueError("Registre uma referência verificável da autorização ou licença.")
    canonical = canonical_youtube_channel_url(channel_url)
    languages = sorted({str(item).strip() for item in target_languages if str(item).strip()})
    if not languages:
        raise ValueError("Selecione ao menos um idioma de destino.")
    videos = _video_ids(authorized_videos)
    key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]
    output = Path(root) / "data" / "authorized_channel_localization" / "channels" / f"{key}.json"
    record = {
        "version": AUTHORIZED_CHANNEL_LOCALIZATION_VERSION,
        "registered_at": datetime.now(timezone.utc).isoformat(),
        "channel_url": canonical,
        "authorization": {"confirmed": True, "reference": reference},
        "target_languages": languages,
        "authorized_video_ids": videos,
        "queue_status": "ready_for_authorized_source" if videos else "awaiting_authorized_video_manifest",
        "source_requirement": "Provide owned files or an authorized source for each queued video before any dubbing task starts.",
        "automatic_actions": "none; registration only",
    }
    atomic_write_json(output, record)
    return {"path": str(output.resolve()), **record}


def authorized_channel_localization_status(root: Path | str) -> dict[str, Any]:
    directory = Path(root) / "data" / "authorized_channel_localization" / "channels"
    entries: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True)[:12] if directory.is_dir() else []:
        try:
            item = dict(json.loads(path.read_text(encoding="utf-8")) or {})
        except (OSError, TypeError, ValueError):
            continue
        entries.append({
            "Canal": str(item.get("channel_url") or ""),
            "Vídeos autorizados": len(item.get("authorized_video_ids") or []),
            "Idiomas": ", ".join(item.get("target_languages") or []),
            "Fila": str(item.get("queue_status") or ""),
            "Registrado": str(item.get("registered_at") or ""),
        })
    return {"available": bool(entries), "channels": entries}

def set_channel_localization_target(
    root: Path | str,
    *,
    channel_url: object,
    target_languages: list[str] | tuple[str, ...],
) -> dict[str, Any]:
    """Save a minimal channel target without fetching, downloading, or editing media."""
    canonical = canonical_youtube_channel_url(channel_url)
    languages = sorted({str(item).strip() for item in target_languages if str(item).strip()})
    if not languages:
        raise ValueError("Selecione ao menos um idioma de destino.")
    key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]
    output = Path(root) / "data" / "authorized_channel_localization" / "channels" / f"{key}.json"
    record = {
        "version": AUTHORIZED_CHANNEL_LOCALIZATION_VERSION,
        "registered_at": datetime.now(timezone.utc).isoformat(),
        "channel_url": canonical,
        "target_languages": languages,
        "queue_status": "awaiting_owner_authorized_source_sync",
        "source_requirement": "Use the connected channel owner account or supplied authorized source before a dubbing task can start.",
        "automatic_actions": "none; channel target only",
    }
    atomic_write_json(output, record)
    return {"path": str(output.resolve()), **record}
