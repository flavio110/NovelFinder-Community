from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any, Iterable


QUALITY_BRAIN_VERSION = "1.0.0-hf2"

_BLOCKER_PATTERNS = {
    "missing_translation": r"(?:missing|ausente|vazia|empty).*(?:translation|tradu)",
    "source_language_leak": r"(?:untranslated|idioma de origem|source language)",
    "degenerate_repetition": r"(?:degenerate|corromp|repeti).*(?:loop|excess|degener)",
    "invalid_timing": r"(?:timing|tempo).*(?:invalid|inválid|negative|negativ)",
}
_WARNING_PATTERNS = {
    "reading_speed": r"(?:reading speed|velocidade de leitura|cps)",
    "line_length": r"(?:line length|tamanho da legenda|linha longa)",
    "line_break": r"(?:line break|quebra de linha|formata)",
    "low_confidence": r"(?:low confidence|baixa confiança)",
}


@dataclass(frozen=True)
class QualityVerdict:
    score: float
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]
    usable: bool

    def to_dict(self) -> dict[str, Any]:
        return {"version": QUALITY_BRAIN_VERSION, **asdict(self)}


def classify_issue(issue: str) -> str:
    text = str(issue or "").casefold()
    if any(re.search(pattern, text, flags=re.I) for pattern in _BLOCKER_PATTERNS.values()):
        return "blocker"
    if any(re.search(pattern, text, flags=re.I) for pattern in _WARNING_PATTERNS.values()):
        return "warning"
    return "warning"


def quality_score(
    source: str,
    candidate: str,
    *,
    issues: Iterable[str] = (),
) -> QualityVerdict:
    source_text = " ".join(str(source or "").split())
    target_text = " ".join(str(candidate or "").split())
    blockers: list[str] = []
    warnings: list[str] = []
    if source_text and not target_text:
        blockers.append("missing_translation")
    if len(target_text) >= 30 and re.search(r"(.{3,24})(?:\s+\1){3,}", target_text, re.I):
        blockers.append("degenerate_repetition")
    for issue in issues:
        destination = blockers if classify_issue(issue) == "blocker" else warnings
        destination.append(str(issue)[:300])
    score = 1.0 - min(1.0, len(blockers) * 0.55 + len(warnings) * 0.04)
    return QualityVerdict(
        score=round(max(0.0, score), 4),
        blockers=tuple(dict.fromkeys(blockers)),
        warnings=tuple(dict.fromkeys(warnings)),
        usable=not blockers and bool(target_text or not source_text),
    )

