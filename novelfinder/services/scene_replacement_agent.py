from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from novelfinder.services.original_music_synth import OriginalMusicRequest, build_original_music_plan
from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services.synthetic_replacement_director import plan_original_replacement

SCENE_REPLACEMENT_AGENT_VERSION = "0.9.11.4-r7.4"


def _text(value: object, limit: int = 420) -> str:
    return " ".join(str(value or "").split())[:limit]


def _mood(context: str) -> str:
    lowered = context.casefold()
    if any(word in lowered for word in ("perigo", "ameaça", "conflito", "fuga", "risco", "tensão")):
        return "tense"
    if any(word in lowered for word in ("vitória", "esperança", "encontro", "recomeço", "solução")):
        return "hopeful"
    if any(word in lowered for word in ("luto", "perda", "despedida", "triste")):
        return "calm"
    return "neutral"


def build_scene_replacement_package(
    *,
    claim: dict[str, Any],
    before_context: str = "",
    after_context: str = "",
    allowed_facts: list[str] | None = None,
    language: str = "pt-BR",
) -> dict[str, Any]:
    """Create a production-ready plan for a new original bridge scene.

    Inputs must describe only facts the publisher is allowed to use. The output
    never asks a generator to reproduce the claimed material.
    """
    start = claim.get("start_seconds", claim.get("start"))
    end = claim.get("end_seconds", claim.get("end"))
    before = _text(before_context)
    after = _text(after_context)
    facts = [_text(item, 180) for item in (allowed_facts or []) if _text(item, 180)][:8]
    bridge_context = "; ".join(part for part in (before, after, *facts[:3]) if part)
    replacement = plan_original_replacement(
        start_seconds=float(start) if isinstance(start, (int, float)) else None,
        end_seconds=float(end) if isinstance(end, (int, float)) else None,
        language=language,
        narrative_context=bridge_context,
        claim_type=str(claim.get("content_type") or claim.get("type") or "unknown"),
    )
    duration = float(replacement["target_interval"]["target_duration_seconds"])
    mood = _mood(bridge_context)
    narration = _text(replacement["replacement"]["audio"]["narration"], 280)
    return {
        "version": SCENE_REPLACEMENT_AGENT_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "claim_reference": _text(claim.get("reference"), 160),
        "interpretation": {
            "before_context": before,
            "after_context": after,
            "allowed_facts": facts,
            "narrative_function": "ponte original que conecta o contexto anterior ao próximo acontecimento sem reproduzir a cena removida",
            "confidence": "contextual_only" if bridge_context else "generic_transition",
        },
        "production": {
            "duration_seconds": duration,
            "visual": {
                "generator": "comfyui_lowvram_or_local_image_motion",
                "prompt_brief": "Cena editorial abstrata e totalmente nova que represente mudança de momento, sem pessoas reconhecíveis, figurinos, cenários ou enquadramentos da obra reivindicada.",
                "negative_constraints": ["sem personagens protegidos", "sem logos", "sem cenas de referência", "sem estilo reconhecível da obra"],
            },
            "narration": {"text": narration, "language": language, "backend": "novelfinder_synthetic_voice", "voice_reference": "none"},
            "subtitles": {"text": narration, "language": language, "format": "srt"},
            "music": build_original_music_plan(OriginalMusicRequest(duration_seconds=duration, mood=mood)),
            "assembly": ["gerar visual novo", "sintetizar narração", "sintetizar trilha original", "montar ponte em cópia derivada", "validar duração e prévia", "registrar procedência"],
        },
        "provenance": {"all_new_assets_required": True, "source_video_preserved": True, "claimed_material_reused": False},
        "boundaries": replacement["boundaries"],
    }


def write_scene_replacement_package(path: Path | str, **kwargs: Any) -> dict[str, Any]:
    package = build_scene_replacement_package(**kwargs)
    atomic_write_json(Path(path), package)
    return package
