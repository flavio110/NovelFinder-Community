from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable
import math
import time


class DesiredState(str, Enum):
    COMPLETED = "completed"
    CANCELED = "canceled"


class ObservedState(str, Enum):
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_RESOURCE = "waiting_resource"
    WAITING_DEPENDENCY = "waiting_dependency"
    RECOVERING = "recovering"
    FAILED = "failed"
    CANCELED = "canceled"
    COMPLETED = "completed"


TERMINAL_OBSERVED = {ObservedState.COMPLETED.value, ObservedState.CANCELED.value}
NONTERMINAL_OBSERVED = {
    ObservedState.PENDING.value,
    ObservedState.QUEUED.value,
    ObservedState.RUNNING.value,
    ObservedState.WAITING_RESOURCE.value,
    ObservedState.WAITING_DEPENDENCY.value,
    ObservedState.RECOVERING.value,
    ObservedState.FAILED.value,
}


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str

    def __post_init__(self) -> None:
        value = float(self.value)
        if not math.isfinite(value):
            raise ValueError(f"NON_FINITE_QUANTITY:{self.unit}")
        object.__setattr__(self, "value", value)
        object.__setattr__(self, "unit", str(self.unit))

    def require_nonnegative(self) -> "Quantity":
        if self.value < 0:
            raise ValueError(f"NEGATIVE_QUANTITY:{self.unit}:{self.value}")
        return self


@dataclass
class ResourceEnvelope:
    cpu_fraction: float = 0.0
    ram_mib: float = 0.0
    vram_mib: float = 0.0
    disk_mib: float = 0.0
    network_mib: float = 0.0
    estimated_seconds: float = 0.0
    estimated_cost_usd: float = 0.0

    def validate(self) -> "ResourceEnvelope":
        for name in (
            "cpu_fraction",
            "ram_mib",
            "vram_mib",
            "disk_mib",
            "network_mib",
            "estimated_seconds",
            "estimated_cost_usd",
        ):
            value = float(getattr(self, name))
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"INVALID_RESOURCE_VALUE:{name}:{value}")
        if self.cpu_fraction > 1.0:
            raise ValueError(f"CPU_FRACTION_OUT_OF_RANGE:{self.cpu_fraction}")
        return self


@dataclass
class WorkIR:
    work_id: str
    run_id: str
    stage: str
    goal: str
    desired_state: str = DesiredState.COMPLETED.value
    observed_state: str = ObservedState.PENDING.value
    committed_state: str = "none"
    next_action: str = "materialize"
    owner: str = ""
    lease_epoch: int = 0
    controller_epoch: int = 0
    logical_seq: int = 0
    dependencies: list[str] = field(default_factory=list)
    produces: list[str] = field(default_factory=list)
    effects: list[str] = field(default_factory=list)
    input_fingerprint: str = ""
    config_generation: str = ""
    code_generation: str = ""
    model_generation: str = ""
    resource: ResourceEnvelope = policy_dynamic_value('dyn_0a6a2fe0648be694bbfdb93b', field(default_factory=ResourceEnvelope))
    metadata: dict[str, Any] = field(default_factory=dict)
    updated_at: float = field(default_factory=time.time)

    def validate(self) -> "WorkIR":
        if not self.work_id or not self.run_id or not self.stage:
            raise ValueError("WORK_ID_RUN_ID_STAGE_REQUIRED")
        if self.observed_state in NONTERMINAL_OBSERVED and not self.next_action:
            raise ValueError("NONTERMINAL_NEXT_ACTION_REQUIRED")
        if self.observed_state == ObservedState.RUNNING.value:
            if not self.owner:
                raise ValueError("RUNNING_OWNER_REQUIRED")
            if int(self.lease_epoch) <= 0:
                raise ValueError("RUNNING_LEASE_REQUIRED")
        if self.observed_state == ObservedState.COMPLETED.value and self.committed_state == "none":
            raise ValueError("COMPLETED_REQUIRES_COMMITTED_STATE")
        self.resource.validate()
        return self


def conservation_check(total: int, buckets: Iterable[int]) -> bool:
    values = [int(x) for x in buckets]
    if total < 0 or any(x < 0 for x in values):
        return False
    return sum(values) == int(total)


def liveness_classification(
    *,
    desired_nonterminal: bool,
    progress_delta: float,
    waiting_reason: str,
    recovery_active: bool,
    terminal: bool,
) -> str:
    if terminal:
        return "terminal"
    if not desired_nonterminal:
        return "not_required"
    if progress_delta > 0:
        return "progressing"
    if waiting_reason:
        return "justified_wait"
    if recovery_active:
        return "recovering"
    return "inconsistent"


def homeostasis_energy(
    *,
    cpu_ratio: float,
    ram_pressure: float,
    vram_pressure: float,
    queue_pressure: float,
    error_pressure: float,
) -> float:
    vals = [cpu_ratio, ram_pressure, vram_pressure, queue_pressure, error_pressure]
    if any(not math.isfinite(float(v)) for v in vals):
        raise ValueError("NON_FINITE_HOMEOSTASIS_INPUT")
    clipped = [max(0.0, min(2.0, float(v))) for v in vals]
    # Lyapunov-like proxy: zero in the healthy origin; rises quadratically with pressure.
    return sum(v * v for v in clipped)
