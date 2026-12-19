from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Mapping
import hashlib
import json
import math
import time

VERSION = "A1.13.13A.10.8"


class WorkState(str, Enum):
    REQUIRED = "required"
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_DEPENDENCY = "waiting_dependency"
    WAITING_RESOURCE = "waiting_resource"
    RECOVERING = "recovering"
    COMMITTED = "committed"
    TERMINAL_FAILED = "terminal_failed"
    CANCELED = "canceled"


NONTERMINAL = {
    WorkState.REQUIRED,
    WorkState.PENDING,
    WorkState.QUEUED,
    WorkState.RUNNING,
    WorkState.WAITING_DEPENDENCY,
    WorkState.WAITING_RESOURCE,
    WorkState.RECOVERING,
}
TERMINAL = {WorkState.COMMITTED, WorkState.TERMINAL_FAILED, WorkState.CANCELED}


class FailureClass(str, Enum):
    RESOURCE = "resource"
    TRANSPORT = "transport"
    DEPENDENCY = "dependency"
    DATA = "data"
    SEMANTIC = "semantic"
    CONTROL = "control"
    UNKNOWN = "unknown"


class Effect(str, Enum):
    PURE = "pure"
    READ_DISK = "read_disk"
    WRITE_DISK = "write_disk"
    NETWORK = "network"
    GPU = "gpu"
    SPAWN_PROCESS = "spawn_process"
    PAID_EXTERNAL = "paid_external"
    DESTRUCTIVE = "destructive"


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str

    def __post_init__(self) -> None:
        if not math.isfinite(float(self.value)):
            raise ValueError("quantity must be finite")
        if not self.unit:
            raise ValueError("quantity unit required")


@dataclass
class ResourceVector:
    cpu_fraction: float = 0.0
    ram_mib: float = 0.0
    vram_mib: float = 0.0
    disk_mib_s: float = 0.0
    network_mib_s: float = 0.0
    gpu_fraction: float = 0.0
    cost_usd: float = 0.0

    def validate(self) -> None:
        vals = asdict(self)
        for key, value in vals.items():
            if not math.isfinite(float(value)) or float(value) < 0:
                raise ValueError(f"invalid resource value {key}={value}")
        if self.cpu_fraction > 1.0 or self.gpu_fraction > 1.0:
            raise ValueError("fractional utilization must be within [0,1]")


@dataclass
class ProgressVector:
    completed_units: int = 0
    produced_units: int = 0
    checkpoint_seq: int = 0
    heartbeat_seq: int = 0
    output_bytes: int = 0
    cpu_seconds: float = 0.0
    gpu_busy_seconds: float = 0.0
    information_gain: float = 0.0
    sampled_at_monotonic: float = field(default_factory=time.monotonic)

    def delta(self, old: "ProgressVector") -> "ProgressVector":
        return ProgressVector(
            completed_units=max(0, self.completed_units - old.completed_units),
            produced_units=max(0, self.produced_units - old.produced_units),
            checkpoint_seq=max(0, self.checkpoint_seq - old.checkpoint_seq),
            heartbeat_seq=max(0, self.heartbeat_seq - old.heartbeat_seq),
            output_bytes=max(0, self.output_bytes - old.output_bytes),
            cpu_seconds=max(0.0, self.cpu_seconds - old.cpu_seconds),
            gpu_busy_seconds=max(0.0, self.gpu_busy_seconds - old.gpu_busy_seconds),
            information_gain=max(0.0, self.information_gain - old.information_gain),
            sampled_at_monotonic=self.sampled_at_monotonic,
        )

    def causal_score(self) -> float:
        # Heartbeat by itself is deliberately weak; committed/produced artifacts dominate.
        return (
            8.0 * self.completed_units
            + 4.0 * self.produced_units
            + 5.0 * self.checkpoint_seq
            + min(self.output_bytes / (1024 * 1024), 10.0)
            + min(self.cpu_seconds / 5.0, 2.0)
            + min(self.gpu_busy_seconds / 5.0, 2.0)
            + 3.0 * self.information_gain
            + 0.05 * self.heartbeat_seq
        )


@dataclass
class WorkUnit:
    work_id: str
    goal_id: str
    project_id: str
    stage: str
    operation: str
    input_fingerprint: str
    desired_state: str = "committed"
    observed_state: WorkState = WorkState.PENDING
    committed_state: str = "none"
    owner: str = ""
    lease_epoch: int = 0
    controller_epoch: int = 0
    next_action: str = "queue"
    reason: str = ""
    effects: tuple[str, ...] = ()
    total_units: int = 1
    accounted_units: int = 0
    progress_metric: str = "committed_units"
    priority: float = 0.5
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        if not self.work_id or not self.goal_id or not self.project_id or not self.operation:
            raise ValueError("work identity fields required")
        if self.total_units < 0 or self.accounted_units < 0:
            raise ValueError("work counts cannot be negative")
        if self.accounted_units > self.total_units:
            raise ValueError("accounted units cannot exceed total units")
        if self.observed_state in NONTERMINAL and not self.next_action:
            raise ValueError("nonterminal work requires next_action")
        if self.observed_state == WorkState.RUNNING and (not self.owner or self.lease_epoch <= 0):
            raise ValueError("running work requires owner and positive lease_epoch")
        if not math.isfinite(self.priority):
            raise ValueError("priority must be finite")

    def as_json(self) -> str:
        data = asdict(self)
        data["observed_state"] = self.observed_state.value
        return json.dumps(data, ensure_ascii=True, sort_keys=True)


@dataclass
class Goal:
    goal_id: str
    project_id: str
    description: str
    desired_facts: tuple[str, ...]
    hard_constraints: Mapping[str, Any] = field(default_factory=dict)
    preferences: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class Fact:
    key: str
    value: Any
    confidence: float = 1.0
    provenance: str = ""
    observed_at: float = field(default_factory=time.time)

    def validate(self) -> None:
        if not 0 <= self.confidence <= 1:
            raise ValueError("fact confidence outside [0,1]")


@dataclass
class Incident:
    incident_id: str
    project_id: str
    work_id: str
    failure_class: FailureClass
    fingerprint: str
    status: str = "open"
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    resolved_at: float | None = None
    resolved_by: str = ""
    superseded_by: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)


def stable_hash(parts: Mapping[str, Any] | list[Any] | tuple[Any, ...] | str) -> str:
    if isinstance(parts, str):
        payload = parts
    else:
        payload = json.dumps(parts, sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def classify_failure(text: str) -> FailureClass:
    value = (text or "").lower()
    if any(k in value for k in ("resourceguardpause", "vram", "ram pressure", "out of memory", "resource")):
        return FailureClass.RESOURCE
    if any(k in value for k in ("noaudioreceived", "timeout", "connection", "http", "transport")):
        return FailureClass.TRANSPORT
    if any(k in value for k in ("abi", "undefined symbol", "missing module", "modulenotfound", "dependency", "dll")):
        return FailureClass.DEPENDENCY
    if any(k in value for k in ("corrupt", "invalid encoding", "decode")):
        return FailureClass.DATA
    if any(k in value for k in ("wrong language", "quality", "semantic")):
        return FailureClass.SEMANTIC
    if any(k in value for k in ("stale lease", "lost work", "duplicate work", "fencing", "split brain")):
        return FailureClass.CONTROL
    return FailureClass.UNKNOWN
