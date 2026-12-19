from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import asdict, dataclass
from typing import Any
from pathlib import Path
import json

from novelfinder.services.neural_runtime import neural_capability_registry
from novelfinder.services.safe_io import atomic_write_json


DIMENSIONAL_ADAPTABILITY_VERSION = "1.0.0-hf2"


def score(*, benefit: float, cost: float, risk: float) -> float:
    return round(max(0.0, min(1.0, float(benefit) - float(cost) * 0.35 - float(risk) * 0.45)), 4)


def neural_capabilities() -> dict[str, Any]:
    return neural_capability_registry()


@dataclass(frozen=True)
class CapabilityDecision:
    capability: str
    enabled: bool
    priority: str
    reason: str
    requires_gpu: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AdaptiveCapabilityRouter:
    def __init__(self, profile: str = "balanced", memory_path: Path | str | None = None) -> None:
        self.profile = str(profile or "balanced").casefold()
        self.memory_path = Path(memory_path) if memory_path else None

    def learn(self, capability: str, *, success: bool, quality: float) -> None:
        if self.memory_path is None:
            return
        try:
            payload = json.loads(self.memory_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            payload = {"version": DIMENSIONAL_ADAPTABILITY_VERSION, "outcomes": {}}
        outcomes = payload.setdefault("outcomes", {}).setdefault(str(capability), {"success": 0, "failure": 0, "quality_sum": 0.0})
        outcomes["success" if success else "failure"] += 1
        outcomes["quality_sum"] += max(0.0, min(1.0, float(quality)))
        atomic_write_json(self.memory_path, payload)

    def resolve(self, capability: str, default: bool = False) -> bool:
        if self.memory_path is None or not self.memory_path.is_file():
            return bool(default)
        try:
            outcomes = json.loads(self.memory_path.read_text(encoding="utf-8")).get("outcomes", {}).get(capability, {})
        except (OSError, ValueError, TypeError):
            return bool(default)
        return int(outcomes.get("success") or 0) >= int(outcomes.get("failure") or 0)

    def decide(self, capability: str, *, benefit: float, cost: float, risk: float, requires_gpu: bool = True) -> CapabilityDecision:
        registry = neural_capability_registry()
        enabled = score(benefit=benefit, cost=cost, risk=risk) >= 0.5
        if requires_gpu and not registry["heavy_ready"]:
            enabled = False
        return CapabilityDecision(capability, enabled, "normal", "adaptive benefit/cost/risk decision", requires_gpu)

    def plan(
        self,
        *,
        identity_uncertainty: float = 0.0,
        overlap_probability: float = 0.0,
        gpu_free_mb: int | None = None,
    ) -> list[CapabilityDecision]:
        uncertainty = max(0.0, min(1.0, float(identity_uncertainty or 0.0)))
        overlap = max(0.0, min(1.0, float(overlap_probability or 0.0)))
        gpu_ready = policy_dynamic_value('dyn_0c337e3d140a87e498ba43ca', int(gpu_free_mb or 0) >= 1800)
        return [
            CapabilityDecision(
                "persistent_voice_identity",
                True,
                "high" if uncertainty >= 0.35 else "normal",
                "reuse approved character voices before selecting a new voice",
            ),
            CapabilityDecision(
                "overlap_review",
                overlap >= 0.18,
                "high" if overlap >= 0.35 else "normal",
                "review only scenes with meaningful simultaneous speech",
            ),
            CapabilityDecision(
                "optional_neural_refinement",
                self.profile == "quality" and gpu_ready and uncertainty >= 0.45,
                "low",
                "heavy refinement runs only with enough free GPU memory",
                requires_gpu=True,
            ),
        ]
