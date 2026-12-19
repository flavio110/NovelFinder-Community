from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any
import time
import uuid


class ConfidenceState(str, Enum):
    FULL = "full"
    REDUCED = "reduced"
    MINIMAL = "minimal"
    UNOBSERVABLE = "unobservable"


class WorkState(str, Enum):
    NEW = "new"
    OBSERVING = "observing"
    PARTIALLY_RESOLVED = "partially_resolved"
    RESOLVED = "resolved"
    STALLED = "stalled"
    RECOVERING = "recovering"
    REROUTED = "rerouted"
    FAILED = "failed"


@dataclass(slots=True)
class Observation:
    kind: str
    source: str
    start_s: float
    end_s: float
    payload: dict[str, Any]
    confidence: float = 0.5
    observed_at: float = field(default_factory=time.time)
    observation_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    correlation_group: str = ""
    model_version: str = ""

    def validate(self) -> None:
        if self.start_s < 0 or self.end_s < self.start_s:
            raise ValueError("invalid observation time range")
        if not 0.0 <= float(self.confidence) <= 1.0:
            raise ValueError("confidence outside [0,1]")


@dataclass(slots=True)
class Belief:
    entity_type: str
    entity_id: str
    hypotheses: dict[str, float]
    state: ConfidenceState = ConfidenceState.MINIMAL
    evidence_ids: list[str] = field(default_factory=list)
    updated_at: float = field(default_factory=time.time)
    epistemic_uncertainty: float = 1.0
    aleatoric_uncertainty: float = 0.0
    calibration_version: str = "v1"

    def normalize(self) -> None:
        clean = {str(k): max(0.0, float(v)) for k, v in self.hypotheses.items()}
        total = sum(clean.values())
        if total <= 0:
            clean = {"unknown": 1.0}
            total = 1.0
        self.hypotheses = {k: v / total for k, v in clean.items()}
        top = max(self.hypotheses.values())
        if top >= 0.97:
            self.state = ConfidenceState.FULL
        elif top >= 0.80:
            self.state = ConfidenceState.REDUCED
        elif top >= 0.55:
            self.state = ConfidenceState.MINIMAL
        else:
            self.state = ConfidenceState.UNOBSERVABLE


@dataclass(slots=True)
class ResourceSnapshot:
    cpu_percent: float = 0.0
    ram_free_mb: float = 0.0
    gpu_util_percent: float = 0.0
    gpu_temp_c: float | None = None
    vram_free_mb: float = 0.0
    vram_total_mb: float = 0.0
    io_pressure: float = 0.0
    network_available: bool = False
    measured_at: float = field(default_factory=time.time)


@dataclass(slots=True)
class ActionCandidate:
    action: str
    expected_quality_gain: float
    expected_information_gain: float
    expected_seconds: float
    expected_cost_usd: float = 0.0
    expected_energy_wh: float = 0.0
    failure_probability: float = 0.0
    switching_cost: float = 0.0
    reversibility_cost: float = 0.0
    privacy_risk: float = 0.0
    provider: str = "unknown"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RuntimeDecision:
    selected_action: str
    score: float
    reason: str
    alternatives: list[dict[str, Any]]
    decided_at: float = field(default_factory=time.time)


@dataclass(slots=True)
class Lease:
    resource: str
    owner: str
    generation: int
    lease_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    acquired_at: float = field(default_factory=time.time)
    heartbeat_at: float = field(default_factory=time.time)
    expires_at: float = 0.0
    active: bool = True


@dataclass(slots=True)
class ProvenanceRecord:
    node_id: str
    node_type: str
    parents: list[str]
    payload_hash: str
    created_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ArtifactRecord:
    artifact_id: str
    path: str
    state: str
    content_hash: str
    generation: int
    provenance_node: str
    created_at: float = field(default_factory=time.time)


@dataclass(slots=True)
class WorldState:
    schema_version: str = "A1.13.13A.10.6-v1"
    generation: int = 1
    work_state: WorkState = WorkState.NEW
    observations: dict[str, Observation] = field(default_factory=dict)
    beliefs: dict[str, Belief] = field(default_factory=dict)
    artifacts: dict[str, ArtifactRecord] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        def enc(v: Any) -> Any:
            if isinstance(v, Enum):
                return v.value
            if hasattr(v, "__dataclass_fields__"):
                return {k: enc(x) for k, x in asdict(v).items()}
            if isinstance(v, dict):
                return {k: enc(x) for k, x in v.items()}
            if isinstance(v, list):
                return [enc(x) for x in v]
            return v
        return enc(self)
