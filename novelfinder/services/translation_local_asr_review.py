"""Bounded local ASR for suspect translation intervals; suggestions only.

Does not download a model, process the full video or modify original artifacts.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from novelfinder.services.translation_context_review import build_review_packets, local_review_prompt


def transcribe_packet_local(
    packet: dict[str, Any], *,
    model: Any,
    ffmpeg: str = "ffmpeg",
    max_seconds: float = 18.0,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    evidence = dict(packet.get("audio_evidence") or {})
    interval = evidence.get("interval") or {}
    media = Path(str(evidence.get("path") or ""))
    try:
        start = float(interval.get("start"))
        end = float(interval.get("end"))
    except (TypeError, ValueError):
        return {"status": "missing_valid_interval", "verified": False}
    if not media.is_file() or not (0 <= start < end <= start + max_seconds):
        return {"status": "missing_audio_or_interval_too_long", "verified": False}
    with tempfile.TemporaryDirectory(prefix="nf_asr_review_") as directory:
        sample = Path(directory) / "speech.wav"
        command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
                   "-ss", str(start), "-t", str(end - start), "-i", str(media),
                   "-vn", "-ac", "1", "-ar", "16000", "-y", str(sample)]
        try:
            runner(command, check=True, timeout=90, capture_output=True)
            if not sample.is_file():
                return {"status": "audio_extract_missing", "verified": False}
            iterator, _info = model.transcribe(str(sample), beam_size=2, vad_filter=True)
            text = " ".join(str(item.text or "").strip() for item in iterator).strip()
        except Exception as exc:
            return {"status": "asr_failed", "verified": False, "error_type": type(exc).__name__}
    return {"status": "asr_available" if text else "asr_empty", "verified": bool(text), "text": text}


def suggest_packet_local(
    packet: dict[str, Any], *, client: Any, target_language: str,
    asr_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Local client must be injected; never defaults to a network provider."""
    if not client:
        return {"status": "local_model_unavailable"}
    prompt = local_review_prompt(packet, target_language=target_language)
    evidence = dict(asr_evidence or {})
    if evidence.get("verified") is True:
        prompt += "\nASR local do intervalo (nao substitui fonte revisada): " + str(evidence.get("text") or "")[:1200]
    try:
        proposed, metadata = client.chat_text(
            system="Revisor audiovisual. Nao invente. Sugira apenas. Requer aprovacao humana.",
            user=prompt, max_tokens=280, temperature=0,
        )
    except Exception as exc:
        return {"status": "local_model_failed", "error_type": type(exc).__name__}
    if (metadata or {}).get("provider") not in ("ollama_local", "local_test"):
        return {"status": "nonlocal_response_rejected"}
    suggestion = str(proposed or "").strip()
    if not suggestion:
        return {"status": "empty_suggestion"}
    return {"status": "suggestion_pending_human_approval", "segment_id": packet.get("id"),
            "suggestion": suggestion[:2000], "asr_verified": evidence.get("verified") is True,
            "applied": False}


def build_review_queue(segments: list[dict[str, Any]], *, target_language: str,
                       media_path: Path | str | None = None, limit: int = 30) -> dict[str, Any]:
    packets = build_review_packets(segments, target_language=target_language,
                                   audio_path=media_path, max_items=limit)
    return {"schema_version": 1, "status": "review_only", "target_language": target_language,
            "packet_count": len(packets), "packets": packets,
            "automatic_application": False, "publication_authorized": False}


def save_review_queue(queue: dict[str, Any], path: Path | str) -> None:
    """Explicit save to separate review location; never the translation source."""
    from novelfinder.services.safe_io import atomic_write_json
    dest = Path(path)
    if dest.name.lower() in {"full_cycle_report.json", "pipeline_state_report.json"} or (
        "multimedia_v090" in dest.parts
    ):
        raise ValueError("review_queue_must_be_separate")
    atomic_write_json(dest, queue, indent=2)
