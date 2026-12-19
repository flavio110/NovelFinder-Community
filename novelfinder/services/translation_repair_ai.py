"""AI-assisted translation repair."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Optional

TRANSLATION_REPAIR_AI_VERSION = "1.0.2-dev"


def contextual_ai_repair(
    *,
    client: Any,
    segments: list[Any],
    drafts: dict[int, str],
    source_language: str,
    target_language: str,
    glossary: list[str],
    research_context: Optional[dict[str, Any]] = None,
    progress: Optional[Callable[[str, float], None]] = None,
    diagnostics: Optional[dict[str, Any]] = None,
) -> dict[int, str]:
    """Ask the AI client to review and correct suspect draft translations
    (echoes, repetitions, glossary misses) in place, reusing translation.py's
    own tagged-segment prompt/parse helpers so the wire format matches
    exactly what the initial translation pass already produces."""
    diagnostics = diagnostics if diagnostics is not None else {}
    if client is None or not segments:
        return {}

    from novelfinder.services.translation import _batch_segments, _build_tagged_prompt, _parse_translation_response

    context_note = ""
    if research_context:
        note = str(research_context.get("summary") or research_context.get("note") or "").strip()
        if note:
            context_note = f"\nContexto adicional de pesquisa: {note}"

    batches = _batch_segments(segments)
    corrected: dict[int, str] = {}
    for index, batch in enumerate(batches, start=1):
        if progress:
            progress(f"IA: revisando trechos suspeitos {index}/{len(batches)}...", index / max(1, len(batches)))
        base_prompt = _build_tagged_prompt(batch, source_language=source_language, target_language=target_language, glossary=glossary)
        draft_lines = "\n".join(f'<SEG id="{item.id}">{drafts.get(item.id, "")}</SEG>' for item in batch)
        review_prompt = (
            "As traduções a seguir podem conter erros, repetições ou eco do texto original. "
            "Revise e corrija cada uma, mantendo o sentido e o tom.\n\n"
            + base_prompt
            + "\n\nRascunhos atuais:\n"
            + draft_lines
            + context_note
        )
        try:
            text, _ = client.chat_text(
                system=f"Você é um revisor de tradução audiovisual de {source_language} para {target_language}.",
                user=review_prompt,
                max_tokens=max(800, int(sum(len(item.text) for item in batch) * 3)),
                temperature=0.1,
            )
        except Exception as exc:
            diagnostics["repair_ai_errors"] = int(diagnostics.get("repair_ai_errors") or 0) + 1
            diagnostics.setdefault("repair_ai_last_error", str(exc))
            continue
        parsed = _parse_translation_response(text)
        for segment_id, value in parsed.items():
            if value and value.strip() != str(drafts.get(segment_id) or "").strip():
                corrected[segment_id] = value
        diagnostics["repair_ai_batches"] = int(diagnostics.get("repair_ai_batches") or 0) + 1
    return corrected


def research_translation_repairs(json_path: Path, result: Optional[dict] = None, progress: Optional[Callable] = None) -> dict[str, Any]:
    """Gather extra context (character names, terminology, tone) for segments
    a previous translation pass flagged as suspect, to feed the next repair
    pass's AI prompt (contextual_ai_repair's research_context argument).

    Builds its own AI client from local settings, since this runs outside the
    UI's session state — degrades to an honest no-op when nothing is
    configured, rather than crashing or fabricating context.
    """
    json_path = Path(json_path)
    if not json_path.is_file():
        return {"repaired_segment_count": 0, "status": "no_previous_translation"}
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return {"repaired_segment_count": 0, "status": "invalid_previous_translation"}

    segments = data.get("segments") or []
    suspect_texts = [
        str(seg.get("translated_text") or seg.get("text") or "").strip()
        for seg in segments
        if isinstance(seg, dict)
        and (seg.get("quality_issues") or str(seg.get("translation_status") or "") in {"needs_review", "blocked"})
    ]
    suspect_texts = [text for text in suspect_texts if text][:20]
    if not suspect_texts:
        return {"repaired_segment_count": 0, "status": "no_suspect_segments"}

    if progress:
        progress("Pesquisando contexto para reparo de tradução...", 0.1)

    from novelfinder.config import SETTINGS
    from novelfinder.services.research_ai import ResearchAIClient

    ollama_ready = bool(SETTINGS.ollama_enabled)
    if not ollama_ready:
        try:
            from novelfinder.services.ollama_ai import ollama_status
            ollama_ready = bool(ollama_status(
                base_url=SETTINGS.ollama_base_url,
                model=SETTINGS.ollama_model,
                timeout=2.0,
            ).get("available"))
        except Exception:
            ollama_ready = False

    try:
        from novelfinder.services.omniroute_bridge import omniroute_status
        omniroute_ready = bool(omniroute_status(timeout=1.5).get("ready"))
    except Exception:
        omniroute_ready = False

    if not (SETTINGS.openrouter_api_key or SETTINGS.gemini_api_key or ollama_ready or omniroute_ready):
        return {"repaired_segment_count": 0, "status": "no_ai_configured", "suspect_segment_count": len(suspect_texts)}

    client = ResearchAIClient(
        openrouter_api_key=SETTINGS.openrouter_api_key, openrouter_model=SETTINGS.openrouter_model,
        timeout=SETTINGS.openrouter_timeout, gemini_api_key=SETTINGS.gemini_api_key,
        gemini_model=SETTINGS.gemini_model or "auto", use_gemini_fallback=bool(SETTINGS.use_gemini_fallback),
        ollama_enabled=True, ollama_base_url=SETTINGS.ollama_base_url,
        ollama_model=SETTINGS.ollama_model, prefer_local=True,
    )
    title = str((result or {}).get("title") or (result or {}).get("titulo") or "")
    prompt = (
        (f"Obra: {title}\n\n" if title else "")
        + "Trechos suspeitos da tradução anterior (podem ter eco, repetição ou erro de terminologia):\n"
        + "\n".join(f"- {text}" for text in suspect_texts)
        + "\n\nResuma em até 3 frases o contexto (nomes, terminologia, tom) que ajudaria a corrigir esses trechos."
    )
    try:
        summary, _ = client.chat_text(
            system="Você é um pesquisador de contexto para revisão de tradução audiovisual.",
            user=prompt, max_tokens=400, temperature=0.2,
        )
    except Exception as exc:
        return {"repaired_segment_count": 0, "status": "research_failed", "error": str(exc)}

    if progress:
        progress("Pesquisa de contexto concluída.", 1.0)
    return {
        "repaired_segment_count": len(suspect_texts),
        "status": "ok",
        "summary": summary.strip(),
        "suspect_segment_count": len(suspect_texts),
    }
