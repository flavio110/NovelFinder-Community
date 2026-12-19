"""Prepare selective translation review packets with surrounding source and audio references.

Read-only: no provider call, no automatic correction, no publication.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from novelfinder.services.subtitle_quality import source_contexts_by_id
from novelfinder.services.translation_review_signals import review_signals


def build_review_packets(segments: list[dict[str, Any]], *, target_language: str,
                         audio_path: str | Path | None = None,
                         max_items: int = 100, neighbor_count: int = 5) -> list[dict[str, Any]]:
    """Build bounded, evidence-bearing packets; never invent audio transcriptions."""
    audio = Path(audio_path) if audio_path else None
    available_audio = str(audio) if audio is not None and audio.is_file() else None
    bounded_neighbors = max(0, min(5, int(neighbor_count)))
    packets: list[dict[str, Any]] = []
    source_contexts = source_contexts_by_id(segments, radius=5)
    for index, item in enumerate(segments):
        if not isinstance(item, dict):
            continue
        source = str(item.get("text") or item.get("source_text") or "")
        translated = str(item.get("translated_text") or "")
        try:
            identifier = int(item.get("id") or index + 1)
        except (TypeError, ValueError):
            identifier = index + 1
        context = source_contexts.get(identifier, {})
        issues = review_signals(
            source,
            translated,
            target_language=target_language,
            context_before=context.get("before", ""),
            context_after=context.get("after", ""),
        )
        if not issues:
            continue
        surrounding = []
        for previous in range(max(0, index - bounded_neighbors), min(len(segments), index + bounded_neighbors + 1)):
            other = segments[previous]
            if previous == index or not isinstance(other, dict):
                continue
            surrounding.append({"id": other.get("id"), "source": str(other.get("text") or other.get("source_text") or "")[:500]})
        start = item.get("start")
        end = item.get("end")
        interval = None
        try:
            if start is not None and end is not None and 0 <= float(start) < float(end):
                interval = {"start": float(start), "end": float(end)}
        except (ValueError, TypeError):
            pass
        packets.append({
            "id": item.get("id"), "source": source[:1500],
            "current_translation": translated[:1500], "issues": issues,
            "neighbor_sources": surrounding,
            "audio_evidence": {"path": available_audio, "interval": interval, "verified": False},
            "status": "rejected_automatic_repair_required",
        })
        if len(packets) >= max(0, min(1000, max_items)):
            break
    return packets


def local_review_prompt(packet: dict[str, Any], *, target_language: str) -> str:
    """A draft prompt for a *local*, explicitly controlled suggestion stage."""
    import json
    payload = {
        "segment_id": packet.get("id"), "source": packet.get("source"),
        "draft": packet.get("current_translation"),
        "adjacent_source": packet.get("neighbor_sources"),
        "alerts": packet.get("issues"),
        "audio_reference": packet.get("audio_evidence"),
    }
    return (
        f"Prepare um candidato de reparo para a traducao em {target_language}. "
        "Use as frases vizinhas somente para desambiguar a fala atual. O caminho do audio e apenas referencia; "
        "nao afirme ter ouvido o audio sem receber uma transcricao verificada. "
        "Nao invente nomes, valores, negacoes nem falas. Responda somente com a sugestao textual e o motivo do reparo. "
        "A sugestao ainda precisa passar pelos gates automaticos de fidelidade, entidades, numeros e qualidade; "
        "nao a marque como aceita nem solicite aprovacao humana.\n"
        + json.dumps(payload, ensure_ascii=False)
    )
