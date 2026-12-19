"""
novelfinder.visual.pipeline — visual analysis pipeline.

Links frame eligibility → OCR adapter → observations.

Rules (MED-04/MED-05):
  - At least one frame must be received by the adapter for the result to succeed.
  - If no eligible frames exist → ``VisualFailureReason.NO_ELIGIBLE_FRAME``.
  - If the adapter is unavailable → ``VisualFailureReason.OCR_UNAVAILABLE``.
  - No observations are fabricated in either failure case.
  - ``frames_received`` counts frames actually passed to the adapter (not just selected).

Usage::

    from novelfinder.visual.pipeline import run_visual_analysis
    from novelfinder.visual.frame import make_frame_record, always_eligible
    from novelfinder.visual.ocr_adapter import RecordingOCRAdapter

    frames = [(make_frame_record(data, ts, "video.mp4"), data) for ts, data in ...]
    adapter = RecordingOCRAdapter()
    result = run_visual_analysis(frames, adapter, eligible=always_eligible)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from novelfinder.visual.frame import EligibilityPredicate, FrameRecord, always_eligible
from novelfinder.visual.ocr_adapter import (
    OCRAdapter,
    VisualFailureReason,
    VisualObservation,
)


@dataclass(frozen=True)
class VisualAnalysisResult:
    """
    Outcome of ``run_visual_analysis``.

    Parameters
    ----------
    observations:
        Tuple of OCR observations — one per eligible frame that produced output.
    failure_reason:
        ``None`` on success; a ``VisualFailureReason`` on failure.
    frames_received:
        Number of frames actually passed to the adapter.
    frames_eligible:
        Number of frames that passed the eligibility predicate.
    """

    observations: tuple[VisualObservation, ...]
    failure_reason: Optional[VisualFailureReason]
    frames_received: int
    frames_eligible: int

    def succeeded(self) -> bool:
        return self.failure_reason is None and self.frames_received > 0


def run_visual_analysis(
    frame_pairs: "list[tuple[FrameRecord, bytes]]",
    adapter: OCRAdapter,
    *,
    eligible: EligibilityPredicate = always_eligible,
) -> VisualAnalysisResult:
    """
    Run OCR on eligible frames.

    Parameters
    ----------
    frame_pairs:
        List of (FrameRecord, frame_bytes) to process.
    adapter:
        OCR adapter to use.
    eligible:
        Predicate called on each (FrameRecord, bytes) pair.
        Only frames for which this returns True are passed to the adapter.

    Returns
    -------
    VisualAnalysisResult
        Observations from the adapter, or a failure_reason when no work was done.
    """
    if not adapter.is_available():
        return VisualAnalysisResult(
            observations=(),
            failure_reason=VisualFailureReason.OCR_UNAVAILABLE,
            frames_received=0,
            frames_eligible=0,
        )

    eligible_pairs = [
        (record, frame_bytes)
        for record, frame_bytes in frame_pairs
        if eligible(record, frame_bytes)
    ]

    if not eligible_pairs:
        return VisualAnalysisResult(
            observations=(),
            failure_reason=VisualFailureReason.NO_ELIGIBLE_FRAME,
            frames_received=0,
            frames_eligible=0,
        )

    observations: list[VisualObservation] = []
    frames_received = 0

    for record, frame_bytes in eligible_pairs:
        obs = adapter.process_frame(record, frame_bytes)
        frames_received += 1  # count frames actually passed to adapter
        if obs is not None:
            observations.append(obs)

    return VisualAnalysisResult(
        observations=tuple(observations),
        failure_reason=None,
        frames_received=frames_received,
        frames_eligible=len(eligible_pairs),
    )
