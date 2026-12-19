"""Single fail-closed gate combining acquisition and narrative checks."""
from __future__ import annotations

from typing import Any

from .narrative_gap_detector_a1 import detect_gaps

VERSION = "author-continuity-gate-a1"


def evaluate_continuity(*, manifest: dict[str, Any], story_state: dict[str, Any] | None = None) -> dict[str, Any]:
    gaps = detect_gaps(manifest=manifest)
    semantic_ready = not story_state or story_state.get("semantic_status") in {"READY", "VERIFIED"}
    blocking = list(gaps.get("issues", []))
    if not semantic_ready:
        blocking.append({"type": "SEMANTIC_PENDING", "chapter": story_state.get("chapter") if story_state else None})
    return {
        "version": VERSION,
        "ready": not blocking,
        "blocking_issues": blocking,
        "recoverable_first": bool(gaps.get("recoverable_first", False)),
        "chapter_count": gaps.get("chapter_count", 0),
    }
