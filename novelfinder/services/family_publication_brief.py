from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from novelfinder.services.multilingual_text_agent import MultilingualMetadataAgent
from novelfinder.services.safe_io import atomic_write_json

FAMILY_PUBLICATION_BRIEF_VERSION = "0.9.11.4-r7.4"

_LOCALIZED = {
    "pt-BR": {
        "title": "A Chave do Amanhã",
        "description": "Uma história original sobre escolhas, colaboração e recomeços. Esta produção usa cenas, narração e trilha criadas para este projeto.",
        "thumbnail": "Ilustração cinematográfica original de uma chave luminosa sobre uma mesa simples ao amanhecer, composição editorial, sem personagens, logotipos ou referências a obras existentes.",
    },
    "en-US": {
        "title": "The Key to Tomorrow",
        "description": "An original story about choices, collaboration, and new beginnings. This production uses scenes, narration, and music created for this project.",
        "thumbnail": "Original cinematic illustration of a glowing key on a simple table at dawn, editorial composition, no characters, logos, or references to existing works.",
    },
    "zh-Hans": {
        "title": "明日之钥",
        "description": "一个关于选择、合作与重新开始的原创故事。本作品使用为本项目创作的画面、旁白和音乐。",
        "thumbnail": "原创电影感插画：黎明时一把发光的钥匙放在简洁桌面上，编辑式构图，不含角色、标志或现有作品引用。",
    },
}

_LOCALE_ALIASES = {
    "pt": "pt-BR",
    "pt-br": "pt-BR",
    "portuguese": "pt-BR",
    "portugues": "pt-BR",
    "en": "en-US",
    "en-us": "en-US",
    "english": "en-US",
    "zh": "zh-Hans",
    "zh-hans": "zh-Hans",
    "chinese": "zh-Hans",
    "multilingual": "zh-Hans",
}


def _canonical_locale(language: str) -> str:
    """Map historical Studio labels to the supported publication locales."""
    return _LOCALE_ALIASES.get(language.strip().casefold(), "pt-BR")


def build_family_publication_brief(family_plan: dict[str, Any]) -> dict[str, Any]:
    family = str(family_plan.get("source_family") or "").strip()
    outputs = [item for item in family_plan.get("localization_outputs") or [] if isinstance(item, dict)]
    if not family or not outputs:
        raise ValueError("family plan needs source_family and localization_outputs")
    agent = MultilingualMetadataAgent()
    localizations = []
    seen: set[str] = set()
    for output in outputs:
        language = str(output.get("language") or "und")
        locale = _canonical_locale(language)
        if locale in seen:
            continue
        seen.add(locale)
        seed = _LOCALIZED[locale]
        localizations.append({
            "locale": locale,
            "title": seed["title"],
            "description": seed["description"],
            "title_candidates": agent.creative_title_candidates(seed["title"], locale),
            "thumbnail_brief": seed["thumbnail"],
            "provenance": "new_original_metadata_and_thumbnail_brief",
        })
    return {
        "version": FAMILY_PUBLICATION_BRIEF_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_family": family,
        "publication_boundary": "brief only; no video metadata, thumbnail, upload, schedule, or channel state is changed",
        "forbidden_source_reuse": ["claimed work title", "claimed work character names", "claimed work dialogue", "reference URLs", "existing video thumbnails"],
        "localizations": localizations,
        "review_gate": "Validate the final original video and all localized metadata before any publication action.",
    }


def write_family_publication_brief(root: Path | str, family_plan: dict[str, Any]) -> Path:
    family = str(family_plan.get("source_family") or "unknown")[:80]
    safe_name = "".join(char if char.isalnum() else "_" for char in family).strip("_") or "unknown_family"
    path = Path(root) / "data" / "youtube_claim_monitor" / "family_publication_briefs" / f"{safe_name}.json"
    atomic_write_json(path, build_family_publication_brief(family_plan))
    return path
