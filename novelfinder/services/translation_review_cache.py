"""Select evidence by candidate and review revision, never by snapshot freshness."""
from __future__ import annotations

from typing import Any
import hashlib


def current_rejection(
    record: Any, *, policy_version: str, quality_version: str,
) -> bool:
    """Only reuse a rejection issued under the rules still in force."""
    if not isinstance(record, dict) or record.get("cache_conflict"):
        return False
    review = record.get("review")
    if not isinstance(review, dict) or review.get("decision") != "rejected":
        return False
    if review.get("semantic_policy_version") != policy_version:
        return False
    deterministic = (
        review.get("model") == "deterministic_quality_gate"
        or review.get("reviewer") == "shared_deterministic_gate"
    )
    return not deterministic or review.get("deterministic_quality_version") == quality_version


def current_deterministic_rejection(
    record: Any, *, policy_version: str, quality_version: str,
) -> bool:
    """Only a deterministic-gate rejection under the rules still in force.

    Semantic-judge verdicts are advisory and never count here: provider
    retry eligibility is decided by deterministic gates alone.
    """
    if not isinstance(record, dict) or record.get("cache_conflict"):
        return False
    review = record.get("review")
    if not isinstance(review, dict) or review.get("decision") != "rejected":
        return False
    if not (
        review.get("model") == "deterministic_quality_gate"
        or review.get("reviewer") == "shared_deterministic_gate"
    ):
        return False
    return (
        review.get("semantic_policy_version") == policy_version
        and review.get("deterministic_quality_version") == quality_version
    )


def rejection_matches_source(record: Any, source: str, target_language: str) -> bool:
    """Prove a provider's history belongs to this source, not just this row ID."""
    if not isinstance(record, dict):
        return False
    source_hash = hashlib.sha256((source + "\0" + target_language).encode("utf-8")).hexdigest()
    if record.get("source_target_sha256"):
        return record["source_target_sha256"] == source_hash  # type: ignore[no-any-return]  # valor vindo de JSON e Any; == com Any devolve Any
    # Older histories store no source, but an untruncated candidate can prove
    # membership using the original source/candidate/language digest.
    candidate = record.get("candidate")
    if record.get("candidate_truncated") or not isinstance(candidate, str) or not candidate:
        return False
    digest = hashlib.sha256((source + "\0" + candidate + "\0" + target_language).encode("utf-8")).hexdigest()
    return record.get("draft_sha256") == digest


def _revision(record: dict[str, Any]) -> int:
    value = record.get("reviewed_at_ns")
    return value if type(value) is int and value > 0 else 0


def has_acceptance_evidence(review: Any) -> bool:
    if not isinstance(review, dict) or review.get("decision") != "accepted":
        return False
    for key in ("source_facts", "candidate_facts"):
        values = review.get(key)
        if not isinstance(values, list) or not values:
            return False
        if not all(isinstance(value, str) and value.strip() for value in values):
            return False
    return all(isinstance(review.get(key), list) and not review[key]
               for key in ("omissions", "additions", "uncertainties"))


def merge_candidate_review(
    previous: dict[str, Any] | None,
    incoming: dict[str, Any],
    *,
    policy_version: str,
) -> dict[str, Any]:
    """Merge records for one ID and draft hash, including legacy snapshots.

    A snapshot can copy hundreds of old records. Its mtime therefore cannot
    establish which verdict was issued last. Prefer the requested policy and
    explicit per-record revisions. Contradictory unversioned verdicts require
    a fresh judgement instead of choosing whichever snapshot was copied last.
    """
    if previous is None:
        return dict(incoming)
    if previous.get("draft_sha256") != incoming.get("draft_sha256"):
        raise ValueError("Cannot merge reviews of different candidates")
    old_review = previous.get("review")
    new_review = incoming.get("review")
    old_review = old_review if isinstance(old_review, dict) else {}
    new_review = new_review if isinstance(new_review, dict) else {}
    old_current = old_review.get("semantic_policy_version") == policy_version
    new_current = new_review.get("semantic_policy_version") == policy_version
    if old_current != new_current:
        return dict(incoming if new_current else previous)
    old_revision, new_revision = _revision(previous), _revision(incoming)
    if old_revision != new_revision:
        return dict(incoming if new_revision > old_revision else previous)
    if previous.get("cache_conflict") or incoming.get("cache_conflict"):
        return dict(previous if previous.get("cache_conflict") else incoming)
    if old_review.get("decision") == new_review.get("decision"):
        if old_review.get("decision") == "accepted":
            old_valid, new_valid = has_acceptance_evidence(old_review), has_acceptance_evidence(new_review)
            if old_valid != new_valid:
                return dict(previous if old_valid else incoming)
        return dict(incoming)
    return {
        "draft_sha256": incoming.get("draft_sha256"),
        "reviewed_at_ns": new_revision,
        "cache_conflict": True,
        "review": {
            "decision": "rejected",
            "reason": "semantic_judge_unavailable:cache_verdict_conflict",
            "source_facts": [], "candidate_facts": [],
            "omissions": [], "additions": [],
            "uncertainties": ["avaliacao_local_indisponivel", "cache_verdict_conflict"],
            "model": "", "reviewer": "review_cache",
            "semantic_policy_version": policy_version if new_current else "",
        },
    }
