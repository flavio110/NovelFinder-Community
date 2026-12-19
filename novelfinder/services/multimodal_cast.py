from __future__ import annotations

from typing import Any, Iterable

from novelfinder.services.target_speaker_router import route_target_speaker


MULTIMODAL_CAST_VERSION = "1.0.0-hf2"


def select_cast(candidates: Iterable[dict[str, Any]], *, maximum: int = 32) -> dict[str, Any]:
    values = list(candidates)[: max(1, int(maximum))]
    selected = route_target_speaker(values)
    return {
        "version": MULTIMODAL_CAST_VERSION,
        "candidate_count": len(values),
        "selected": selected,
        "fallback_required": selected is None or not selected.get("approved", False),
    }

