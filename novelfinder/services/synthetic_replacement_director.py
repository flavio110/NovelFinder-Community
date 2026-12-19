from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

SYNTHETIC_REPLACEMENT_VERSION = "0.9.11.4-r7.3"


def plan_original_replacement(
    *,
    start_seconds: float | None,
    end_seconds: float | None,
    language: str = "pt-BR",
    narrative_context: str = "",
    claim_type: str = "unknown",
) -> dict[str, Any]:
    """Plan a newly authored bridge for a removed claimed interval.

    The plan deliberately avoids prompts that recreate protected scenes, voices,
    music, characters, or a recognisable visual style.
    """
    duration = max(0.0, float(end_seconds or 0.0) - float(start_seconds or 0.0))
    target_duration = max(3.0, min(20.0, duration or 6.0))
    context = str(narrative_context or "").strip()[:500]
    narration = (
        "A história segue para o próximo acontecimento." if not context
        else "Transição da narrativa: " + context
    )
    return {
        "version": SYNTHETIC_REPLACEMENT_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "target_interval": {"start_seconds": start_seconds, "end_seconds": end_seconds, "target_duration_seconds": target_duration},
        "language": language,
        "claim_type": claim_type,
        "replacement": {
            "mode": "new_original_bridge",
            "visual": {
                "kind": "synthetic_abstract_or_editorial_scene",
                "brief": "Criar cena nova e genérica de transição, sem personagens, cenários, figurinos, enquadramentos ou estilo reconhecível da obra original.",
            },
            "audio": {
                "kind": "synthetic_narration_and_original_ambience",
                "narration": narration,
                "voice_policy": "usar voz sintética do banco do NovelFinder; não imitar voz identificável de terceiro",
                "music_policy": "usar somente trilha original, licenciada ou sem música",
                "music_generation": {"backend": "original_music_synth", "mode": "local_procedural_original_ambience", "reference_audio_used": False},
                "sound_effect_generation": {"backend": "novelfinder_original_sfx_cpu", "kinds": ["impact", "whoosh", "footstep", "wind", "rain", "room_tone"], "reference_audio_used": False, "gpu_required": False},
            },
            "editing": {"insert_as": "replacement_for_removed_interval", "preserve_original_source": True},
        },
        "boundaries": [
            "Não recriar diálogo, música, personagens, cena ou imagem da obra reivindicada.",
            "Não simular a voz de artista, narrador ou personagem reconhecível sem autorização.",
            "Revisar o resultado antes da publicação e guardar a procedência dos novos ativos.",
        ],
    }
