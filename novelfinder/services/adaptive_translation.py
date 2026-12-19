from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable

from novelfinder.services.quality_brain import quality_score


ADAPTIVE_TRANSLATION_VERSION = "1.0.0-hf2"


@dataclass(frozen=True)
class TranslationCandidate:
    text: str
    engine: str
    confidence: float = 0.0


def candidate_quality(
    source: str,
    candidate: TranslationCandidate | dict[str, Any] | str,
    *,
    issues: Iterable[str] = (),
) -> dict[str, Any]:
    if isinstance(candidate, TranslationCandidate):
        text, engine, confidence = candidate.text, candidate.engine, candidate.confidence
    elif isinstance(candidate, dict):
        text = str(candidate.get("text") or candidate.get("translation") or "")
        engine = str(candidate.get("engine") or "unknown")
        confidence = float(candidate.get("confidence") or 0.0)
    else:
        text, engine, confidence = str(candidate or ""), "unknown", 0.0
    verdict = quality_score(source, text, issues=issues)
    combined = verdict.score * 0.8 + max(0.0, min(1.0, confidence)) * 0.2
    return {
        "version": ADAPTIVE_TRANSLATION_VERSION,
        "text": text,
        "engine": engine,
        "confidence": confidence,
        "quality": round(combined, 4),
        "usable": verdict.usable,
        "blockers": list(verdict.blockers),
        "warnings": list(verdict.warnings),
    }


def choose_translation_candidate(
    source: str,
    candidates: Iterable[TranslationCandidate | dict[str, Any] | str],
) -> dict[str, Any] | None:
    ranked = [candidate_quality(source, candidate) for candidate in candidates]
    usable = [item for item in ranked if item["usable"]]
    return max(usable, key=lambda item: (item["quality"], len(item["text"])), default=None)


def retry_failed_segments(
    segments: Iterable[Any],
    failed_ids: Iterable[int],
    translator: Callable[[list[Any]], dict[int, str]],
    *,
    batch_size: int = 12,
) -> dict[int, str]:
    wanted = {int(value) for value in failed_ids}
    selected = [item for item in segments if int(getattr(item, "id", 0) or 0) in wanted]
    output: dict[int, str] = {}
    size = max(1, min(32, int(batch_size)))
    for offset in range(0, len(selected), size):
        output.update(translator(selected[offset : offset + size]) or {})
    return output

