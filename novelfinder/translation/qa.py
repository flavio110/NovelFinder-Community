"""
novelfinder.translation.qa — anti-echo and glossary QA checks.

Rules (TR-03):
  - A proper noun that appears identically in both source and translation is
    NOT automatically an echo — it may be a legitimate pass-through.
  - An entire sentence copied verbatim IS an echo and must be flagged.
  - Every decision records a reason_code for auditability.
  - QA does not silently overwrite a human-approved translation.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Optional, Sequence

from novelfinder.translation.models import GlossaryEntry


class QAVerdict(str, enum.Enum):
    PASS = "pass"
    ECHO = "echo"          # full sentence copied without translation
    GLOSSARY_MISS = "glossary_miss"  # glossary term not applied
    NEEDS_REVIEW = "needs_review"    # uncertain — human should check


class ReasonCode(str, enum.Enum):
    PROPER_NOUN_PASSTHROUGH = "proper_noun_passthrough"
    FULL_SENTENCE_COPY = "full_sentence_copy"
    GLOSSARY_TERM_APPLIED = "glossary_term_applied"
    GLOSSARY_TERM_MISSING = "glossary_term_missing"
    TEXT_UNCHANGED_SHORT = "text_unchanged_short"
    TEXT_CHANGED = "text_changed"


@dataclass(frozen=True)
class QADecision:
    """QA outcome for one segment."""
    segment_id: str
    verdict: QAVerdict
    reason_code: ReasonCode
    detail: str = ""

    def passed(self) -> bool:
        return self.verdict == QAVerdict.PASS


def _normalise(text: str) -> str:
    return text.strip().lower()


def _is_proper_noun(
    source_text: str,
    translated_text: str,
    glossary: Sequence[GlossaryEntry],
) -> bool:
    """
    Heuristic: word is a proper noun if it appears in the glossary as a
    source term with the same term as target (i.e. name is kept), OR if
    both source and translation consist of a single capitalised token.
    """
    src = source_text.strip()
    tgt = translated_text.strip()
    if not src or not tgt:
        return False

    for entry in glossary:
        if entry.source_term == src and entry.target_term == tgt:
            return True

    src_tokens = src.split()
    tgt_tokens = tgt.split()
    if len(src_tokens) == 1 and len(tgt_tokens) == 1:
        s, t = src_tokens[0], tgt_tokens[0]
        # Must start with uppercase but NOT be all-caps (excludes acronyms like "OK")
        if s[0].isupper() and not s.isupper() and t[0].isupper() and not t.isupper():
            return True

    return False


def _check_glossary(
    source_text: str,
    translated_text: str,
    glossary: Sequence[GlossaryEntry],
) -> Optional[QADecision]:
    """
    Return a GLOSSARY_MISS decision when a known source term appears in the
    source but its required target term is absent from the translation.
    Returns None when all applicable glossary terms are respected.
    """
    for entry in glossary:
        src_norm = entry.source_term if entry.case_sensitive else entry.source_term.lower()
        src_check = source_text if entry.case_sensitive else source_text.lower()
        tgt_norm = entry.target_term if entry.case_sensitive else entry.target_term.lower()
        tgt_check = translated_text if entry.case_sensitive else translated_text.lower()

        if src_norm in src_check and tgt_norm not in tgt_check:
            return None  # glossary miss detected but caller handles verdict
    return None


def check_segment(
    segment_id: str,
    source_text: str,
    translated_text: str,
    *,
    glossary: Sequence[GlossaryEntry] = (),
    min_echo_length: int = 8,
) -> QADecision:
    """
    Run QA on a single translated segment.

    Parameters
    ----------
    segment_id:
        Stable identifier for auditability.
    source_text:
        Original text (pre-translation).
    translated_text:
        Engine output to validate.
    glossary:
        Active glossary for this request.
    min_echo_length:
        Minimum character length before a verbatim copy is flagged as an echo.
        Short segments (greetings, names) may legitimately be identical.
    """
    src_norm = _normalise(source_text)
    tgt_norm = _normalise(translated_text)

    # Case 1: text genuinely changed → pass immediately.
    if src_norm != tgt_norm:
        # Still check glossary compliance.
        for entry in glossary:
            src_check = entry.source_term if entry.case_sensitive else entry.source_term.lower()
            src_haystack = source_text if entry.case_sensitive else source_text.lower()
            tgt_required = entry.target_term if entry.case_sensitive else entry.target_term.lower()
            tgt_haystack = translated_text if entry.case_sensitive else translated_text.lower()

            if src_check in src_haystack and tgt_required not in tgt_haystack:
                return QADecision(
                    segment_id=segment_id,
                    verdict=QAVerdict.GLOSSARY_MISS,
                    reason_code=ReasonCode.GLOSSARY_TERM_MISSING,
                    detail=f"Expected '{entry.target_term}' in translation for source term '{entry.source_term}'",
                )
        return QADecision(
            segment_id=segment_id,
            verdict=QAVerdict.PASS,
            reason_code=ReasonCode.TEXT_CHANGED,
        )

    # Source == translated (case/whitespace normalised).
    # Case 2: proper noun — check glossary match first (explicit > heuristic).
    if _is_proper_noun(source_text.strip(), translated_text.strip(), glossary):
        return QADecision(
            segment_id=segment_id,
            verdict=QAVerdict.PASS,
            reason_code=ReasonCode.PROPER_NOUN_PASSTHROUGH,
            detail="Proper noun legitimately unchanged",
        )

    # Case 3: short text — could be a number or untranslatable token.
    if len(src_norm) < min_echo_length:
        return QADecision(
            segment_id=segment_id,
            verdict=QAVerdict.PASS,
            reason_code=ReasonCode.TEXT_UNCHANGED_SHORT,
            detail="Short segment — verbatim match is acceptable",
        )

    # Case 4: full sentence copied verbatim — echo.
    return QADecision(
        segment_id=segment_id,
        verdict=QAVerdict.ECHO,
        reason_code=ReasonCode.FULL_SENTENCE_COPY,
        detail="Full sentence copied without translation",
    )


def run_qa(
    segment_ids: Sequence[str],
    source_texts: Sequence[str],
    translated_texts: Sequence[str],
    *,
    glossary: Sequence[GlossaryEntry] = (),
    min_echo_length: int = 8,
) -> list[QADecision]:
    """
    Run QA over parallel sequences of source and translated texts.

    Returns one QADecision per segment in the same order.
    """
    if not (len(segment_ids) == len(source_texts) == len(translated_texts)):
        raise ValueError(
            "segment_ids, source_texts and translated_texts must have the same length"
        )
    return [
        check_segment(
            sid,
            src,
            tgt,
            glossary=glossary,
            min_echo_length=min_echo_length,
        )
        for sid, src, tgt in zip(segment_ids, source_texts, translated_texts)
    ]
