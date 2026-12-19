"""
novelfinder.verification.verifier — candidate verification logic.

``verify_candidate`` examines a list of ``EvidenceRecord`` entries and applies
three rules (RES-03):

  1. **Deduplication by origin** — multiple records from the same ``source_origin``
     are collapsed to a single representative (the copy rule).  Each distinct
     origin counts as at most one independent confirmation.

  2. **Contradiction detection** — if distinct origins support different titles,
     all titles except the most-supported one are contradictions.  The conclusion
     status is ``CONTRADICTED``.

  3. **Confirmation threshold** — if >= ``min_independent_sources`` distinct
     origins agree on the same title, the conclusion is ``CONFIRMED``.  Otherwise
     the conclusion is ``IN_REVIEW``.

Contradiction takes precedence: if there is both a contradiction AND enough
sources for the leading title, ``CONTRADICTED`` wins.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

from novelfinder.verification.candidate import (
    EvidenceRecord,
    VerificationConclusion,
    VerificationStatus,
)


def verify_candidate(
    candidate_id: str,
    evidence: "list[EvidenceRecord]",
    *,
    min_independent_sources: int = 2,
) -> VerificationConclusion:
    """
    Verify a candidate against its collected evidence.

    Parameters
    ----------
    candidate_id:
        The candidate being verified.
    evidence:
        All evidence records for this candidate (may include copies).
    min_independent_sources:
        Minimum number of distinct origins needed to CONFIRM a title.

    Returns
    -------
    VerificationConclusion
    """
    if min_independent_sources < 1:
        raise ValueError("min_independent_sources must be >= 1")

    evidence_for_candidate = [e for e in evidence if e.candidate_id == candidate_id]

    # Collapse copies: keep one record per (source_origin, claimed_title) pair.
    # This means the same origin can still assert different titles (contradicts
    # itself), but two records from the same origin for the same title merge.
    seen: set[tuple[str, str]] = set()
    deduplicated: list[EvidenceRecord] = []
    for rec in evidence_for_candidate:
        key = (rec.source_origin, rec.claimed_title)
        if key not in seen:
            seen.add(key)
            deduplicated.append(rec)

    # Count distinct origins per title.
    # If the same origin claims different titles, it counts once per distinct title.
    title_origins: dict[str, set[str]] = defaultdict(set)
    for rec in deduplicated:
        title_origins[rec.claimed_title].add(rec.source_origin)

    if not title_origins:
        return VerificationConclusion(
            candidate_id=candidate_id,
            status=VerificationStatus.IN_REVIEW,
            confirmed_title=None,
            independent_source_count=0,
            contradictions=(),
            evidence_count=len(evidence_for_candidate),
        )

    # Find the title with the most independent origins.
    leading_title = max(title_origins, key=lambda t: len(title_origins[t]))
    leading_count = len(title_origins[leading_title])

    # Contradictions: all titles with at least one distinct origin support that
    # are NOT the leading title.
    other_titles = [t for t in title_origins if t != leading_title]

    if other_titles:
        return VerificationConclusion(
            candidate_id=candidate_id,
            status=VerificationStatus.CONTRADICTED,
            confirmed_title=None,  # contradiction means no confirmed title
            independent_source_count=leading_count,
            contradictions=tuple(sorted(other_titles)),
            evidence_count=len(evidence_for_candidate),
        )

    # No contradictions. Check if we have enough independent sources.
    if leading_count >= min_independent_sources:
        return VerificationConclusion(
            candidate_id=candidate_id,
            status=VerificationStatus.CONFIRMED,
            confirmed_title=leading_title,
            independent_source_count=leading_count,
            contradictions=(),
            evidence_count=len(evidence_for_candidate),
        )

    return VerificationConclusion(
        candidate_id=candidate_id,
        status=VerificationStatus.IN_REVIEW,
        confirmed_title=None,
        independent_source_count=leading_count,
        contradictions=(),
        evidence_count=len(evidence_for_candidate),
    )
