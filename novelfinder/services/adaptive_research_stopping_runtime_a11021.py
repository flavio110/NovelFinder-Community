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
from typing import Any

from novelfinder.services.search_quality import search_quality_sufficient

VERSION = "A1.10.2.1-candidate"
DEFAULT_EMERGENCY_WATCHDOG_STEPS = 10000
_ALLOWED_EVIDENCE_KEYS = policy_site_value('legacy.novelfinder.services.adaptive_research_stopping_runtime_a11021._ALLOWED_EVIDENCE_KEYS.L13', 'site_134d9c6a3bf9cc7cfd7e92c7')
_ALLOWED_RESOURCE_KEYS = policy_site_value('legacy.novelfinder.services.adaptive_research_stopping_runtime_a11021._ALLOWED_RESOURCE_KEYS.L18', 'site_a7f46b198ddcac51b8722629')


def _root() -> Path:
    return derive_project_root()


def _diag() -> Path:
    return _root() / "data" / "diagnostics"


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _load_policy() -> Any:
    path = Path(__file__).with_name("adaptive_research_stopping_policy_a1101.py")
    spec = importlib.util.spec_from_file_location("adaptive_research_stopping_policy_a1101_runtime_copy", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("A11021_POLICY_IMPORT_SPEC_FAILED")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _safe_scalar(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:160]
    return None


def _merge_allowed(target: dict[str, Any], source: Any) -> None:
    if not isinstance(source, dict):
        return
    for key in _ALLOWED_EVIDENCE_KEYS:
        if key in source and target.get(key) is None:
            target[key] = _safe_scalar(source.get(key))


def live_evidence(research: dict[str, Any] | None) -> dict[str, Any]:
    row = dict(research or {})
    out: dict[str, Any] = {key: _safe_scalar(row.get(key)) for key in _ALLOWED_EVIDENCE_KEYS}
    # Live, in-scope summaries are authoritative when embedded in the current research packet.
    for nested_key in (
        "r36_evidence_reasoning", "evidence_reasoning", "adaptive_evidence",
        "r38_observation", "research_observation", "information_gain",
    ):
        _merge_allowed(out, row.get(nested_key))
    try:
        out["quality_sufficient_after"] = bool(search_quality_sufficient(row))
    except Exception:
        out["quality_sufficient_after"] = bool(out.get("quality_sufficient_after"))
    return out


def historical_hints() -> dict[str, Any]:
    # File-backed R3.6/R3.8 summaries are non-authoritative hints only. They may
    # explain/replan, but cannot STOP an unrelated current research packet.
    result: dict[str, Any] = {"authoritative_for_stop": False}
    p36 = _diag() / "resource_autonomous_evidence_r36_last_assessment.json"
    p38 = _diag() / "resource_research_observation_r38_last_event.json"
    if p36.is_file():
        d = _load_json(p36)
        result["r36"] = {key: _safe_scalar(d.get(key)) for key in _ALLOWED_EVIDENCE_KEYS if key in d}
    if p38.is_file():
        d = _load_json(p38)
        result["r38"] = {key: _safe_scalar(d.get(key)) for key in _ALLOWED_EVIDENCE_KEYS if key in d}
    return result


def _classification_defaults(provider: str) -> dict[str, Any]:
    report = _load_json(_diag() / "novelfinder_groq_real_telemetry_router_consumption_validation_a19601.json")
    candidate = (((report.get("consumption") or {}).get("healthy_router_candidate")) or {})
    if isinstance(candidate, dict) and str(candidate.get("provider") or "").casefold() == provider.casefold():
        return {
            "qualified_zero_cost": candidate.get("qualified_zero_cost"),
            "verified_free": candidate.get("verified_free"),
            "metered": candidate.get("metered"),
            "estimated_cost": candidate.get("estimated_cost"),
        }
    return {}


def resource_rows() -> list[dict[str, Any]]:
    # Deterministic/local reasoning remains available independently from remote quota.
    rows: list[dict[str, Any]] = [{
        "provider": "novelfinder_local_reasoning",
        "local": True,
        "credential_ready": True,
        "qualified_zero_cost": True,
        "verified_free": True,
        "metered": False,
        "estimated_cost": 0.0,
    }]
    telemetry = _load_json(_diag() / "resource_runtime_quota_telemetry_a1941.json")
    providers = policy_dynamic_value('dyn_82eb1da277e90e3a96d0cc40', telemetry.get("providers") if isinstance(telemetry, dict) else None)
    if isinstance(providers, dict):
        for value in providers.values():
            if not isinstance(value, dict):
                continue
            provider = policy_dynamic_value('dyn_a464cbb1703b2338515adbf5', str(value.get("provider") or "").strip())
            if not provider:
                continue
            item: dict[str, Any] = {key: value.get(key) for key in _ALLOWED_RESOURCE_KEYS if key in value}
            item.update({k: v for k, v in _classification_defaults(provider).items() if item.get(k) is None})
            # Credential state is deliberately unknown unless a direct current source says otherwise.
            item.setdefault("credential_ready", None)
            item.setdefault("local", False)
            rows.append(item)
    return rows


def _watchdog(compatibility_max_rounds: int | None = None) -> int:
    try:
        compatibility = max(0, int(compatibility_max_rounds or 0))
    except Exception:
        compatibility = 0
    return max(DEFAULT_EMERGENCY_WATCHDOG_STEPS, compatibility)


def pipeline_decision(
    research: dict[str, Any] | None,
    *,
    query_count: int,
    loop_steps: int,
    resources: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    policy = policy_dynamic_value('dyn_11202cab4a85deea03d307f1', _load_policy())
    decision = policy.decide(
        live_evidence(research),
        resource_rows() if resources is None else resources,
        query_count=int(query_count),
        loop_steps=int(loop_steps),
        emergency_watchdog_steps=DEFAULT_EMERGENCY_WATCHDOG_STEPS,
    )
    decision["historical_hints"] = historical_hints()
    decision["historical_hints_authoritative_for_stop"] = False
    decision["raw_text_persisted"] = False
    return decision


def pipeline_should_continue(
    research: dict[str, Any] | None,
    *,
    query_count: int,
    loop_steps: int,
    resources: list[dict[str, Any]] | None = None,
) -> bool:
    action = str(pipeline_decision(
        research, query_count=query_count, loop_steps=loop_steps, resources=resources
    ).get("research_action") or "REPLAN")
    return action in {"CONTINUE", "REPLAN"}


def work_unit_budget(query_budget: int) -> int:
    # Existing query_budget becomes only a bounded wave/work-unit width.
    try:
        return max(1, int(query_budget))
    except Exception:
        return 1


def accumulation_limit(*, query_budget: int, current_count: int, incoming_count: int) -> int:
    # Permit cross-wave accumulation beyond the old global cap while keeping each wave bounded.
    return max(work_unit_budget(query_budget), max(0, int(current_count)) + max(0, int(incoming_count)))


def autonomous_round_decision(
    research: dict[str, Any] | None,
    *,
    round_number: int,
    compatibility_max_rounds: int | None = None,
    resources: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    policy = policy_dynamic_value('dyn_019c017b0a5a9148c6e39037', _load_policy())
    decision = policy.decide(
        live_evidence(research),
        resource_rows() if resources is None else resources,
        query_count=None,
        loop_steps=max(0, int(round_number)),
        emergency_watchdog_steps=_watchdog(compatibility_max_rounds),
    )
    decision["compatibility_max_rounds"] = compatibility_max_rounds
    decision["max_rounds_role"] = "EMERGENCY_WATCHDOG_COMPATIBILITY_ONLY"
    decision["historical_hints"] = historical_hints()
    decision["historical_hints_authoritative_for_stop"] = False
    return decision


def remote_planner_allowed(client: Any, remote_mode: str | None) -> bool:
    mode = str(remote_mode or "REMOTE_OK").upper()
    if mode in {"LOCAL_ONLY", "PAUSE_REMOTE"}:
        # Do not risk a remote fallback through a mixed client. Caller falls back to
        # the deterministic local planner; local reasoning itself remains available.
        return False
    if mode == "REMOTE_DEPRIORITIZED":
        return bool(getattr(client, "prefer_local", False) or getattr(client, "ollama_enabled", False))
    return True


def selftest() -> dict[str, str]:
    local = {"provider": "local", "local": True, "credential_ready": True}
    groq = {
        "provider": "groq", "local": False, "credential_ready": True,
        "qualified_zero_cost": True, "verified_free": True,
        "quota_limit": 1000, "quota_remaining": 999, "reset_period_seconds": 86.4,
    }
    positive = {
        "assessment": "insufficient", "missing_evidence_count": 1,
        "next_query_count": 2, "score_gain": 1.0, "evidence_gain_class": "positive",
    }
    # search_quality_sufficient is allowed to augment live evidence; explicit unresolved
    # evidence in this fixture must still lead to CONTINUE under the A1.10.1 policy.
    q1 = pipeline_decision(positive, query_count=1, loop_steps=3, resources=[local, groq])
    qn = pipeline_decision(positive, query_count=1_000_000, loop_steps=3, resources=[local, groq])
    assert q1["research_action"] == "CONTINUE" and qn["research_action"] == "CONTINUE"
    assert q1["query_count_used_for_normal_stop"] is False
    assert pipeline_should_continue(positive, query_count=480, loop_steps=9, resources=[local, groq])
    assert work_unit_budget(48) == 48
    assert accumulation_limit(query_budget=48, current_count=48, incoming_count=12) == 60

    limited = policy_dynamic_value('dyn_7924d832de136a334ef121ba', dict(groq))
    limited.update({"rate_limited": True, "retry_after_seconds": 60})
    local_only = pipeline_decision(positive, query_count=48, loop_steps=3, resources=[local, limited])
    assert local_only["research_action"] == "CONTINUE"
    assert local_only["remote_mode"] == "LOCAL_ONLY"
    assert remote_planner_allowed(object(), "LOCAL_ONLY") is False

    unknown = dict(groq)
    unknown.update({"quota_limit": None, "quota_remaining": None, "reset_period_seconds": None})
    neutral = pipeline_decision(positive, query_count=48, loop_steps=3, resources=[local, unknown])
    assert neutral["remote_mode"] == "REMOTE_OK"

    r4 = autonomous_round_decision(positive, round_number=4, compatibility_max_rounds=3, resources=[local, groq])
    r100 = autonomous_round_decision(positive, round_number=100, compatibility_max_rounds=3, resources=[local, groq])
    r10000 = autonomous_round_decision(positive, round_number=10000, compatibility_max_rounds=3, resources=[local, groq])
    assert r4["research_action"] == "CONTINUE"
    assert r100["research_action"] == "CONTINUE"
    assert r10000["research_action"] == "STOP_EMERGENCY_FUSE"
    assert r4["max_rounds_role"] == "EMERGENCY_WATCHDOG_COMPATIBILITY_ONLY"

    assert q1["automatic_paid_spend_authorized"] is False
    assert q1["historical_hints_authoritative_for_stop"] is False
    return {
        "QUERY_COUNT_INVARIANCE": "PASS",
        "OLD_BUDGET_EXCEEDED_CONTINUES": "PASS",
        "WORK_UNIT_BUDGET_ONLY": "PASS",
        "ACCUMULATION_CAN_GROW": "PASS",
        "MAX_ROUNDS_DEMOTED": "PASS",
        "EMERGENCY_WATCHDOG": "PASS",
        "REMOTE_HARD_STOP_LOCAL_REASONING": "PASS",
        "UNKNOWN_QUOTA_NEUTRAL": "PASS",
        "PAID_SPEND_NOT_AUTHORIZED": "PASS",
        "HISTORICAL_STOP_NONAUTHORITATIVE": "PASS",
    }
