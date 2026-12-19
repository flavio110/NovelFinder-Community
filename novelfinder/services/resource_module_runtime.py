from __future__ import annotations

from pathlib import Path
from typing import Any
import hashlib
import json
import math


VERSION = "1.0.1-resource-module-runtime-r1.9"
MODE = "compiled_quarantine_module_semantics"

FORMULA_MODES = (
    "interaction_linear",
    "confidence_gate",
    "robust_ratio",
    "novelty_balance",
)

SELECTION_BIASES = (
    "neutral",
    "novelty",
    "reliability",
    "confidence",
)

MODULE_PROFILE_DEFAULTS: dict[str, Any] = {
    "formula_mode": "interaction_linear",
    "selection_bias": "neutral",
    "strength": 0.35,
    "verified_weight": 3.0,
    "capability_weight": 2.0,
    "reliability_weight": 2.5,
    "exploration_weight": 1.8,
    "failure_weight": 4.0,
    "recovery_weight": 2.0,
    "confidence_weight": 1.6,
    "novelty_weight": 1.4,
    "interaction_weight": 2.2,
    "robustness": 0.12,
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def normalize_module_profile(value: dict[str, Any] | None = None) -> dict[str, Any]:
    profile: dict[str, Any] = dict(MODULE_PROFILE_DEFAULTS)
    if isinstance(value, dict):
        for key in profile:
            if key in value:
                profile[key] = value[key]
    formula = str(profile.get("formula_mode") or "").strip().casefold()
    if formula not in FORMULA_MODES:
        formula = MODULE_PROFILE_DEFAULTS["formula_mode"]
    selection = str(profile.get("selection_bias") or "").strip().casefold()
    if selection not in SELECTION_BIASES:
        selection = MODULE_PROFILE_DEFAULTS["selection_bias"]
    profile["formula_mode"] = formula
    profile["selection_bias"] = selection
    numeric_bounds = {
        "strength": (0.0, 1.0),
        "verified_weight": (-8.0, 12.0),
        "capability_weight": (-8.0, 12.0),
        "reliability_weight": (-8.0, 12.0),
        "exploration_weight": (-6.0, 10.0),
        "failure_weight": (0.0, 15.0),
        "recovery_weight": (-4.0, 10.0),
        "confidence_weight": (-6.0, 10.0),
        "novelty_weight": (-6.0, 10.0),
        "interaction_weight": (-8.0, 12.0),
        "robustness": (0.01, 0.6),
    }
    for key, (low, high) in numeric_bounds.items():
        try:
            profile[key] = _clamp(float(profile.get(key)), low, high)
        except Exception:
            profile[key] = float(MODULE_PROFILE_DEFAULTS[key])
    return profile


def module_profile_fingerprint(value: dict[str, Any] | None = None) -> str:
    raw = json.dumps(normalize_module_profile(value), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def load_active_module_record(root: Path | str) -> dict[str, Any]:
    path = Path(root).resolve() / "data" / "free_resource_hunter" / "resource_module_active.json"
    if not path.is_file():
        return {
            "module_id": "baseline-r19",
            "generation": 0,
            "profile": normalize_module_profile(),
            "source_sha256": "",
            "compiled_semantics": True,
        }
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        value = {}
    if not isinstance(value, dict):
        value = {}
    return {
        "module_id": str(value.get("module_id") or "baseline-r19"),
        "generation": max(0, int(value.get("generation") or 0)),
        "profile": normalize_module_profile(value.get("profile") if isinstance(value.get("profile"), dict) else None),
        "source_sha256": str(value.get("source_sha256") or ""),
        "compiled_semantics": True,
    }


def load_active_module_profile(root: Path | str) -> dict[str, Any]:
    return dict(load_active_module_record(root)["profile"])


def apply_module_profile(
    adaptive_score: float,
    *,
    verified: float,
    capability: float,
    reliability: float,
    exploration: float,
    failure: float,
    recovery: float,
    confidence: float,
    novelty: float,
    profile: dict[str, Any] | None = None,
) -> tuple[float, float]:
    """Apply semantics shared with generated shadow modules.

    Generated Python is executed only in quarantine. Production uses this
    Stable interpreter with the promoted module profile, making activation
    cheap, deterministic and recoverable without importing mutable code into
    the Core process.
    """
    p = normalize_module_profile(profile)
    base = _clamp(adaptive_score, 0.0, 100.0)
    verified = _clamp(verified, 0.0, 1.0)
    capability = _clamp(capability, 0.0, 1.0)
    reliability = _clamp(reliability, 0.0, 1.0)
    exploration = _clamp(exploration, 0.0, 1.0)
    failure = _clamp(failure, 0.0, 1.0)
    recovery = _clamp(recovery, 0.0, 1.0)
    confidence = _clamp(confidence, 0.0, 1.0)
    novelty = _clamp(novelty, 0.0, 1.0)

    positive = (
        p["verified_weight"] * verified
        + p["capability_weight"] * capability
        + p["reliability_weight"] * (reliability - 0.5) * 2.0
        + p["exploration_weight"] * exploration
        + p["recovery_weight"] * recovery
        + p["confidence_weight"] * (confidence - 0.5) * 2.0
        + p["novelty_weight"] * novelty
    )
    negative = p["failure_weight"] * failure
    interaction = p["interaction_weight"] * verified * capability * max(0.15, confidence)

    mode = p["formula_mode"]
    if mode == "confidence_gate":
        gate = 0.35 + 0.65 * confidence
        delta = gate * (positive + interaction) - negative
    elif mode == "robust_ratio":
        k = p["robustness"]
        bounded_positive = positive / (1.0 + abs(positive) * k)
        bounded_negative = negative / (1.0 + abs(negative) * k)
        delta = bounded_positive + interaction / (1.0 + abs(interaction) * k) - bounded_negative
    elif mode == "novelty_balance":
        established = reliability * (1.0 - novelty)
        discovery = exploration * novelty
        delta = positive + interaction + p["interaction_weight"] * (discovery - 0.35 * established) - negative
    else:
        delta = positive + interaction - negative

    delta *= p["strength"]
    result = _clamp(base + delta, 0.0, 100.0)
    return result, result - base


def module_selection_bonus(item: dict[str, Any], profile: dict[str, Any] | None = None) -> float:
    p = normalize_module_profile(profile)
    mode = p["selection_bias"]
    if mode == "novelty":
        return 4.0 / (1.0 + max(0, int(item.get("use_count") or 0)))
    if mode == "reliability":
        success = max(0, int(item.get("installer_successes") or 0))
        failure = max(0, int(item.get("installer_failures") or 0))
        return 4.0 * ((success + 1.0) / (success + failure + 2.0) - 0.5)
    if mode == "confidence":
        return 4.0 * (float(item.get("decision_confidence") or 0.0) - 0.5)
    return 0.0


__all__ = [
    "VERSION",
    "MODE",
    "FORMULA_MODES",
    "SELECTION_BIASES",
    "MODULE_PROFILE_DEFAULTS",
    "normalize_module_profile",
    "module_profile_fingerprint",
    "load_active_module_record",
    "load_active_module_profile",
    "apply_module_profile",
    "module_selection_bonus",
]
