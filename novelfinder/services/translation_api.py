"""Compat layer between app.py and the real novelfinder.services.translation
pipeline.

save_translation_artifacts_compat is a thin adapter to
novelfinder.services.translation.save_translation_artifacts, which already
implements the entire real pipeline (batch translate -> checkpoint -> QA ->
write SRT/JSON/VTT/ASS/text) with a signature matching app.py's call sites.
It patches two known field-naming gaps: workflow_coordinator.py and
full_cycle.py read "loop_count"/"blocker_count" directly, while the real
function only produces "loop_segment_count"/"blocking_review_count".
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from novelfinder.release import VERSION


def translation_api_status() -> dict[str, Any]:
    try:
        import novelfinder.translation  # noqa: F401
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "version": VERSION}
    return {"ok": True, "error": "", "version": VERSION}


def load_translated_segments_compat(json_path: Path) -> list[dict[str, Any]]:
    json_path = Path(json_path)
    if not json_path.is_file():
        return []
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        return list(data.get("segments") or [])
    if isinstance(data, list):
        return data
    return []


def save_translation_artifacts_compat(**kwargs: Any) -> dict[str, Any]:
    from novelfinder.services.translation import save_translation_artifacts

    # Warm the dubbing caches (audio separation + Sortformer, CPU only) while
    # the translation runs; both depend only on the source audio. Background
    # process, never blocks or fails the translation.
    try:
        from novelfinder.services.dubbing_prewarm import schedule_dubbing_prewarm

        prewarm = schedule_dubbing_prewarm(
            output_dir=kwargs.get("output_dir"),
            transcript_path=kwargs.get("transcript_path"),
            media_path=kwargs.get("media_path"),
        )
    except Exception as exc:
        prewarm = {"status": "schedule_failed", "reason": type(exc).__name__}
    result = save_translation_artifacts(**kwargs)
    result["_dubbing_prewarm"] = prewarm
    result.setdefault("loop_count", result.get("loop_segment_count", 0))
    result.setdefault("blocker_count", result.get("blocking_review_count", result.get("repair_segment_count", 0)))
    # Schedule a READ-ONLY, local, hash-bound repair plan after a completed save.
    # Never delay or fail the translation delivery if the scheduler is unavailable.
    try:
        from novelfinder.services.translation_autoroute_event import notify_translation_saved

        result["_autonomous_route_event"] = notify_translation_saved(result)
    except Exception as exc:
        result["_autonomous_route_event"] = {
            "status": "schedule_failed",
            "reason": type(exc).__name__,
        }
    return result
