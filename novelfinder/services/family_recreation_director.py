from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services.scene_replacement_agent import build_scene_replacement_package

FAMILY_RECREATION_DIRECTOR_VERSION = "0.9.11.4-r7.4"


def _clean(value: object, maximum: int = 400) -> str:
    return " ".join(str(value or "").split())[:maximum]


def build_family_recreation_plan(family: dict[str, Any]) -> dict[str, Any]:
    """Build a review-only production order for videos sharing a claimed origin.

    The plan describes an original replacement work. It never attempts to
    replicate the claimed work, its scenes, dialogue, characters, or style.
    """
    source_family = _clean(family.get("family") or family.get("source_family"), 180)
    videos = [item for item in (family.get("videos") or family.get("blocked_videos") or []) if isinstance(item, dict)]
    if not source_family:
        raise ValueError("family/source_family is required")
    if not videos:
        raise ValueError("at least one video is required")
    localized_outputs = []
    for item in videos:
        language = _clean(item.get("language") or "und", 32)
        localized_outputs.append({
            "video_id": _clean(item.get("video_id"), 120),
            "language": language,
            "working_title": _clean(item.get("title"), 220),
            "deliverables": ["localized title", "localized description", "synthetic narration", "subtitles", "original thumbnail brief"],
        })
    base_scene = build_scene_replacement_package(
        claim={"content_type": "audiovisual", "reference": source_family},
        allowed_facts=["Criar uma narrativa nova e genérica, sem elementos reconhecíveis da obra reivindicada."],
        language="pt-BR",
    )
    return {
        "version": FAMILY_RECREATION_DIRECTOR_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_family": source_family,
        "input_videos": localized_outputs,
        "scope": {
            "work_type": "new_original_audiovisual_base",
            "claimed_material_reused": False,
            "source_videos_modified": False,
            "youtube_actions": "none; review is required before export or publication",
        },
        "base_production": {
            "story_rule": "Use a newly written premise and sequence. Do not copy plot beats, dialogue, character names, visual design, or scene order from the claimed work.",
            "visual_rule": "Generate or use only original/licensed scenes, graphics, locations, and characters.",
            "audio_rule": "Use synthetic narration and original/licensed music and effects only.",
            "scene_template": base_scene,
        },
        "localization_outputs": localized_outputs,
        "review_gates": [
            "verify every scene and asset has original or licensed provenance",
            "verify title, description, thumbnail and subtitles do not identify or market the claimed work",
            "review generated preview before any YouTube action",
        ],
    }


def write_family_recreation_plan(root: Path | str, family: dict[str, Any]) -> Path:
    output = Path(root) / "data" / "youtube_claim_monitor" / "family_recreation_plans"
    safe_name = "".join(char if char.isalnum() else "_" for char in _clean(family.get("family") or family.get("source_family"), 80)).strip("_") or "unknown_family"
    path = output / f"{safe_name}.json"
    atomic_write_json(path, build_family_recreation_plan(family))
    return path
