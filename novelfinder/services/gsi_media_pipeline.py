from __future__ import annotations

"""One local GSI view of channel intake, claim recovery, and dubbing readiness.

This module does not replace the media pipeline or source records.  It only
normalizes their persisted local state into one durable handoff snapshot so the
GSI has a single place to decide the next safe step.
"""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from novelfinder.services.safe_io import atomic_write_json

GSI_MEDIA_PIPELINE_VERSION = "0.9.11.4-r7.5"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, TypeError, ValueError):
        return {}


def _fingerprint(kind: str, reference: str) -> str:
    return hashlib.sha256(f"{kind}\\n{reference}".encode("utf-8")).hexdigest()[:20]


def _channel_items(root: Path) -> list[dict[str, Any]]:
    directory = root / "data" / "authorized_channel_localization" / "channels"
    items: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json"), key=lambda entry: entry.stat().st_mtime, reverse=True) if directory.is_dir() else []:
        entry = _read_json(path)
        channel = str(entry.get("channel_url") or "").strip()
        if not channel:
            continue
        languages = [str(value) for value in (entry.get("target_languages") or []) if str(value)]
        items.append({
            "id": "channel-" + _fingerprint("channel", channel),
            "kind": "channel_localization",
            "reference": channel,
            "title": "Canal para localização e dublagem",
            "languages": languages,
            "stage": "source_sync",
            "state": "awaiting_owner_authorized_source_sync",
            "next_step": "Conectar a conta proprietária do canal ou indicar uma fonte local autorizada.",
            "source_path": str(path.resolve()),
            "automatic_actions": "none",
        })
    return items


def _claim_items(root: Path) -> list[dict[str, Any]]:
    directory = root / "data" / "youtube_claim_monitor" / "recovery_sessions"
    items: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json"), key=lambda entry: entry.stat().st_mtime, reverse=True) if directory.is_dir() else []:
        entry = _read_json(path)
        video_id = str(entry.get("video_id") or "").strip()
        if not video_id:
            continue
        items.append({
            "id": "claim-" + _fingerprint("claim", video_id),
            "kind": "claim_recreation",
            "reference": video_id,
            "title": "Recriação original de vídeo com reivindicação",
            "family": str(entry.get("source_family") or "Sem família"),
            "stage": "original_replacement_review",
            "state": str(entry.get("mode") or "original_replacement_review_only"),
            "next_step": str(entry.get("next_step") or "Revisar ativos originais antes da renderização local."),
            "source_path": str(path.resolve()),
            "automatic_actions": "none",
        })
    return items


def refresh_gsi_media_pipeline(root: Path | str) -> dict[str, Any]:
    """Persist one status snapshot; never downloads, renders, edits, or publishes."""
    selected_root = Path(root)
    items = _channel_items(selected_root) + _claim_items(selected_root)
    items.sort(key=lambda item: (item["kind"], item["reference"]))
    summary = {
        "channels_waiting_source": sum(item["kind"] == "channel_localization" for item in items),
        "claim_cases_review_only": sum(item["kind"] == "claim_recreation" for item in items),
        "rendering_started": 0,
        "youtube_actions": 0,
    }
    payload = {
        "version": GSI_MEDIA_PIPELINE_VERSION,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "local_preparation_only",
        "items": items,
        "summary": summary,
        "guarantees": [
            "source records remain authoritative",
            "no download, rendering, metadata edit, upload, or publication is started here",
            "dubbing can start only after an owner-authorized source is connected",
        ],
    }
    output = selected_root / "data" / "gsi_media_pipeline" / "unified_pipeline.json"
    atomic_write_json(output, payload)
    return {"path": str(output.resolve()), **payload}


def gsi_media_pipeline_status(root: Path | str) -> dict[str, Any]:
    """Refresh the local handoff snapshot and return presentation-safe rows."""
    snapshot = refresh_gsi_media_pipeline(root)
    rows = [
        {
            "Origem": item["title"],
            "Referência": item["reference"],
            "Etapa": item["stage"].replace("_", " "),
            "Estado": item["state"].replace("_", " "),
            "Próximo passo": item["next_step"],
        }
        for item in snapshot["items"]
    ]
    return {**snapshot, "rows": rows, "available": bool(rows)}
