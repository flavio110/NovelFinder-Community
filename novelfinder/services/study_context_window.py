"""Verified, time-bounded context for reviewing licensed film study examples.

Temporal adjacency is NOT proof of shared scene, same speaker, translation
correctness, or permission to train/publish. Never edits the candidate file.
"""
from __future__ import annotations

import re
from pathlib import Path

from novelfinder.services.language_study_human_review import _source

_STAMP = re.compile(r"^(\d{2}):([0-5]\d):([0-5]\d)[,.](\d{3})$")
_MAX_GAP_SECONDS = 8.0


def _seconds(stamp: object) -> float | None:
    match = _STAMP.fullmatch(str(stamp or "").strip())
    if not match:
        return None
    hour, minute, second, millis = (int(part) for part in match.groups())
    return hour * 3600 + minute * 60 + second + millis / 1000.0


def study_context_window(
    root: str | Path,
    *,
    source_path: str | Path,
    source_sha256: str,
    row_index: int,
    max_gap_seconds: float = _MAX_GAP_SECONDS,
) -> dict:
    """Load at most one previous and one next *temporally close* subtitle cue.

    Context is presented to a human, never injected into approved memory.
    Data is hash-bound to the exact source version under data/learning/source_films.
    """
    if not 0 < float(max_gap_seconds) <= _MAX_GAP_SECONDS:
        raise ValueError("INVALID_STUDY_CONTEXT_GAP")
    path, digest, rows = _source(root, source_path)
    if digest != source_sha256:
        raise ValueError("STUDY_CONTEXT_SOURCE_CHANGED")
    if type(row_index) is not int or not 0 <= row_index < len(rows):
        raise ValueError("INVALID_STUDY_CONTEXT_INDEX")
    selected = rows[row_index]
    if not isinstance(selected, dict):
        raise ValueError("INVALID_STUDY_CONTEXT_ROW")
    current_time = _seconds(selected.get("timestamp"))

    def neighbor(index: int) -> dict | None:
        if not 0 <= index < len(rows) or current_time is None:
            return None
        other = rows[index]
        if not isinstance(other, dict):
            return None
        other_time = _seconds(other.get("timestamp"))
        if other_time is None:
            return None
        delta = current_time - other_time if index < row_index else other_time - current_time
        if not 0 < delta <= max_gap_seconds:
            return None
        return {
            "row_index": index,
            "timestamp": str(other["timestamp"]),
            "seconds_apart": round(delta, 3),
            "zh": str(other.get("zh") or "")[:1000],
            "pt-BR": str(other.get("pt-BR") or "")[:1000],
            "en": str(other.get("en") or "")[:1000],
            "parallel_translation_unverified": True,
            "neighbor_approved": False,
        }

    return {
        "source_path": str(path),
        "source_sha256": digest,
        "row_index": row_index,
        "timestamp": str(selected.get("timestamp") or ""),
        "previous": neighbor(row_index - 1),
        "next": neighbor(row_index + 1),
        "temporal_proximity_only": True,
        "same_speaker_verified": False,
        "same_scene_verified": False,
        "usable_as_gold": False,
        "production_approval": False,
    }
