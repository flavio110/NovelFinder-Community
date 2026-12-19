from __future__ import annotations

from typing import Any
import hashlib
import json
import math


VERSION = "1.0.1-resource-strategy-engine-r1.8"
MODE = "structural_strategy_topology"

STRUCTURE_OPTIONS: dict[str, tuple[str, ...]] = {
    "aggregator": (
        "additive",
        "robust_tanh",
        "confidence_blend",
    ),
    "exploration_curve": (
        "inverse_sqrt",
        "inverse_linear",
        "log_uncertainty",
    ),
    "failure_decay": (
        "exponential",
        "hyperbolic",
        "fast_recovery",
    ),
    "reliability_model": (
        "beta_mean",
        "conservative_beta",
        "recent_success_bias",
    ),
    "evidence_mode": (
        "additive",
        "confidence_scaled",
        "verified_anchor",
    ),
    "confidence_mode": (
        "linear",
        "saturating",
        "conservative",
    ),
    "selection_mode": (
        "diverse",
        "score_top",
        "exploration_mix",
    ),
}

STRUCTURE_DEFAULTS: dict[str, str] = {
    "aggregator": "additive",
    "exploration_curve": "inverse_sqrt",
    "failure_decay": "exponential",
    "reliability_model": "beta_mean",
    "evidence_mode": "additive",
    "confidence_mode": "linear",
    "selection_mode": "diverse",
}


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def normalize_strategy(value: dict[str, Any] | None = None) -> dict[str, str]:
    strategy = dict(STRUCTURE_DEFAULTS)
    if isinstance(value, dict):
        for key, options in STRUCTURE_OPTIONS.items():
            candidate = str(value.get(key) or "").strip().casefold()
            if candidate in options:
                strategy[key] = candidate
    return strategy


def strategy_fingerprint(value: dict[str, Any] | None = None) -> str:
    raw = json.dumps(normalize_strategy(value), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def exploration_component(
    scale: float,
    use_count: int,
    exploration_weight: float,
    strategy: dict[str, Any] | None,
) -> float:
    selected = normalize_strategy(strategy)["exploration_curve"]
    scale = max(0.0, float(scale)) * clamp(exploration_weight, 0.0, 2.0)
    uses = max(0, int(use_count))
    if selected == "inverse_linear":
        return scale / (1.0 + 0.28 * uses)
    if selected == "log_uncertainty":
        return scale / (1.0 + 0.75 * math.log1p(uses))
    return scale / (1.0 + math.sqrt(uses))


def failure_decay_factor(
    age_hours: float,
    half_life_hours: float,
    strategy: dict[str, Any] | None,
) -> float:
    selected = normalize_strategy(strategy)["failure_decay"]
    age = max(0.0, float(age_hours))
    half = max(1.0, float(half_life_hours))
    if selected == "hyperbolic":
        return 1.0 / (1.0 + age / half)
    if selected == "fast_recovery":
        return 0.5 ** (age / max(1.0, half * 0.62))
    return 0.5 ** (age / half)


def installer_reliability(
    successes: int,
    failures: int,
    strategy: dict[str, Any] | None,
) -> float:
    selected = normalize_strategy(strategy)["reliability_model"]
    successes = max(0, int(successes))
    failures = max(0, int(failures))
    total = successes + failures
    if selected == "conservative_beta":
        return (successes + 1.0) / (total + 3.0)
    if selected == "recent_success_bias":
        base = (successes + 1.0) / (total + 2.0)
        if total <= 0:
            return 0.5
        evidence = 1.0 - math.exp(-total / 4.0)
        return clamp(0.5 + (base - 0.5) * (0.65 + 0.35 * evidence), 0.0, 1.0)
    return (successes + 1.0) / (total + 2.0)


def evidence_adjustments(
    components: dict[str, float],
    verification: str,
    capability_confidence: float,
    capability_verified_ratio: float,
    strategy: dict[str, Any] | None,
) -> dict[str, float]:
    selected = normalize_strategy(strategy)["evidence_mode"]
    output = dict(components)
    if selected == "confidence_scaled":
        confidence = clamp(0.25 + 0.45 * capability_confidence + 0.30 * capability_verified_ratio, 0.25, 1.0)
        for key in (
            "capability_confidence",
            "capability_verified",
            "known_free_model",
            "commercial_evidence",
            "api_available",
        ):
            if key in output:
                output[key] = float(output[key]) * confidence
    elif selected == "verified_anchor":
        if verification == "verified":
            output["verified_anchor"] = 2.0 + 2.0 * capability_verified_ratio
        elif "evidence_gap" in output:
            output["evidence_gap"] = float(output["evidence_gap"]) * 1.18
    return output


def decision_confidence(
    evidence_points: float,
    strategy: dict[str, Any] | None,
) -> float:
    selected = normalize_strategy(strategy)["confidence_mode"]
    points = max(0.0, float(evidence_points))
    if selected == "saturating":
        return clamp(0.30 + 0.68 * (1.0 - math.exp(-points / 2.2)), 0.30, 0.96)
    if selected == "conservative":
        return clamp(0.28 + 0.12 * points, 0.28, 0.88)
    return clamp(0.35 + 0.14 * points, 0.35, 0.95)


def aggregate_score(
    base: float,
    components: dict[str, float],
    confidence: float,
    strategy: dict[str, Any] | None,
) -> float:
    selected = normalize_strategy(strategy)["aggregator"]
    base = clamp(base, 0.0, 100.0)
    adjustment = sum(float(value) for key, value in components.items() if key != "base")
    if selected == "robust_tanh":
        return clamp(base + 32.0 * math.tanh(adjustment / 32.0), 0.0, 100.0)
    if selected == "confidence_blend":
        trust = clamp(confidence, 0.25, 0.98)
        return clamp(base + adjustment * (0.55 + 0.45 * trust), 0.0, 100.0)
    return clamp(base + adjustment, 0.0, 100.0)


def strategy_distance(a: dict[str, Any] | None, b: dict[str, Any] | None) -> float:
    left = normalize_strategy(a)
    right = normalize_strategy(b)
    changed = sum(1 for key in STRUCTURE_OPTIONS if left[key] != right[key])
    return changed / max(1, len(STRUCTURE_OPTIONS))


__all__ = [
    "VERSION",
    "MODE",
    "STRUCTURE_OPTIONS",
    "STRUCTURE_DEFAULTS",
    "normalize_strategy",
    "strategy_fingerprint",
    "exploration_component",
    "failure_decay_factor",
    "installer_reliability",
    "evidence_adjustments",
    "decision_confidence",
    "aggregate_score",
    "strategy_distance",
]
