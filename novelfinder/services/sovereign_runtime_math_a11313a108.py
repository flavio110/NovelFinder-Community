from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import dataclass
import math
from typing import Iterable

from .sovereign_runtime_models_a11313a108 import ProgressVector, ResourceVector


@dataclass
class QueueDynamics:
    arrival_rate: float
    service_rate: float
    queue_length: float

    @property
    def dq_dt(self) -> float:
        return self.arrival_rate - self.service_rate

    def little_wait(self) -> float:
        if self.arrival_rate <= 0:
            return 0.0
        return max(0.0, self.queue_length / self.arrival_rate)


def lyapunov_energy(*, queue_norm: float, cpu_pressure: float, ram_pressure: float, vram_pressure: float,
                    failure_rate: float, stall_probability: float) -> float:
    vals = [queue_norm, cpu_pressure, ram_pressure, vram_pressure, failure_rate, stall_probability]
    if any(not math.isfinite(v) for v in vals):
        raise ValueError("non-finite Lyapunov inputs")
    weights = [1.0, 0.8, 1.0, 1.3, 1.2, 1.5]
    return sum(w * max(0.0, v) ** 2 for w, v in zip(weights, vals))


def physical_progress(new: ProgressVector, old: ProgressVector) -> tuple[float, bool]:
    delta = new.delta(old)
    score = delta.causal_score()
    # Heartbeat-only movement should not count as material physical progress.
    material = any([
        delta.completed_units > 0,
        delta.produced_units > 0,
        delta.checkpoint_seq > 0,
        delta.output_bytes > 0,
        delta.information_gain > 1e-9,
        delta.cpu_seconds > 0.5,
        delta.gpu_busy_seconds > 0.5,
    ])
    return score, material


def work_conservation(required: int, buckets: dict[str, int]) -> dict[str, int | bool]:
    if required < 0 or any(v < 0 for v in buckets.values()):
        raise ValueError("negative work count")
    accounted = sum(buckets.values())
    return {
        "required": required,
        "accounted": accounted,
        "lost": max(0, required - accounted),
        "duplicate": max(0, accounted - required),
        "ok": accounted == required,
    }


def resource_pressure(snapshot: ResourceVector, *, ram_capacity_mib: float = 2.0, vram_capacity_mib: float = 2.0) -> dict[str, float]:
    snapshot.validate()
    ram = 0.0 if ram_capacity_mib <= 1.0 else min(1.5, snapshot.ram_mib / ram_capacity_mib)
    vram = 0.0 if vram_capacity_mib <= 1.0 else min(1.5, snapshot.vram_mib / vram_capacity_mib)
    return {
        "cpu": snapshot.cpu_fraction,
        "gpu": snapshot.gpu_fraction,
        "ram": ram,
        "vram": vram,
    }


def expected_utility(*, progress_gain: float, seconds: float, cost_usd: float, failure_probability: float,
                     quality: float, resource_risk: float, switching_cost: float,
                     weights: dict[str, float] | None = None) -> float:
    values = [progress_gain, seconds, cost_usd, failure_probability, quality, resource_risk, switching_cost]
    if any(not math.isfinite(v) for v in values):
        raise ValueError("non-finite utility input")
    if not 0 <= failure_probability <= 1 or not 0 <= quality <= 1:
        raise ValueError("probability/quality outside [0,1]")
    w = {"progress": 4.0, "time": 0.02, "cost": 8.0, "failure": 3.0, "quality": 2.0, "resource": 2.0, "switch": 1.0}
    if weights:
        w.update(weights)
    return (
        w["progress"] * progress_gain
        - w["time"] * max(0.0, seconds)
        - w["cost"] * max(0.0, cost_usd)
        - w["failure"] * failure_probability
        + w["quality"] * quality
        - w["resource"] * max(0.0, resource_risk)
        - w["switch"] * max(0.0, switching_cost)
    )


def expected_value_of_information(*, utility_after_test: Iterable[float], probabilities: Iterable[float],
                                  utility_without_test: float, test_cost: float) -> float:
    u = list(utility_after_test)
    p = list(probabilities)
    if len(u) != len(p) or not u:
        raise ValueError("EVI arrays must have same non-zero length")
    if any(not math.isfinite(x) for x in u + p + [utility_without_test, test_cost]):
        raise ValueError("non-finite EVI input")
    total_p = sum(p)
    if total_p <= 0:
        raise ValueError("probability mass must be positive")
    norm = [x / total_p for x in p]
    return sum(pi * ui for pi, ui in zip(norm, u)) - utility_without_test - max(0.0, test_cost)


def beta_success_probability(successes: float, failures: float, prior_a: float = 1.0, prior_b: float = 1.0) -> float:
    if min(successes, failures, prior_a, prior_b) < 0:
        raise ValueError("beta counts cannot be negative")
    denom = prior_a + prior_b + successes + failures
    return (prior_a + successes) / denom if denom else 0.5
