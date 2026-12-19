from __future__ import annotations
import math
from collections import defaultdict
from .models import Observation, Belief


def _logit(p: float) -> float:
    p = min(1 - 1e-6, max(1e-6, float(p)))
    return math.log(p / (1 - p))


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, x))))


class BeliefEngine:
    """Evidence fusion with correlation-aware discount and explicit unknown mass."""
    def __init__(self) -> None:
        self.sensor_reliability: dict[str, float] = defaultdict(lambda: 0.75)
        self.correlation_discount: dict[str, float] = defaultdict(lambda: 1.0)

    def set_sensor_reliability(self, source: str, value: float) -> None:
        self.sensor_reliability[str(source)] = min(0.999, max(0.001, float(value)))

    def set_correlation_discount(self, group: str, value: float) -> None:
        self.correlation_discount[str(group)] = min(1.0, max(0.05, float(value)))

    def infer(self, entity_type: str, entity_id: str, observations: list[Observation], candidates: list[str]) -> Belief:
        if not candidates:
            candidates = ["unknown"]
        scores = {c: 0.0 for c in candidates}
        seen_group_counts: dict[str, int] = defaultdict(int)
        evidence_ids: list[str] = []
        for obs in observations:
            evidence_ids.append(obs.observation_id)
            group = obs.correlation_group or f"source:{obs.source}"
            seen_group_counts[group] += 1
            repeat_discount = 1.0 / math.sqrt(seen_group_counts[group])
            reliability = self.sensor_reliability[obs.source]
            group_discount = self.correlation_discount[group]
            weight = max(0.0, obs.confidence) * reliability * group_discount * repeat_discount
            probs = obs.payload.get("hypotheses") or {}
            for c in candidates:
                p = float(probs.get(c, 1.0 / max(1, len(candidates))))
                scores[c] += weight * _logit(p)
        raw = {c: math.exp(max(-40, min(40, s))) for c, s in scores.items()}
        total = sum(raw.values()) or 1.0
        posterior = {c: v / total for c, v in raw.items()}
        top = max(posterior.values()) if posterior else 0.0
        epistemic = max(0.0, min(1.0, 1.0 - top))
        b = Belief(entity_type=entity_type, entity_id=entity_id, hypotheses=posterior,
                   evidence_ids=evidence_ids, epistemic_uncertainty=epistemic)
        b.normalize()
        return b
