"""
novelfinder.translation.models — core data types for the translation subsystem.

Design rules (from reforma spec, NF-027):
  - TranslationResult maps by segment_id, not by position (TR-02).
  - Segment states form a strict progression; APPROVED is terminal.
  - Fingerprint covers text, language pair, glossary, and prompt parameters so
    that changing SRT→VTT doesn't trigger a re-translation (same fingerprint),
    but changing a glossary term does.
"""
from __future__ import annotations

import enum
import hashlib
import json
from dataclasses import dataclass, field
from typing import Optional


class SegmentState(str, enum.Enum):
    PENDING = "pending"
    TRANSLATED = "translated"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"
    FAILED = "failed"


@dataclass(frozen=True)
class GlossaryEntry:
    """One term pair: source term → preferred translation."""
    source_term: str
    target_term: str
    case_sensitive: bool = False

    def __post_init__(self) -> None:
        if not self.source_term:
            raise ValueError("source_term must not be empty")
        if not self.target_term:
            raise ValueError("target_term must not be empty")


@dataclass(frozen=True)
class TranslationRequest:
    """
    Parameters that govern how one translation job should be executed.

    Parameters
    ----------
    source_lang:
        BCP-47 source language (e.g. "ja", "zh").
    target_lang:
        BCP-47 target language (e.g. "pt-BR", "en").
    glossary:
        Ordered list of preferred term pairs.
    style_notes:
        Free-text editorial guidance for the engine.
    preserve_names:
        When True, proper nouns that cannot be found in the glossary
        are passed through unchanged rather than transliterated.
    engine_name:
        Preferred AI engine identifier.  None means "use default".
    max_tokens_per_batch:
        Upper bound on estimated tokens per translation batch.
    max_segments_per_batch:
        Upper bound on number of segments per batch.
    """
    source_lang: str
    target_lang: str
    glossary: tuple[GlossaryEntry, ...] = ()
    style_notes: str = ""
    preserve_names: bool = True
    engine_name: Optional[str] = None
    max_tokens_per_batch: int = 4096
    max_segments_per_batch: int = 50

    def __post_init__(self) -> None:
        if not self.source_lang:
            raise ValueError("source_lang must not be empty")
        if not self.target_lang:
            raise ValueError("target_lang must not be empty")
        if self.max_tokens_per_batch < 1:
            raise ValueError("max_tokens_per_batch must be >= 1")
        if self.max_segments_per_batch < 1:
            raise ValueError("max_segments_per_batch must be >= 1")

    def fingerprint(self) -> str:
        """
        Stable hash covering language pair, glossary and editorial parameters.
        Changing only the output format (SRT→VTT) does NOT change this hash.
        Changing a glossary term or style note DOES change it.
        """
        payload = {
            "source_lang": self.source_lang,
            "target_lang": self.target_lang,
            "glossary": [
                {"src": e.source_term, "tgt": e.target_term, "cs": e.case_sensitive}
                for e in self.glossary
            ],
            "style_notes": self.style_notes,
            "preserve_names": self.preserve_names,
            "engine_name": self.engine_name,
        }
        serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(serialized.encode()).hexdigest()


@dataclass(frozen=True)
class TranslationSegment:
    """One unit submitted for translation."""
    segment_id: str
    source_text: str
    context: str = ""  # surrounding text for context window

    def __post_init__(self) -> None:
        if not self.segment_id:
            raise ValueError("segment_id must not be empty")


@dataclass(frozen=True)
class TranslationBatch:
    """
    A batch of segments to translate in a single AI call.

    Segments must have unique IDs within the batch.
    """
    batch_id: str
    segments: tuple[TranslationSegment, ...]
    request: TranslationRequest

    def __post_init__(self) -> None:
        if not self.batch_id:
            raise ValueError("batch_id must not be empty")
        seen: set[str] = set()
        for seg in self.segments:
            if seg.segment_id in seen:
                raise ValueError(
                    f"Duplicate segment_id in batch: {seg.segment_id!r}"
                )
            seen.add(seg.segment_id)

    def segment_ids(self) -> frozenset[str]:
        return frozenset(s.segment_id for s in self.segments)


@dataclass(frozen=True)
class SegmentTranslation:
    """The engine's translation of one segment."""
    segment_id: str
    translated_text: str
    engine_name: str
    state: SegmentState = SegmentState.TRANSLATED

    def __post_init__(self) -> None:
        if not self.segment_id:
            raise ValueError("segment_id must not be empty")


@dataclass(frozen=True)
class BatchDiagnostics:
    """
    Validation report for a raw engine response against the submitted batch.

    missing_ids:
        segment_ids that were submitted but not returned.
    unknown_ids:
        segment_ids in the response that were not in the batch.
    duplicate_ids:
        segment_ids that appeared more than once in the response.
    """
    missing_ids: frozenset[str]
    unknown_ids: frozenset[str]
    duplicate_ids: frozenset[str]

    def is_valid(self) -> bool:
        return not (self.missing_ids or self.unknown_ids or self.duplicate_ids)


@dataclass(frozen=True)
class TranslationResult:
    """
    Result of translating one batch.

    translations:
        Map from segment_id → SegmentTranslation.
        Uses identity (segment_id), never positional index.
    diagnostics:
        Validation report from comparing response to submitted IDs.
    engine_name:
        Effective engine that produced these translations.
    """
    translations: dict[str, SegmentTranslation]
    diagnostics: BatchDiagnostics
    engine_name: str

    def get(self, segment_id: str) -> Optional[SegmentTranslation]:
        return self.translations.get(segment_id)

    def is_complete(self) -> bool:
        return self.diagnostics.is_valid()
