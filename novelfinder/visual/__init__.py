"""
novelfinder.visual — frame sampling and OCR pipeline.

Public API::

    from novelfinder.visual import (
        FrameRecord,
        make_frame_record,
        always_eligible,
        never_eligible,
        EligibilityPredicate,
        VisualFailureReason,
        VisualObservation,
        OCRAdapter,
        RecordingOCRAdapter,
        UnavailableOCRAdapter,
        VisualAnalysisResult,
        run_visual_analysis,
    )
"""
from novelfinder.visual.frame import (
    EligibilityPredicate,
    FrameRecord,
    always_eligible,
    make_frame_record,
    never_eligible,
)
from novelfinder.visual.ocr_adapter import (
    OCRAdapter,
    RecordingOCRAdapter,
    UnavailableOCRAdapter,
    VisualFailureReason,
    VisualObservation,
)
from novelfinder.visual.pipeline import VisualAnalysisResult, run_visual_analysis

__all__ = [
    "EligibilityPredicate",
    "FrameRecord",
    "always_eligible",
    "make_frame_record",
    "never_eligible",
    "OCRAdapter",
    "RecordingOCRAdapter",
    "UnavailableOCRAdapter",
    "VisualFailureReason",
    "VisualObservation",
    "VisualAnalysisResult",
    "run_visual_analysis",
]
