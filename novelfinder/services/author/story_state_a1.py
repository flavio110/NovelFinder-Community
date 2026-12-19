"""Compact, provenance-aware narrative state for Books chapters."""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from typing import Any
from novelfinder.services.safe_io import atomic_write_json

VERSION = "author-story-state-a1"


def build_story_state(*, chapter: dict[str, Any], previous: dict[str, Any] | None = None,
                      next_chapter: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build deterministic state envelope; semantic extraction is delegated later."""
    number = int(chapter.get("chapter_number") or 0)
    text = str(chapter.get("text") or "")
    source_hash = str(chapter.get("text_sha256") or sha256(text.encode("utf-8")).hexdigest())
    return {
        "version": VERSION,
        "chapter": number,
        "source": {"url": str(chapter.get("url") or ""), "sha256": source_hash,
                   "provenance": str(chapter.get("provenance") or "SOURCE_ORIGINAL")},
        "characters": {}, "locations": {}, "relationships": {}, "inventory": {},
        "abilities": {}, "knowledge": {}, "world_state": {}, "events": [],
        "new_facts": [], "resolved_facts": [], "open_promises": [],
        "source_confidence": float(chapter.get("source_confidence", 1.0)),
        "previous_chapter": int((previous or {}).get("chapter") or 0),
        "next_chapter": int((next_chapter or {}).get("chapter") or 0),
        "semantic_status": "PENDING_LOCAL_EXTRACTION",
    }


def persist_story_state(path: Path | str, state: dict[str, Any]) -> Path:
    if state.get("version") != VERSION:
        raise ValueError("STORY_STATE_VERSION_INVALID")
    if int(state.get("chapter") or 0) <= 0:
        raise ValueError("STORY_STATE_CHAPTER_INVALID")
    return atomic_write_json(path, state)
