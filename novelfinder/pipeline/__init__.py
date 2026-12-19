"""
novelfinder.pipeline — pipeline stages, plans, and execution contracts.

Public API::

    from novelfinder.pipeline import (
        # Errors (PIPE-01)
        PipelineError,
        AIUnavailableError,
        SourceUnreachableError,
        InsufficientEvidenceError,
        CyclicDependencyError,
        DependencyNotSatisfiedError,
        MissingDeliverableError,
        # Stage (PIPE-03, PIPE-04)
        StageKind,
        StageStatus,
        StageRecord,
        invalidate_stages,
        # Plan and result (PIPE-04, PIPE-05)
        PipelinePlan,
        DeliverableSpec,
        PipelineResult,
        build_result,
    )
"""
from novelfinder.pipeline.errors import (
    AIUnavailableError,
    CyclicDependencyError,
    DependencyNotSatisfiedError,
    InsufficientEvidenceError,
    MissingDeliverableError,
    PipelineError,
    SourceUnreachableError,
)
from novelfinder.pipeline.plan import (
    DeliverableSpec,
    PipelinePlan,
    PipelineResult,
    build_result,
)
from novelfinder.pipeline.stage import (
    StageKind,
    StageRecord,
    StageStatus,
    invalidate_stages,
)
from novelfinder.pipeline.runner import canonical_video_id, rerun_conclusion_only, run_pipeline

__all__ = [
    "run_pipeline",
    "rerun_conclusion_only",
    "canonical_video_id",
    "PipelineError",
    "AIUnavailableError",
    "SourceUnreachableError",
    "InsufficientEvidenceError",
    "CyclicDependencyError",
    "DependencyNotSatisfiedError",
    "MissingDeliverableError",
    "StageKind",
    "StageStatus",
    "StageRecord",
    "invalidate_stages",
    "PipelinePlan",
    "DeliverableSpec",
    "PipelineResult",
    "build_result",
]
