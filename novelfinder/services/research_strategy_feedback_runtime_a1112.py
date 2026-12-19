from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import importlib.util
import json
import os
from pathlib import Path
from typing import Any, Mapping

VERSION = "A1.11.2-candidate"
R37_VERSION = "3.7"
R38_VERSION = "3.8"
MAX_LEDGER_EVENTS_FOR_RECENCY = 200


def _root() -> Path:
    return derive_project_root()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _load_policy() -> Any:
    path = Path(__file__).with_name("research_strategy_feedback_policy_a1111.py")
    spec = importlib.util.spec_from_file_location("research_strategy_feedback_policy_a1111_runtime_copy", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("A1112_POLICY_IMPORT_SPEC_FAILED")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _integer(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _recent_gain_by_label(root: Path | None = None) -> dict[str, float]:
    base = root or _root()
    ledger = _read_json(base / "data" / "learning" / "resource_research_observation_ledger_r38.json")
    events = ledger.get("events") if isinstance(ledger, dict) else None
    if not isinstance(events, list):
        return {}
    out: dict[str, float] = {}
    for event in reversed(events[-MAX_LEDGER_EVENTS_FOR_RECENCY:]):
        if not isinstance(event, Mapping):
            continue
        gain = _number(event.get("score_gain"))
        profile = event.get("strategy_profile")
        if gain is None or not isinstance(profile, Mapping):
            continue
        for raw_label in profile:
            label = str(raw_label or "").strip()
            if label and label not in out:
                out[label] = gain
    return out


def adapt_r37_learning(learning: Mapping[str, Any] | None, *, root: Path | None = None) -> dict[str, Any]:
    """Translate the real R3.7 aggregate schema into the bounded A1.11.1 policy schema."""
    source = learning if isinstance(learning, Mapping) else {}
    rows = source.get("strategies") if isinstance(source.get("strategies"), Mapping) else {}
    recent = _recent_gain_by_label(root)
    strategies: dict[str, dict[str, Any]] = {}
    for raw_label, raw_stat in rows.items():
        label = str(raw_label or "").strip()
        if not label or not isinstance(raw_stat, Mapping):
            continue
        samples = _integer(raw_stat.get("samples"))
        total_gain = _number(raw_stat.get("total_score_gain"))
        mean_gain = None if samples <= 0 or total_gain is None else total_gain / samples
        confidence = min(1.0, samples / 10.0) if samples > 0 else 0.0
        strategies[label] = {
            "samples": samples,
            "mean_gain": mean_gain,
            "recent_gain": recent.get(label),
            "confidence": confidence,
        }
    return {
        "strategies": strategies,
        "source_version": str(source.get("version") or ""),
        "legacy_query_budget_markers_authoritative": False,
        "historical_stop_override_authoritative": False,
    }


def _strategy_labels_for_item(item: Any) -> list[str]:
    try:
        from novelfinder.services.resource_research_strategy_learning_r37 import _strategy_labels
        labels = _strategy_labels(item)
    except Exception:
        labels = []
    return [str(label).strip() for label in labels if str(label or "").strip() and str(label) != "unsafe_or_invalid"]


def _select_policy_label(item: Any, adapted: Mapping[str, Any], policy: Any) -> str:
    strategies = adapted.get("strategies") if isinstance(adapted.get("strategies"), Mapping) else {}
    ranked: list[tuple[int, float, float, str]] = []
    for label in _strategy_labels_for_item(item):
        stat = strategies.get(label)
        if not isinstance(stat, Mapping):
            continue
        samples = _integer(stat.get("samples"))
        prior = float(policy.expected_gain_prior(stat))
        ranked.append((samples, abs(prior), prior, label))
    if not ranked:
        return ""
    ranked.sort(reverse=True)
    return ranked[0][3]


def _current_action(base: Mapping[str, Any]) -> str:
    for key in ("research_action", "current_research_action", "a11021_research_action"):
        value = str(base.get(key) or "").strip().upper()
        if value in {"CONTINUE", "REPLAN", "STOP", "STOP_EMERGENCY_FUSE"}:
            return value
    return "CONTINUE"


def _remote_mode(base: Mapping[str, Any]) -> str:
    value = str(base.get("remote_mode") or base.get("a11021_remote_mode") or "REMOTE_OK").strip().upper()
    if value not in {"REMOTE_OK", "REMOTE_DEPRIORITIZED", "LOCAL_ONLY", "PAUSE_REMOTE"}:
        return "REMOTE_OK"
    return value


def reorder_plan_with_feedback(base: dict[str, Any], learning: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Use R3.7/R3.8 aggregate outcomes only as a bounded next-strategy advisory."""
    if not isinstance(base, dict):
        return base
    items = base.get("queries")
    if not isinstance(items, list) or len(items) < 2:
        return base

    try:
        from novelfinder.services.resource_research_strategy_learning_r37 import _load_learning
        source_learning = learning if isinstance(learning, Mapping) else _load_learning()
    except Exception:
        source_learning = learning if isinstance(learning, Mapping) else {}

    policy = policy_dynamic_value('dyn_3be3b710bf8ed7c71f7ac67e', _load_policy())
    adapted = adapt_r37_learning(source_learning)
    policy_items: list[dict[str, Any]] = []
    selected_labels: list[str] = []
    for item in items:
        label = _select_policy_label(item, adapted, policy)
        selected_labels.append(label)
        policy_items.append({"strategy": label} if label else {})

    action = _current_action(base)
    decision = policy.apply_strategy_feedback(
        policy_items,
        adapted,
        current_research_action=action,
        remote_mode=_remote_mode(base),
        query_count=len(items),
        work_unit_width=len(items),
    )
    order = decision.get("order")
    if not isinstance(order, list) or sorted(order) != list(range(len(items))):
        order = list(range(len(items)))
    reordered = [items[index] for index in order]

    out = dict(base)
    out["queries"] = reordered
    swaps = int(decision.get("adjacent_swaps") or 0)
    if swaps:
        old_planner = str(base.get("planner") or "").strip()
        out["planner"] = "a1112_strategy_feedback+" + (old_planner or "existing")
    out["a1112_strategy_feedback"] = {
        "version": VERSION,
        "used": bool(swaps),
        "adjacent_swaps": swaps,
        "max_adjacent_swaps": 1,
        "selected_strategy_labels": selected_labels[:40],
        "strategy_priors": dict(decision.get("strategy_priors") or {}),
        "eligible_strategy_count": int(decision.get("eligible_strategy_count") or 0),
        "current_evidence_authoritative": True,
        "historical_stop_override_authoritative": False,
        "legacy_query_budget_markers_authoritative": False,
        "query_count_used_for_normal_stop": False,
        "query_content_preserved": True,
        "raw_query_text_persisted": False,
        "prompt_text_persisted": False,
        "response_text_persisted": False,
        "credentials_persisted": False,
        "provider_hard_stop_bypass_authorized": False,
        "automatic_paid_spend_authorized": False,
    }
    return out


def self_test() -> dict[str, bool]:
    policy = policy_dynamic_value('dyn_567102f891e249018ea76edb', _load_policy())
    raw = {
        "version": "3.7",
        "strategies": {
            "origin:generic_web": {"samples": 8, "total_score_gain": 0.16},
            "origin:official_source": {"samples": 8, "total_score_gain": 4.8},
            "origin:community": {"samples": 2, "total_score_gain": 20.0},
        },
        "policy": {
            "automatic_stop_override": False,
            "query_budget_increase_allowed": False,
        },
    }
    adapted = adapt_r37_learning(raw, root=Path("__a1112_missing_root__"))
    official = adapted["strategies"]["origin:official_source"]
    checks = {
        "real_r37_schema": round(float(official["mean_gain"] or 0.0), 6) == 0.6,
        "min_samples": policy.expected_gain_prior(adapted["strategies"]["origin:community"]) == 0.0,
        "bounded_prior": abs(policy.expected_gain_prior(official)) <= 0.20,
        "legacy_budget_no_authority": adapted["legacy_query_budget_markers_authoritative"] is False,
        "historical_stop_no_authority": adapted["historical_stop_override_authoritative"] is False,
    }
    if not all(checks.values()):
        raise RuntimeError("A1112_RUNTIME_ADAPTER_SELFTEST_FAILED:" + repr(checks))
    return checks
