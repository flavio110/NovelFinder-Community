"""
novelfinder.pipeline.errors — typed pipeline error hierarchy.

Each error subclass has a distinct ``error_code`` (PIPE-01 contract).
No error type may produce an invented title or be silently converted to success.
"""
from __future__ import annotations


class PipelineError(Exception):
    """Base class for all pipeline errors."""

    error_code: str = "PIPELINE_ERROR"

    def __init__(self, message: str = "") -> None:
        super().__init__(message)
        self.message = message

    def __repr__(self) -> str:
        return f"{type(self).__name__}(code={self.error_code!r}, message={self.message!r})"


class AIUnavailableError(PipelineError):
    """AI/LLM service is not reachable or has no capacity."""

    error_code = "AI_UNAVAILABLE"


class SourceUnreachableError(PipelineError):
    """Source media or metadata URL is not reachable (network/auth)."""

    error_code = "SOURCE_UNREACHABLE"


class InsufficientEvidenceError(PipelineError):
    """Not enough independent evidence to identify or confirm the work."""

    error_code = "INSUFFICIENT_EVIDENCE"


class CyclicDependencyError(PipelineError):
    """A cycle was detected in the pipeline stage dependency graph."""

    error_code = "CYCLIC_DEPENDENCY"


class DependencyNotSatisfiedError(PipelineError):
    """A required upstream stage has not completed successfully."""

    error_code = "DEPENDENCY_NOT_SATISFIED"


class MissingDeliverableError(PipelineError):
    """One or more mandatory deliverables are absent or corrupted."""

    error_code = "MISSING_DELIVERABLE"
