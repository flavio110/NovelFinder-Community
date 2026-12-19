"""
novelfinder.core.errors — nominal error hierarchy.

All errors have a unique `code` class attribute so callers can match
programmatically without parsing message strings.

No service, UI, or I/O imports allowed in this module.
"""
from __future__ import annotations


class NovelFinderError(Exception):
    """Base exception for all NovelFinder domain errors."""
    code: str = "NF_ERROR"

    def __init__(self, message: str = "", **context: object) -> None:
        super().__init__(message)
        self.context: dict[str, object] = context


# ── input / media ──────────────────────────────────────────────────────────────

class VideoNotFoundError(NovelFinderError):
    """Requested video file does not exist or is not readable."""
    code = "VIDEO_NOT_FOUND"


class InvalidMediaError(NovelFinderError):
    """File exists but cannot be decoded as valid media."""
    code = "INVALID_MEDIA"


# ── pipeline stages ────────────────────────────────────────────────────────────

class PipelineError(NovelFinderError):
    """Generic pipeline execution failure."""
    code = "PIPELINE_ERROR"


class TranscriptError(NovelFinderError):
    """Transcription (Whisper / ASR) stage failed."""
    code = "TRANSCRIPT_ERROR"


class OcrError(NovelFinderError):
    """OCR stage failed or returned no usable text."""
    code = "OCR_ERROR"


class FrameExtractionError(NovelFinderError):
    """FFmpeg frame-extraction step failed."""
    code = "FRAME_EXTRACTION_ERROR"


class SearchError(NovelFinderError):
    """Web-search or evidence-retrieval step failed."""
    code = "SEARCH_ERROR"


class IdentificationError(NovelFinderError):
    """AI identification of the source work failed or returned no candidates."""
    code = "IDENTIFICATION_ERROR"


# ── translation / dubbing ──────────────────────────────────────────────────────

class TranslationError(NovelFinderError):
    """Translation stage failed or produced empty output."""
    code = "TRANSLATION_ERROR"


class DubbingError(NovelFinderError):
    """TTS / dubbing stage failed."""
    code = "DUBBING_ERROR"


class SubtitleError(NovelFinderError):
    """Subtitle generation or alignment failed."""
    code = "SUBTITLE_ERROR"


# ── configuration / auth ───────────────────────────────────────────────────────

class ConfigError(NovelFinderError):
    """Invalid or missing application configuration."""
    code = "CONFIG_ERROR"


class AuthError(NovelFinderError):
    """Authentication or authorization check failed."""
    code = "AUTH_ERROR"


class PolicyViolationError(NovelFinderError):
    """Operation rejected by a content or usage policy."""
    code = "POLICY_VIOLATION"


# ── storage / persistence ──────────────────────────────────────────────────────

class StorageError(NovelFinderError):
    """Database or filesystem persistence operation failed."""
    code = "STORAGE_ERROR"


class ArtifactMissingError(NovelFinderError):
    """Expected output artifact was not produced."""
    code = "ARTIFACT_MISSING"


# ── budget / quota ─────────────────────────────────────────────────────────────

class BudgetExhaustedError(NovelFinderError):
    """Operation aborted because the API budget ceiling was reached."""
    code = "BUDGET_EXHAUSTED"


class QuotaError(NovelFinderError):
    """Provider quota exceeded; retry after back-off."""
    code = "QUOTA_ERROR"
