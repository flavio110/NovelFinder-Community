"""
novelfinder.verification.candidate — evidence records and verification conclusions.

Key invariants (RES-03):
  - Two ``EvidenceRecord`` entries with the same ``source_origin`` count as ONE
    independent confirmation, regardless of how many times that origin is cited.
    Copies of the same source are not independent corroboration.
  - Entries from different origins with different ``claimed_title`` values are
    contradictions.
  - A candidate is ``CONFIRMED`` only when >= ``min_independent_sources`` distinct
    origins agree on the same title.
  - A candidate remains ``IN_REVIEW`` when fewer than the required number of
    independent sources have confirmed any single title (even if no contradiction
    exists yet).
"""
from __future__ import annotations

import enum
import uuid
import time
from dataclasses import dataclass
from typing import Optional


class VerificationStatus(enum.Enum):
    IN_REVIEW = "in_review"
    CONFIRMED = "confirmed"
    CONTRADICTED = "contradicted"


@dataclass(frozen=True)
class EvidenceRecord:
    """
    One piece of evidence pointing to a candidate work.

    Parameters
    ----------
    evidence_id:
        Stable identifier for this piece of evidence.
    candidate_id:
        The candidate being verified.
    source_origin:
        Origin URL or identifier of the source. Two records with the same
        ``source_origin`` are treated as copies of the same source.
    claimed_title:
        The title this source attributes to the candidate.
    recorded_at:
        Unix timestamp when this evidence was collected.
    """

    evidence_id: str
    candidate_id: str
    source_origin: str
    claimed_title: str
    recorded_at: float


@dataclass(frozen=True)
class VerificationConclusion:
    """
    Result of verifying a candidate against collected evidence.

    Parameters
    ----------
    candidate_id:
        The candidate that was verified.
    status:
        Outcome of the verification.
    confirmed_title:
        The agreed title if status is CONFIRMED; otherwise None.
    independent_source_count:
        Number of distinct source origins that support the leading title.
    contradictions:
        Tuple of titles that conflict with the leading title (empty unless
        status is CONTRADICTED).
    evidence_count:
        Total number of evidence records considered (including copies).
    """

    candidate_id: str
    status: VerificationStatus
    confirmed_title: Optional[str]
    independent_source_count: int
    contradictions: tuple[str, ...]
    evidence_count: int


def make_evidence(
    candidate_id: str,
    source_origin: str,
    claimed_title: str,
    *,
    _now: Optional[float] = None,
) -> EvidenceRecord:
    """Convenience constructor for an EvidenceRecord with a fresh UUID."""
    return EvidenceRecord(
        evidence_id=str(uuid.uuid4()),
        candidate_id=candidate_id,
        source_origin=source_origin,
        claimed_title=claimed_title,
        recorded_at=_now if _now is not None else time.time(),
    )
