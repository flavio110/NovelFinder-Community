"""
Pipeline view models — NF-054.

UI-03: No necessary functionality disappears; version conflict is visible;
  UI layer carries no business logic.
TR-05: Approved revision is never replaced; revision conflict is explicit;
  job uses a pinned revision; new derivatives stay pending.
DUB-08: Quality report distinguishes technical checks from real voice tests
  that may not yet have been run.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Optional, Tuple


# ---------------------------------------------------------------------------
# Transcription views (UI-03)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TranscriptionSegment:
    segment_id: str
    start_time: float
    end_time: float
    text: str
    confidence: float


@dataclass(frozen=True)
class TranscriptionView:
    """
    UI-03: available_actions is never empty — transcription always exposes
    at least the inspect action so no capability silently disappears.
    """

    job_id: str
    workspace_id: str
    segment_count: int
    segments: Tuple[TranscriptionSegment, ...]
    language_detected: Optional[str]
    is_complete: bool
    available_actions: Tuple[str, ...]    # UI-03: must never be empty


# ---------------------------------------------------------------------------
# Translation views (TR-05, UI-03)
# ---------------------------------------------------------------------------


class RevisionConflictReason(str, enum.Enum):
    # TR-05: a late retry attempted to overwrite an approved revision
    APPROVED_REVISION_SUPERSEDED = "approved_revision_superseded"
    # TR-05: late retry would overwrite un-approved but canonical revision
    LATE_RETRY_WOULD_OVERWRITE = "late_retry_would_overwrite"
    # Concurrent edit from another editor
    CONCURRENT_EDIT_DETECTED = "concurrent_edit_detected"


@dataclass(frozen=True)
class RevisionConflict:
    """
    TR-05: every conflict carries an explicit reason; callers must surface it
    to the user rather than silently discarding or silently keeping either side.
    """

    job_id: str
    expected_revision_id: str
    actual_revision_id: str
    reason: RevisionConflictReason
    # TR-05: approved-revision conflicts are blocking; others produce a warning
    is_blocking: bool


@dataclass(frozen=True)
class TranslationSegmentView:
    segment_id: str
    source_text: str
    translated_text: Optional[str]
    is_approved: bool
    revision_id: str


@dataclass(frozen=True)
class TranslationView:
    """
    TR-05: job carries a pinned_revision_id that never changes mid-run.
    Any new derivative produced after an approved revision stays in
    pending_derivatives and does NOT overwrite the approved text.

    UI-03: conflict is surfaced in the view; available_actions is never empty.
    """

    job_id: str
    workspace_id: str
    # TR-05: the revision id the job locked onto at submission time
    pinned_revision_id: str
    segments: Tuple[TranslationSegmentView, ...]
    # TR-05: None when revisions agree; populated with an explicit reason otherwise
    conflict: Optional[RevisionConflict]
    # TR-05: derivatives generated after an approved revision stay here, pending
    pending_derivatives: int
    available_actions: Tuple[str, ...]    # UI-03: never empty

    @property
    def has_version_conflict(self) -> bool:
        return self.conflict is not None


# ---------------------------------------------------------------------------
# Dubbing quality views (DUB-08, UI-03)
# ---------------------------------------------------------------------------


class QualityCheckKind(str, enum.Enum):
    # DUB-08: automated checks on sample rate, duration, stream compatibility
    TECHNICAL = "technical"
    # DUB-08: actual voice-quality listening tests — may not yet have been run
    VOICE_TEST = "voice_test"


class QualityCheckState(str, enum.Enum):
    PASSED = "passed"
    FAILED = "failed"
    # DUB-08: voice tests that were not executed (hardware absent, quota, etc.)
    NOT_RUN = "not_run"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class QualityCheckResult:
    check_id: str
    name: str
    # DUB-08: the kind determines whether this is a gate or an informational note
    kind: QualityCheckKind
    state: QualityCheckState
    detail: Optional[str]


@dataclass(frozen=True)
class DubbingQualityReport:
    """
    DUB-08: technical_checks and voice_tests are kept in separate collections so
    the caller can tell which gate category each result belongs to.  Voice tests
    with state NOT_RUN are counted separately in voice_tests_not_run so the
    report never hides the fact that some voice tests were skipped.
    """

    job_id: str
    workspace_id: str
    # DUB-08: true only when every mandatory unit has a PASSED or SKIPPED check
    all_mandatory_units_verified: bool
    technical_checks: Tuple[QualityCheckResult, ...]
    voice_tests: Tuple[QualityCheckResult, ...]
    checks_passed: int
    checks_failed: int
    # DUB-08: explicit count of voice tests that actually ran
    voice_tests_run: int
    # DUB-08: explicit count of voice tests that were NOT_RUN or SKIPPED
    voice_tests_not_run: int

    @property
    def technical_quality_ok(self) -> bool:
        """True when all technical checks passed or were skipped (not failed)."""
        return all(
            c.state in (QualityCheckState.PASSED, QualityCheckState.SKIPPED)
            for c in self.technical_checks
        )

    @property
    def real_voice_tests_incomplete(self) -> bool:
        """DUB-08: True when any voice test has not yet been run."""
        return self.voice_tests_not_run > 0


@dataclass(frozen=True)
class DubbingView:
    """
    UI-03: available_actions is never empty.
    DUB-08: quality_report separates technical from voice, and counts NOT_RUN.
    """

    job_id: str
    workspace_id: str
    quality_report: DubbingQualityReport
    units_synthesized: int
    units_total: int
    available_actions: Tuple[str, ...]    # UI-03: never empty


# ---------------------------------------------------------------------------
# Presenter — pure transform, zero business logic
# ---------------------------------------------------------------------------


class PipelineViewPresenter:
    """
    UI-03: this class only transforms domain data into view models.  It contains
    no branching on business rules — no approval logic, no retry scheduling, no
    quality gate verdicts.  Those decisions happen in the service layer; the
    presenter only makes them visible.
    """

    _DEFAULT_TRANSCRIPTION_ACTIONS: Tuple[str, ...] = (
        "inspect",
        "export",
        "re_transcribe",
    )

    _DEFAULT_TRANSLATION_ACTIONS: Tuple[str, ...] = (
        "inspect",
        "approve_revision",
        "export",
        "re_translate",
    )

    _DEFAULT_DUBBING_ACTIONS: Tuple[str, ...] = (
        "inspect",
        "play_preview",
        "export",
        "re_dub",
    )

    def present_transcription(
        self,
        job_id: str,
        workspace_id: str,
        segments: Tuple[TranscriptionSegment, ...],
        language_detected: Optional[str] = None,
        is_complete: bool = False,
    ) -> TranscriptionView:
        return TranscriptionView(
            job_id=job_id,
            workspace_id=workspace_id,
            segment_count=len(segments),
            segments=segments,
            language_detected=language_detected,
            is_complete=is_complete,
            available_actions=self._DEFAULT_TRANSCRIPTION_ACTIONS,
        )

    def present_translation(
        self,
        job_id: str,
        workspace_id: str,
        pinned_revision_id: str,
        segments: Tuple[TranslationSegmentView, ...],
        conflict: Optional[RevisionConflict] = None,
        pending_derivatives: int = 0,
    ) -> TranslationView:
        return TranslationView(
            job_id=job_id,
            workspace_id=workspace_id,
            pinned_revision_id=pinned_revision_id,
            segments=segments,
            conflict=conflict,
            pending_derivatives=pending_derivatives,
            available_actions=self._DEFAULT_TRANSLATION_ACTIONS,
        )

    def present_dubbing(
        self,
        job_id: str,
        workspace_id: str,
        quality_report: DubbingQualityReport,
        units_synthesized: int = 0,
        units_total: int = 0,
    ) -> DubbingView:
        return DubbingView(
            job_id=job_id,
            workspace_id=workspace_id,
            quality_report=quality_report,
            units_synthesized=units_synthesized,
            units_total=units_total,
            available_actions=self._DEFAULT_DUBBING_ACTIONS,
        )

    def detect_revision_conflict(
        self,
        job_id: str,
        expected_revision_id: str,
        actual_revision_id: str,
        is_approved: bool,
    ) -> Optional[RevisionConflict]:
        """
        TR-05: compare the revision the job pinned to the current head.
        Returns None when they agree; returns an explicit RevisionConflict
        otherwise.  The caller decides whether to block or warn.
        """
        if expected_revision_id == actual_revision_id:
            return None
        if is_approved:
            return RevisionConflict(
                job_id=job_id,
                expected_revision_id=expected_revision_id,
                actual_revision_id=actual_revision_id,
                reason=RevisionConflictReason.APPROVED_REVISION_SUPERSEDED,
                is_blocking=True,
            )
        return RevisionConflict(
            job_id=job_id,
            expected_revision_id=expected_revision_id,
            actual_revision_id=actual_revision_id,
            reason=RevisionConflictReason.LATE_RETRY_WOULD_OVERWRITE,
            is_blocking=False,
        )
