"""
novelfinder.translation.batch — batch validation and retry logic.

Rules (TR-02):
  - Validate engine response against submitted IDs.
  - Only missing (eligible) segments are retried; approved translations
    from prior batches are never overwritten by a retry.
  - Diagnostics always name which IDs are problematic.
"""
from __future__ import annotations

from typing import Mapping, Sequence

from novelfinder.translation.models import (
    BatchDiagnostics,
    SegmentState,
    SegmentTranslation,
    TranslationBatch,
    TranslationResult,
)


def validate_response(
    batch: TranslationBatch,
    raw_translations: Sequence[SegmentTranslation],
) -> TranslationResult:
    """
    Validate the engine's response against what was submitted in *batch*.

    Returns a ``TranslationResult`` with fully populated diagnostics.
    The result may be incomplete (diagnostics.is_valid() == False) when
    the engine returned missing, duplicate, or unknown IDs.
    """
    submitted_ids = batch.segment_ids()

    seen: set[str] = set()
    duplicate_ids: set[str] = set()
    unknown_ids: set[str] = set()
    accepted: dict[str, SegmentTranslation] = {}

    for translation in raw_translations:
        sid = translation.segment_id
        if sid in seen:
            duplicate_ids.add(sid)
            continue
        seen.add(sid)
        if sid not in submitted_ids:
            unknown_ids.add(sid)
            continue
        accepted[sid] = translation

    missing_ids = submitted_ids - seen

    diagnostics = BatchDiagnostics(
        missing_ids=frozenset(missing_ids),
        unknown_ids=frozenset(unknown_ids),
        duplicate_ids=frozenset(duplicate_ids),
    )

    return TranslationResult(
        translations=accepted,
        diagnostics=diagnostics,
        engine_name=raw_translations[0].engine_name if raw_translations else "",
    )


def segments_eligible_for_retry(
    batch: TranslationBatch,
    result: TranslationResult,
    approved: Mapping[str, SegmentTranslation],
) -> frozenset[str]:
    """
    Return the segment_ids that should be retried.

    Rules:
      - Only IDs that are missing from *result* are candidates.
      - Segments already APPROVED in *approved* are excluded — an
        approved translation must never be overwritten by a retry (TR-02).
    """
    candidates = result.diagnostics.missing_ids
    already_approved = frozenset(
        sid
        for sid, st in approved.items()
        if st.state == SegmentState.APPROVED
    )
    return candidates - already_approved


def merge_results(
    base: dict[str, SegmentTranslation],
    incoming: TranslationResult,
    approved: Mapping[str, SegmentTranslation],
) -> dict[str, SegmentTranslation]:
    """
    Merge *incoming* translations into *base*, respecting the approved lock.

    Any segment already APPROVED in *approved* is never overwritten, even if
    *incoming* contains a translation for it (TR-02 requirement).
    Returns a new dict; *base* is not mutated.
    """
    result = dict(base)
    approved_ids = frozenset(
        sid for sid, st in approved.items() if st.state == SegmentState.APPROVED
    )
    for sid, translation in incoming.translations.items():
        if sid not in approved_ids:
            result[sid] = translation
    return result
