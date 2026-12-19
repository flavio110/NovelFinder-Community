"""Isolate unsafe reused-cut resolutions without editing a verified plan.

The original evidence and all source rows remain available to the producer.
Only the requested work is narrowed, so the ordinary replay/integrity checks
remain authoritative. A neighbouring request must not pull a deferred cue
back into an action. Non-convergence retains the previous all-or-nothing stop.
"""
from __future__ import annotations

from typing import Any, Callable

from .translation_source_recovery_cache import (
    edge_only_ids, interval_rows, resolved_without_recovery,
)


def isolate_reused_edge_resolutions(
    plan: dict[str, Any], *, segments: list[Any], pending: list[Any],
    evidence: dict[str, Any], context_seconds: float,
    rebuild: Callable[[list[int]], dict[str, Any]], max_rounds: int = 8,
) -> tuple[dict[str, Any] | None, set[int], set[int]]:
    """Return a reproducible sub-plan, deferred IDs and IDs requiring fresh ASR.

``None`` means no plan can be applied in this run. Deferred IDs can include
non-pending neighbours: their original text and timing must also be preserved.
"""
    edge_ids = edge_only_ids(evidence, pending, context_seconds)
    unsafe = edge_ids & resolved_without_recovery(plan)
    if not unsafe:
        return plan, set(), set()
    rows = interval_rows(segments)
    by_id = {row['id']: row for row in rows}
    requested = set(plan['requested_ids'])
    def affected_cues(unsafe_ids: set[int]) -> set[int]:
        affected = set(unsafe_ids)
        for window in evidence.get('windows') or []:
            if not window.get('reused_from_cache'):
                continue
            left, right = float(window['start']), float(window['end'])
            if any(identifier in by_id and left <= by_id[identifier]['start']
                   and by_id[identifier]['end'] <= right for identifier in unsafe_ids):
                affected.update(row['id'] for row in rows
                                if left <= row['start'] and row['end'] <= right)
        return affected

    deferred = affected_cues(unsafe)
    # Keep every source cue in an affected reused cut. Do not remove the cut:
    # less evidence could change a neighbour's speech-absence decision.
    for _ in range(max(0, min(8, max_rounds))):
        remaining = sorted(requested - deferred)
        if not remaining:
            return None, deferred, unsafe
        candidate = rebuild(remaining)
        if candidate.get('requested_ids') != remaining:
            return None, deferred, unsafe
        conflicts = set()
        actions = [*candidate.get('recoveries', []), *candidate.get('non_dialogue', [])]
        if not actions:
            return None, deferred, unsafe
        for action in actions:
            members = set(action['source_ids'])
            if members & deferred:
                conflicts.update(members)
        newly_unsafe = edge_ids & resolved_without_recovery(candidate)
        unsafe.update(newly_unsafe)
        conflicts.update(affected_cues(newly_unsafe))
        if not conflicts:
            return candidate, deferred, unsafe
        expanded = deferred | conflicts
        if expanded == deferred:
            return None, deferred, unsafe
        deferred = expanded
    return None, deferred, unsafe
