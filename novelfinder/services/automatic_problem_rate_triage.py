"""Automatic, conservative 80% triage for NovelFinder.

The percentage controls optional *diagnostic escalation*, never eligibility
for dubbing. Source, translation, and timing safety gates always prevail.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

DEFAULT_THRESHOLD = 0.80


@dataclass(frozen=True)
class TriageMetrics:
    total: int
    problem_count: int
    percentage: float
    diagnostic_escalation: bool
    ignore_nonblocking_warnings: bool
    critical_problem_count: int
    blocking: bool
    eligible_for_dubbing: bool


def compute_automatic_problem_triage(
    *,
    total_segments: int,
    problem_segment_ids: set[int],
    critical_segment_ids: set[int],
    machine_status: Mapping[str, Any] | None = None,
    threshold: float = DEFAULT_THRESHOLD,
) -> TriageMetrics:
    """Measure *unique affected segments*, not repeated model error reports.

    A low aggregate percentage cannot turn a missing hash, a content error,
    an unapproved translation, or a bad audio window into an accepted output.
    """
    if type(total_segments) is not int or total_segments <= 0:
        raise ValueError("TOTAL_SEGMENTS_INVALID")
    if not (type(threshold) is float and 0.0 < threshold <= 1.0):
        raise ValueError("THRESHOLD_INVALID")
    for group in (problem_segment_ids, critical_segment_ids):
        if type(group) is not set or any(
            type(x) is not int or x < 1 or x > total_segments for x in group
        ):
            raise ValueError("INVALID_SEGMENT_IDS")
    if not critical_segment_ids.issubset(problem_segment_ids):
        raise ValueError("CRITICAL_IDS_NOT_IN_PROBLEMS")
    rate = len(problem_segment_ids) / total_segments
    escalate = rate >= threshold
    status = machine_status or {}
    all_flags = (
        status.get("machine_accepted") is True
        and status.get("automatic_quality_accepted") is True
        and status.get("automatic_dubbing_authorized") is True
    )
    blocked = bool(critical_segment_ids) or not all_flags
    return TriageMetrics(
        total=total_segments,
        problem_count=len(problem_segment_ids),
        percentage=round(rate * 100.0, 5),
        diagnostic_escalation=escalate,
        ignore_nonblocking_warnings=not escalate,
        critical_problem_count=len(critical_segment_ids),
        blocking=blocked,
        eligible_for_dubbing=not blocked,
    )
