# novelfinder.transcript — segment identity, ASR results, alignment
from novelfinder.transcript.segment import (
    SegmentError,
    TranscriptSegment,
    new_segment_id,
)
from novelfinder.transcript.asr_result import (
    ASRResult,
    require_real,
)
from novelfinder.transcript.alignment import (
    AlignmentError,
    AlignmentReviewRequired,
    MAX_CHARS_PER_SECOND,
    check_timing_budget,
    merge_segments,
    split_segment,
)

__all__ = [
    "SegmentError",
    "TranscriptSegment",
    "new_segment_id",
    "ASRResult",
    "require_real",
    "AlignmentError",
    "AlignmentReviewRequired",
    "MAX_CHARS_PER_SECOND",
    "check_timing_budget",
    "merge_segments",
    "split_segment",
]
