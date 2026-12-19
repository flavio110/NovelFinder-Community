"""
novelfinder.visual.ocr_adapter — OCR adapter protocol and observation types.

``OCRAdapter`` is a protocol satisfied by any object with ``is_available()``
and ``process_frame()`` methods. The instrumented stub ``RecordingOCRAdapter``
is provided for tests: it records every frame it receives so tests can verify
that frames *actually arrived* at the adapter (MED-04).

``VisualFailureReason`` distinguishes the two failure modes (MED-05):
  - ``NO_ELIGIBLE_FRAME``: the sampler found no eligible frames.
  - ``OCR_UNAVAILABLE``: the adapter reports it is not available.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Optional, Protocol

from novelfinder.visual.frame import FrameRecord


class VisualFailureReason(enum.Enum):
    NO_ELIGIBLE_FRAME = "no_eligible_frame"
    OCR_UNAVAILABLE = "ocr_unavailable"


@dataclass(frozen=True)
class VisualObservation:
    """Result of one OCR pass on one frame."""

    frame_id: str
    timestamp_ms: int
    frame_hash: str
    text: str
    engine: str


class OCRAdapter(Protocol):
    """Protocol for OCR engines."""

    def is_available(self) -> bool: ...

    def process_frame(
        self,
        frame_record: FrameRecord,
        frame_bytes: bytes,
    ) -> Optional[VisualObservation]: ...


class RecordingOCRAdapter:
    """
    Instrumented OCR adapter for testing.

    Records every (FrameRecord, bytes) pair it receives in ``received_frames``.
    Returns a configurable observation or None.
    """

    def __init__(
        self,
        *,
        available: bool = True,
        fixed_text: Optional[str] = "detected text",
    ) -> None:
        self._available = available
        self._fixed_text = fixed_text
        self.received_frames: list[tuple[FrameRecord, bytes]] = []

    def is_available(self) -> bool:
        return self._available

    def process_frame(
        self,
        frame_record: FrameRecord,
        frame_bytes: bytes,
    ) -> Optional[VisualObservation]:
        # Record receipt — this is what MED-04 verifies
        self.received_frames.append((frame_record, frame_bytes))

        if self._fixed_text is None:
            return None

        return VisualObservation(
            frame_id=frame_record.frame_id,
            timestamp_ms=frame_record.timestamp_ms,
            frame_hash=frame_record.frame_hash,
            text=self._fixed_text,
            engine="recording-stub",
        )


class UnavailableOCRAdapter:
    """Adapter that reports itself as unavailable (for testing MED-05)."""

    def is_available(self) -> bool:
        return False

    def process_frame(
        self,
        frame_record: FrameRecord,
        frame_bytes: bytes,
    ) -> Optional[VisualObservation]:
        raise RuntimeError("UnavailableOCRAdapter should never be called")
