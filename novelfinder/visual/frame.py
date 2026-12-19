"""
novelfinder.visual.frame — frame record and eligibility.

A ``FrameRecord`` is lightweight metadata about one extracted video frame.
It does not carry the raw bytes — those are passed separately to the OCR adapter
so the record remains cheap to create and compare.

Eligibility is a caller-supplied predicate, not a hard-coded rule, so tests can
inject controlled fixtures.
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class FrameRecord:
    """
    Metadata for one video frame candidate.

    Parameters
    ----------
    frame_id:
        Stable UUID for this frame extraction.
    timestamp_ms:
        Position of the frame in the source video (milliseconds from start).
    frame_hash:
        SHA-256 hex digest of the raw frame bytes.
    byte_count:
        Size of the frame bytes.
    source_path:
        Origin video path or identifier.
    """

    frame_id: str
    timestamp_ms: int
    frame_hash: str
    byte_count: int
    source_path: str


def make_frame_record(
    frame_bytes: bytes,
    timestamp_ms: int,
    source_path: str,
) -> FrameRecord:
    """Create a ``FrameRecord`` from raw frame bytes and position."""
    return FrameRecord(
        frame_id=str(uuid.uuid4()),
        timestamp_ms=timestamp_ms,
        frame_hash=hashlib.sha256(frame_bytes).hexdigest(),
        byte_count=len(frame_bytes),
        source_path=source_path,
    )


# Eligibility predicate type: (FrameRecord, bytes) → bool
EligibilityPredicate = Callable[["FrameRecord", bytes], bool]


def always_eligible(_record: FrameRecord, _bytes: bytes) -> bool:
    """Default predicate: all frames are eligible."""
    return True


def never_eligible(_record: FrameRecord, _bytes: bytes) -> bool:
    """Predicate that marks no frames as eligible (for testing MED-05)."""
    return False
