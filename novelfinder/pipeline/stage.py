"""
novelfinder.pipeline.stage — stage records and invalidation.

``StageRecord`` is an immutable snapshot of one pipeline stage.

Invalidation rules (PIPE-03):
- ``invalidate_stages(stages, changed_ids)`` marks only the stages whose
  ``depends_on`` set (directly or transitively) intersects ``changed_ids``.
- Stages that do not depend on the changed set are untouched.
- Already-completed stages become ``INVALIDATED`` when a dependency changes;
  they are NOT deleted — existing artifacts are preserved (PIPE-05 contract).

Idempotency (PIPE-04):
- Two ``StageRecord`` entries with the same ``stage_id`` are the same stage.
- A plan registry (dict keyed by stage_id) naturally deduplicates them.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, replace
from typing import Optional


class StageKind(str, enum.Enum):
    INGEST = "ingest"
    TRANSCRIBE = "transcribe"
    IDENTIFY = "identify"
    TRANSLATE = "translate"
    DUB = "dub"
    SUBTITLE = "subtitle"
    CONCLUDE = "conclude"


class StageStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    INVALIDATED = "invalidated"


@dataclass(frozen=True)
class StageRecord:
    """
    Immutable snapshot of a pipeline stage.

    Parameters
    ----------
    stage_id:
        Stable identifier (used for deduplication in PIPE-04).
    kind:
        Logical type of the stage.
    status:
        Current lifecycle status.
    depends_on:
        Frozenset of stage_ids this stage requires before it may run.
    artifact_id:
        Output artifact reference when status is COMPLETED; None otherwise.
    error_code:
        Typed error code when status is FAILED; None otherwise.
    error_message:
        Human-readable failure description; None when not failed.
    """

    stage_id: str
    kind: StageKind
    status: StageStatus
    depends_on: frozenset
    artifact_id: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None

    def with_status(
        self,
        status: StageStatus,
        *,
        artifact_id: Optional[str] = None,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> "StageRecord":
        return replace(
            self,
            status=status,
            artifact_id=artifact_id if artifact_id is not None else self.artifact_id,
            error_code=error_code,
            error_message=error_message,
        )


def _transitive_dependents(
    stages: dict[str, StageRecord],
    changed_ids: set[str],
) -> set[str]:
    """Return all stage_ids whose completion depends (transitively) on ``changed_ids``."""
    dependents: set[str] = set()
    # BFS over the reverse edge list (who depends on what).
    frontier = set(changed_ids)
    while frontier:
        next_frontier: set[str] = set()
        for sid, rec in stages.items():
            if sid not in dependents and rec.depends_on & frontier:
                dependents.add(sid)
                next_frontier.add(sid)
        frontier = next_frontier
    return dependents


def invalidate_stages(
    stages: dict[str, StageRecord],
    changed_ids: set[str],
) -> dict[str, StageRecord]:
    """
    Return a new stages dict with all transitive dependents of ``changed_ids`` marked INVALIDATED.

    Only COMPLETED stages become INVALIDATED; PENDING/RUNNING/FAILED stages are
    unchanged (they will re-run anyway). INVALIDATED stages keep their ``artifact_id``
    so completed work is not lost (PIPE-05 preservation contract).

    Parameters
    ----------
    stages:
        Current stage registry.
    changed_ids:
        Stage IDs whose outputs changed, triggering downstream invalidation.

    Returns
    -------
    New stages dict (originals not mutated).
    """
    to_invalidate = _transitive_dependents(stages, changed_ids)
    result = dict(stages)
    for sid in to_invalidate:
        rec = result[sid]
        if rec.status == StageStatus.COMPLETED:
            result[sid] = replace(rec, status=StageStatus.INVALIDATED)
    return result
