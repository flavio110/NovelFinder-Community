"""
novelfinder.transcript.alignment — segment alignment and editorial boundary checks.

Rules (MED-03):
  - Merging segments from different speakers is rejected (AlignmentError).
  - Origin is preserved on all operations.
  - Text that exceeds the timing budget raises AlignmentReviewRequired rather
    than being silently truncated.
  - ``split_segment`` produces two segments that together cover the original
    time range; both inherit the original segment_id-derived origin.

Readable speed limit: 17 chars/second is a common subtitle standard.
"""
from __future__ import annotations

from typing import Optional

from novelfinder.transcript.segment import TranscriptSegment, new_segment_id


class AlignmentError(Exception):
    """Raised when a merge or alignment operation violates a rule."""


class AlignmentReviewRequired(Exception):
    """
    Raised when text exceeds the timing budget.

    Callers should surface this to an editor rather than silently truncating.
    """


MAX_CHARS_PER_SECOND: float = 17.0  # standard subtitle reading speed


def merge_segments(a: TranscriptSegment, b: TranscriptSegment) -> TranscriptSegment:
    """
    Merge two segments into one covering ``min(a.start_ms, b.start_ms)`` to
    ``max(a.end_ms, b.end_ms)``.

    Rules:
      - Both segments must have the same speaker (or both ``None``).
      - Combined text = ``a.text + " " + b.text`` (earlier segment first).
      - Origin is set to ``merged:<a.origin>+<b.origin>``.
      - The merged segment gets a fresh ``segment_id``.

    Raises
    ------
    AlignmentError
        When speakers differ (cross-speaker merge is invalid).
    """
    if a.speaker != b.speaker:
        raise AlignmentError(
            f"Cannot merge segments with different speakers: "
            f"{a.speaker!r} vs {b.speaker!r}"
        )

    # Order by start time
    first, second = (a, b) if a.start_ms <= b.start_ms else (b, a)
    combined_text = first.text + " " + second.text
    new_origin = f"merged:{first.origin}+{second.origin}"

    return TranscriptSegment(
        segment_id=new_segment_id(),
        start_ms=first.start_ms,
        end_ms=max(first.end_ms, second.end_ms),
        text=combined_text,
        speaker=first.speaker,
        origin=new_origin,
    )


def split_segment(
    segment: TranscriptSegment,
    split_ms: int,
    text_a: str,
    text_b: str,
) -> tuple[TranscriptSegment, TranscriptSegment]:
    """
    Split one segment at ``split_ms`` into two.

    Parameters
    ----------
    segment:
        The segment to split.
    split_ms:
        The millisecond offset where the split occurs. Must be strictly between
        ``segment.start_ms`` and ``segment.end_ms``.
    text_a, text_b:
        Text for the first and second halves respectively.

    Returns
    -------
    (left, right)
        Two new segments. Both inherit origin from the original.

    Raises
    ------
    AlignmentError
        When ``split_ms`` is not strictly inside the segment's time range.
    AlignmentReviewRequired
        When either text half exceeds the timing budget for its time slice.
    """
    if not (segment.start_ms < split_ms < segment.end_ms):
        raise AlignmentError(
            f"split_ms {split_ms} must be strictly between "
            f"start_ms {segment.start_ms} and end_ms {segment.end_ms}"
        )

    origin_a = f"split-left:{segment.origin}"
    origin_b = f"split-right:{segment.origin}"

    left = TranscriptSegment(
        segment_id=new_segment_id(),
        start_ms=segment.start_ms,
        end_ms=split_ms,
        text=text_a,
        speaker=segment.speaker,
        origin=origin_a,
    )
    right = TranscriptSegment(
        segment_id=new_segment_id(),
        start_ms=split_ms,
        end_ms=segment.end_ms,
        text=text_b,
        speaker=segment.speaker,
        origin=origin_b,
    )

    # Check reading speed for both halves
    for seg in (left, right):
        _check_reading_speed(seg)

    return left, right


def check_timing_budget(segment: TranscriptSegment) -> None:
    """
    Raise ``AlignmentReviewRequired`` if the segment's text exceeds the
    reading speed budget (``MAX_CHARS_PER_SECOND``).

    This is called before a segment is finalized for subtitle output.
    """
    _check_reading_speed(segment)


def _check_reading_speed(segment: TranscriptSegment) -> None:
    duration_s = segment.duration_ms / 1000.0
    char_count = len(segment.text)
    if duration_s > 0 and (char_count / duration_s) > MAX_CHARS_PER_SECOND:
        raise AlignmentReviewRequired(
            f"Segment {segment.segment_id!r}: {char_count} chars in "
            f"{duration_s:.2f}s exceeds {MAX_CHARS_PER_SECOND} chars/s. "
            "Editorial review required — text was NOT truncated."
        )
