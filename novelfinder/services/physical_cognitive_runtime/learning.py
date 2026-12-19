from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from collections import defaultdict
import math


class ReliabilityLearner:
    """Slow Bayesian reliability update; learning proposes weights, never mutates production itself."""
    def __init__(self) -> None:
        self.alpha = defaultdict(lambda: 2.0)
        self.beta = defaultdict(lambda: 1.0)

    def observe(self, source: str, correct: bool, weight: float = 1.0) -> None:
        weight = max(0.0, min(5.0, float(weight)))
        if correct: self.alpha[source] += weight
        else: self.beta[source] += weight

    def mean(self, source: str) -> float:
        a,b = self.alpha[source], self.beta[source]
        return a/(a+b)


class DriftDetector:
    def __init__(self, alpha: float = 0.15, threshold: float = 0.1) -> None:
        self.alpha = alpha; self.threshold = policy_dynamic_value('dyn_64950bd5263fcb02e98ebe23', threshold); self.ewma: dict[str,float] = {}

    def update(self, key: str, value: float) -> dict:
        value = float(value)
        old = self.ewma.get(key, value)
        new = self.alpha*value + (1-self.alpha)*old
        self.ewma[key] = new
        return {"value": value, "ewma": new, "drift": abs(value-new) >= self.threshold}


class ContextualBandit:
    def __init__(self) -> None:
        self.counts = defaultdict(int); self.values = defaultdict(float); self.total = 0

    def update(self, action: str, reward: float) -> None:
        self.total += 1; self.counts[action] += 1
        n = self.counts[action]; old = self.values[action]
        self.values[action] = old + (float(reward)-old)/n

    def ucb(self, action: str, beta: float = 0.4) -> float:
        n = self.counts[action]
        if n == 0: return float("inf")
        return self.values[action] + beta*math.sqrt(math.log(max(2,self.total))/n)
