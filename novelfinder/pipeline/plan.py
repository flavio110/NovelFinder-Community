"""
novelfinder.pipeline.plan — pipeline plan validation and execution result.

``PipelinePlan.validate()`` detects cycles in the dependency graph (PIPE-04)
and raises ``CyclicDependencyError`` before any stage executes.

``PipelineResult`` checks mandatory deliverables (PIPE-05): if any mandatory
stage kind is absent or INVALIDATED/FAILED, the result is incomplete.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from novelfinder.pipeline.errors import (
    CyclicDependencyError,
    DependencyNotSatisfiedError,
    MissingDeliverableError,
)
from novelfinder.pipeline.stage import StageKind, StageRecord, StageStatus


@dataclass
class PipelinePlan:
    """
    Mutable registry of stages for a single pipeline run.

    ``add_stage`` deduplicates by ``stage_id`` — adding the same stage twice
    is a no-op (PIPE-04 idempotency contract).
    """

    plan_id: str
    _stages: dict[str, StageRecord] = field(default_factory=dict, repr=False)

    @property
    def stages(self) -> dict[str, StageRecord]:
        return dict(self._stages)

    def add_stage(self, stage: StageRecord) -> None:
        """Register a stage. If ``stage_id`` already exists, this is a no-op."""
        if stage.stage_id not in self._stages:
            self._stages[stage.stage_id] = stage

    def update_stage(self, stage: StageRecord) -> None:
        """Replace an existing stage record."""
        self._stages[stage.stage_id] = stage

    def validate(self) -> None:
        """
        Validate the plan's dependency graph.

        Raises
        ------
        CyclicDependencyError
            If a cycle is detected (PIPE-04).
        DependencyNotSatisfiedError
            If a stage references a stage_id not in this plan.
        """
        # Check all dependencies are registered
        for sid, rec in self._stages.items():
            for dep in rec.depends_on:
                if dep not in self._stages:
                    raise DependencyNotSatisfiedError(
                        f"Stage {sid!r} depends on unknown stage {dep!r}"
                    )

        # Topological sort (Kahn's algorithm) to detect cycles
        in_degree: dict[str, int] = {sid: 0 for sid in self._stages}
        for rec in self._stages.values():
            for dep in rec.depends_on:
                in_degree[rec.stage_id] = in_degree[rec.stage_id] + 1

        queue = [sid for sid, deg in in_degree.items() if deg == 0]
        visited = 0

        while queue:
            sid = queue.pop(0)
            visited += 1
            # For each stage that depends on sid, reduce its in-degree
            for other_sid, other_rec in self._stages.items():
                if sid in other_rec.depends_on:
                    in_degree[other_sid] -= 1
                    if in_degree[other_sid] == 0:
                        queue.append(other_sid)

        if visited != len(self._stages):
            raise CyclicDependencyError(
                f"Cycle detected in pipeline plan {self.plan_id!r}"
            )

    def can_run(self, stage_id: str) -> bool:
        """
        Return True if all dependencies of ``stage_id`` are COMPLETED.

        Raises ``DependencyNotSatisfiedError`` if any dependency is FAILED or
        INVALIDATED (cannot progress without re-running the dependency first).
        """
        rec = self._stages[stage_id]
        for dep_id in rec.depends_on:
            dep = self._stages[dep_id]
            if dep.status != StageStatus.COMPLETED:
                if dep.status in (StageStatus.FAILED, StageStatus.INVALIDATED):
                    raise DependencyNotSatisfiedError(
                        f"Stage {stage_id!r} cannot run: dependency {dep_id!r} "
                        f"is {dep.status.value}"
                    )
                return False
        return True


@dataclass(frozen=True)
class DeliverableSpec:
    """Declares an expected output deliverable for the pipeline."""

    kind: StageKind
    mandatory: bool
    label: str


@dataclass(frozen=True)
class PipelineResult:
    """
    Final outcome of a pipeline run.

    A result is complete only when every mandatory deliverable has a COMPLETED
    stage in the plan. Missing or INVALIDATED mandatory deliverables cause the
    result to be ``incomplete``, never ``complete`` (PIPE-05 contract).

    Parameters
    ----------
    plan_id:
        The plan this result belongs to.
    completed_kinds:
        StageKind values that reached COMPLETED.
    missing_kinds:
        Mandatory StageKind values that are absent, FAILED, or INVALIDATED.
    failed_stage_ids:
        Stage IDs that ended in FAILED status.
    """

    plan_id: str
    completed_kinds: tuple[StageKind, ...]
    missing_kinds: tuple[StageKind, ...]
    failed_stage_ids: tuple[str, ...]

    @property
    def is_complete(self) -> bool:
        return len(self.missing_kinds) == 0 and len(self.failed_stage_ids) == 0

    @property
    def status(self) -> str:
        if self.failed_stage_ids:
            return "failed"
        if self.missing_kinds:
            return "incomplete"
        return "complete"


def build_result(
    plan: PipelinePlan,
    deliverables: "list[DeliverableSpec]",
) -> PipelineResult:
    """
    Construct a ``PipelineResult`` from the current plan state and deliverable specs.

    Parameters
    ----------
    plan:
        Plan with current stage statuses.
    deliverables:
        Expected outputs; mandatory ones must be COMPLETED.

    Returns
    -------
    PipelineResult
    """
    stages = plan.stages

    completed_kinds = tuple(
        rec.kind
        for rec in stages.values()
        if rec.status == StageStatus.COMPLETED
    )

    failed_stage_ids = tuple(
        sid
        for sid, rec in stages.items()
        if rec.status == StageStatus.FAILED
    )

    # For mandatory deliverables, check each kind has at least one COMPLETED stage
    completed_kind_set = set(completed_kinds)
    missing_kinds: list[StageKind] = []
    for spec in deliverables:
        if spec.mandatory and spec.kind not in completed_kind_set:
            missing_kinds.append(spec.kind)

    return PipelineResult(
        plan_id=plan.plan_id,
        completed_kinds=completed_kinds,
        missing_kinds=tuple(missing_kinds),
        failed_stage_ids=failed_stage_ids,
    )
