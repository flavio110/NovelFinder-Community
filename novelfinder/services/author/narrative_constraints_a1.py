"""Deterministic continuity constraints for authoring and chapter review."""
from __future__ import annotations

from typing import Any

VERSION = "author-narrative-constraints-a1"


def build_constraints(*, story_state: dict[str, Any], prior_states: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Return compact constraints; no invention or model call occurs here."""
    prior_states = prior_states or []
    facts: list[dict[str, Any]] = []
    promises: list[dict[str, Any]] = []
    for state in [*prior_states, story_state]:
        for item in state.get("new_facts", []) or []:
            facts.append(item if isinstance(item, dict) else {"value": str(item)})
        for item in state.get("open_promises", []) or []:
            promises.append(item if isinstance(item, dict) else {"value": str(item)})
    confidence = min((float(s.get("source_confidence", 1.0)) for s in [*prior_states, story_state]), default=1.0)
    return {
        "version": VERSION,
        "chapter": int(story_state.get("chapter") or 0),
        "canon_facts": facts,
        "open_promises": promises,
        "required_consistency": {
            "preserve_entities": sorted(story_state.get("characters", {}).keys()),
            "preserve_locations": sorted(story_state.get("locations", {}).keys()),
            "source_provenance": story_state.get("source", {}).get("provenance", "SOURCE_ORIGINAL"),
        },
        "confidence": max(0.0, min(1.0, confidence)),
        "semantic_status": story_state.get("semantic_status", "PENDING_LOCAL_EXTRACTION"),
        "generation_policy": "DETERMINISTIC_FIRST_RECOVER_BEFORE_REPAIR",
    }
