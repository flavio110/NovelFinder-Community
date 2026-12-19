"""
novelfinder.translation — translation data model, batch validation and QA.

Public API::

    from novelfinder.translation import (
        # Models
        SegmentState,
        GlossaryEntry,
        TranslationRequest,
        TranslationSegment,
        TranslationBatch,
        SegmentTranslation,
        BatchDiagnostics,
        TranslationResult,
        # Batch utilities
        validate_response,
        segments_eligible_for_retry,
        merge_results,
        # QA
        QAVerdict,
        ReasonCode,
        QADecision,
        check_segment,
        run_qa,
    )
"""
from novelfinder.translation.batch import (
    merge_results,
    segments_eligible_for_retry,
    validate_response,
)
from novelfinder.translation.models import (
    BatchDiagnostics,
    GlossaryEntry,
    SegmentState,
    SegmentTranslation,
    TranslationBatch,
    TranslationRequest,
    TranslationResult,
    TranslationSegment,
)
from novelfinder.translation.checkpoint import (
    ApprovedSegmentError,
    CheckpointRecord,
    CheckpointStore,
    ConflictReport,
    ImportResult,
    StreamingIncompleteError,
)
from novelfinder.translation.qa import (
    QADecision,
    QAVerdict,
    ReasonCode,
    check_segment,
    run_qa,
)

__all__ = [
    "SegmentState",
    "GlossaryEntry",
    "TranslationRequest",
    "TranslationSegment",
    "TranslationBatch",
    "SegmentTranslation",
    "BatchDiagnostics",
    "TranslationResult",
    "validate_response",
    "segments_eligible_for_retry",
    "merge_results",
    "QAVerdict",
    "ReasonCode",
    "QADecision",
    "check_segment",
    "run_qa",
    "ApprovedSegmentError",
    "CheckpointRecord",
    "CheckpointStore",
    "ConflictReport",
    "ImportResult",
    "StreamingIncompleteError",
]
