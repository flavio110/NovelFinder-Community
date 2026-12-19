from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from dataclasses import dataclass
from .models import ActionCandidate, RuntimeDecision


@dataclass(slots=True)
class UtilityWeights:
    quality: float = 2.0
    information: float = 1.5
    time: float = 0.004
    money: float = 6.0
    energy: float = 0.02
    failure: float = 2.5
    switching: float = 0.8
    reversibility: float = 1.2
    privacy: float = 2.0


class DecisionEngine:
    def __init__(self, weights: UtilityWeights | None = None) -> None:
        self.w = weights or UtilityWeights()

    def score(self, a: ActionCandidate) -> float:
        w = self.w
        return (w.quality*a.expected_quality_gain + w.information*a.expected_information_gain
                - w.time*a.expected_seconds - w.money*a.expected_cost_usd
                - w.energy*a.expected_energy_wh - w.failure*a.failure_probability
                - w.switching*a.switching_cost - w.reversibility*a.reversibility_cost
                - w.privacy*a.privacy_risk)

    def choose(self, actions: list[ActionCandidate]) -> RuntimeDecision:
        if not actions: raise ValueError("no action candidates")
        ranked = sorted(((self.score(a), a) for a in actions), key=lambda x: x[0], reverse=True)
        score, best = ranked[0]
        return RuntimeDecision(selected_action=best.action, score=score,
                               reason=f"maximum expected utility among {len(actions)} candidates",
                               alternatives=[{"action": a.action, "score": s, "provider": a.provider} for s,a in ranked])
