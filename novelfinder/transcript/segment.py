"""
novelfinder.transcript.segment — transcript segment with stable identity.

Rules:
  - ``start_ms < end_ms`` is enforced at construction.
  - ``segment_id`` is stable: editing a segment never changes its ID or origin.
  - Two segments may overlap (simultaneous speakers) — this is valid and stored.
  - ``speaker=None`` means genuinely unknown — never invented.
  - Overlap detection is available for callers that need it.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from typing import Optional


class SegmentError(Exception):
    """Raised when a segment is constructed with invalid timing."""


@dataclass(frozen=True)
class TranscriptSegment:
    """
    One unit of transcribed speech.

    Parameters
    ----------
    segment_id:
        Stable UUID; never changes on edit or merge.
    start_ms:
        Segment start in milliseconds from media start.
    end_ms:
        Segment end in milliseconds (exclusive). Must be > start_ms.
    text:
        Transcribed or edited text.
    speaker:
        Speaker label (diarisation result or manual) — ``None`` if unknown.
    origin:
        Provenance string: ASR engine name, "manual", "aligned", etc.
    """

    segment_id: str
    start_ms: int
    end_ms: int
    text: str
    speaker: Optional[str]
    origin: str

    def __post_init__(self) -> None:
        if self.start_ms < 0:
            raise SegmentError(f"start_ms must be >= 0, got {self.start_ms}")
        if self.end_ms <= self.start_ms:
            raise SegmentError(
                f"end_ms ({self.end_ms}) must be > start_ms ({self.start_ms})"
            )

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    def overlaps(self, other: "TranscriptSegment") -> bool:
        """Return True if this segment shares any time with ``other``."""
        return self.start_ms < other.end_ms and other.start_ms < self.end_ms

    def edit_text(self, new_text: str) -> "TranscriptSegment":
        """Return a copy with updated text; segment_id and origin unchanged."""
        return replace(self, text=new_text)

    def edit_timing(self, start_ms: int, end_ms: int) -> "TranscriptSegment":
        """Return a copy with updated timing; segment_id and origin unchanged."""
        return replace(self, start_ms=start_ms, end_ms=end_ms)


def new_segment_id() -> str:
    return str(uuid.uuid4())
