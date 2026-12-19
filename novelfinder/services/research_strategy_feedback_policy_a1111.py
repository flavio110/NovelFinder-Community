from __future__ import annotations

from math import isfinite
from typing import Any, Mapping, Sequence

VERSION = "A1.11.1"
MIN_SAMPLES = 3
MAX_EXPECTED_GAIN_PRIOR = 0.20
ADJACENT_REORDER_MARGIN = 0.01

_STOP_ACTIONS = {"STOP", "STOP_EMERGENCY_FUSE"}
_ALLOWED_ACTIONS = {"CONTINUE", "REPLAN", "STOP", "STOP_EMERGENCY_FUSE"}
_ALLOWED_REMOTE_MODES = {"REMOTE_OK", "REMOTE_DEPRIORITIZED", "LOCAL_ONLY", "PAUSE_REMOTE"}


def _number(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if isfinite(out) else None


def _integer(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _clip(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _strategy_container(learning: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if not isinstance(learning, Mapping):
        return {}
    for key in ("strategies", "strategy_stats", "stats", "strategy_outcomes"):
        value = learning.get(key)
        if isinstance(value, Mapping):
            return value
    reserved = {
        "automatic_stop_override",
        "automatic_continue_override",
        "query_budget_increase_allowed",
        "query_budget_before",
        "query_budget_after",
        "automatic_spend",
        "automatic_remote_inference",
        "prompt",
        "query",
        "response",
        "credentials",
    }
    if learning and not any(key in reserved for key in learning):
        return learning
    return {}


def _stat_value(row: Mapping[str, Any], names: Sequence[str]) -> float | None:
    for name in names:
        value = _number(row.get(name))
        if value is not None:
            return value
    return None


def normalize_learning(learning: Mapping[str, Any] | None) -> dict[str, dict[str, float | int | bool | None]]:
    """Return only aggregated, non-content strategy statistics."""
    out: dict[str, dict[str, float | int | bool | None]] = {}
    for raw_name, raw_row in _strategy_container(learning).items():
        name = str(raw_name or "").strip()
        if not name or not isinstance(raw_row, Mapping):
            continue
        samples = _integer(raw_row.get("samples", raw_row.get("count", raw_row.get("n", 0))))
        mean_gain = _stat_value(
            raw_row,
            ("mean_gain", "average_gain", "avg_gain", "mean_score_gain", "score_gain_mean", "score"),
        )
        recent_gain = _stat_value(raw_row, ("recent_gain", "latest_gain", "last_gain", "recent_score_gain"))
        confidence = _stat_value(raw_row, ("confidence", "reliability"))
        if confidence is not None:
            confidence = _clip(confidence, 0.0, 1.0)
        out[name] = {
            "samples": samples,
            "mean_gain": mean_gain,
            "recent_gain": recent_gain,
            "confidence": confidence,
            "eligible": bool(samples >= MIN_SAMPLES and mean_gain is not None),
        }
    return out


def expected_gain_prior(stat: Mapping[str, Any] | None) -> float:
    """Bound historical influence so current evidence remains authoritative."""
    if not isinstance(stat, Mapping):
        return 0.0
    samples = _integer(stat.get("samples"))
    mean_gain = _number(stat.get("mean_gain"))
    if samples < MIN_SAMPLES or mean_gain is None:
        return 0.0
    recent_gain = _number(stat.get("recent_gain"))
    if recent_gain is None:
        blended = mean_gain
    else:
        # Recent evidence can recover a formerly weak strategy without erasing history.
        blended = 0.40 * mean_gain + 0.60 * recent_gain
    confidence = _number(stat.get("confidence"))
    if confidence is None:
        confidence = min(1.0, samples / 10.0)
    confidence = _clip(confidence, 0.0, 1.0)
    return round(_clip(blended * confidence, -MAX_EXPECTED_GAIN_PRIOR, MAX_EXPECTED_GAIN_PRIOR), 8)


def _strategy_label(item: Mapping[str, Any]) -> str:
    for key in ("strategy", "strategy_family", "family", "source_kind", "source"):
        value = str(item.get(key) or "").strip()
        if value:
            return value
    return ""


def _adjacent_swap_order(items: Sequence[Mapping[str, Any]], priors: Mapping[str, float]) -> tuple[list[int], int]:
    order = list(range(len(items)))
    best_index: int | None = None
    best_delta = ADJACENT_REORDER_MARGIN
    for index in range(len(items) - 1):
        left = _strategy_label(items[index])
        right = _strategy_label(items[index + 1])
        if not left or not right:
            continue
        delta = float(priors.get(right, 0.0)) - float(priors.get(left, 0.0))
        if delta > best_delta:
            best_delta = delta
            best_index = index
    if best_index is None:
        return order, 0
    order[best_index], order[best_index + 1] = order[best_index + 1], order[best_index]
    return order, 1


def apply_strategy_feedback(
    plan_items: Sequence[Mapping[str, Any]],
    learning: Mapping[str, Any] | None,
    *,
    current_research_action: str,
    remote_mode: str,
    query_count: int,
    work_unit_width: int,
) -> dict[str, Any]:
    """Advisory feedback only: reorder next-strategy candidates, never current STOP/CONTINUE."""
    action = str(current_research_action or "").upper()
    if action not in _ALLOWED_ACTIONS:
        action = "CONTINUE"
    mode = str(remote_mode or "").upper()
    if mode not in _ALLOWED_REMOTE_MODES:
        mode = "REMOTE_OK"

    original = [dict(item) for item in plan_items]
    normalized = normalize_learning(learning)
    priors = {name: expected_gain_prior(stat) for name, stat in normalized.items()}

    order = list(range(len(original)))
    swaps = 0
    if action not in _STOP_ACTIONS:
        order, swaps = _adjacent_swap_order(original, priors)
    reordered = [original[index] for index in order]

    return {
        "version": VERSION,
        "research_action": action,
        "remote_mode": mode,
        "reordered_plan": reordered,
        "order": order,
        "adjacent_swaps": swaps,
        "max_adjacent_swaps": 1,
        "strategy_priors": priors,
        "eligible_strategy_count": sum(1 for stat in normalized.values() if bool(stat.get("eligible"))),
        "query_count_observed": _integer(query_count),
        "query_count_used_for_normal_stop": False,
        "work_unit_width_before": _integer(work_unit_width),
        "work_unit_width_after": _integer(work_unit_width),
        "work_unit_width_changed": False,
        "historical_stop_override_authoritative": False,
        "legacy_query_budget_markers_authoritative": False,
        "provider_hard_stop_bypass_authorized": False,
        "automatic_paid_spend_authorized": False,
        "current_evidence_authoritative": True,
        "learning_authority": "NEXT_STRATEGY_ORDER_AND_EXPECTED_GAIN_PRIOR_ONLY",
    }


def self_test() -> dict[str, bool]:
    plan = [
        {"strategy": "generic_web", "query": "alpha"},
        {"strategy": "official_source", "query": "beta"},
        {"strategy": "community", "query": "gamma"},
    ]
    learning = {
        "strategies": {
            "generic_web": {"samples": 8, "mean_gain": 0.02},
            "official_source": {"samples": 8, "mean_gain": 0.60},
            "community": {"samples": 2, "mean_gain": 0.95},
        },
        "automatic_stop_override": True,
        "query_budget_increase_allowed": False,
    }
    a = apply_strategy_feedback(
        plan,
        learning,
        current_research_action="CONTINUE",
        remote_mode="LOCAL_ONLY",
        query_count=1,
        work_unit_width=48,
    )
    b = apply_strategy_feedback(
        plan,
        learning,
        current_research_action="CONTINUE",
        remote_mode="LOCAL_ONLY",
        query_count=1_000_000,
        work_unit_width=48,
    )
    stopped = apply_strategy_feedback(
        plan,
        learning,
        current_research_action="STOP",
        remote_mode="REMOTE_OK",
        query_count=99,
        work_unit_width=48,
    )
    insufficient = apply_strategy_feedback(
        plan[:2],
        {"strategies": {"official_source": {"samples": 2, "mean_gain": 1.0}}},
        current_research_action="CONTINUE",
        remote_mode="REMOTE_OK",
        query_count=10,
        work_unit_width=48,
    )
    reversal = expected_gain_prior({"samples": 10, "mean_gain": -0.20, "recent_gain": 0.50, "confidence": 1.0})
    checks = {
        "reorder": a["order"] == [1, 0, 2] and a["adjacent_swaps"] == 1,
        "query_count_invariant": a["order"] == b["order"] and a["research_action"] == b["research_action"],
        "stop_preserved": stopped["research_action"] == "STOP" and stopped["order"] == [0, 1, 2],
        "remote_mode_preserved": a["remote_mode"] == "LOCAL_ONLY",
        "insufficient_samples_neutral": insufficient["order"] == [0, 1],
        "reversal_recovery": reversal > 0.0,
        "budget_unchanged": a["work_unit_width_before"] == a["work_unit_width_after"] == 48,
        "no_historical_stop_authority": a["historical_stop_override_authoritative"] is False,
        "no_paid_spend": a["automatic_paid_spend_authorized"] is False,
    }
    if not all(checks.values()):
        raise RuntimeError("A1111_POLICY_SELFTEST_FAILED:" + repr(checks))
    return checks
