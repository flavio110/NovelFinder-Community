from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from typing import Any

VERSION = "A1.10.1-candidate"
DEFAULT_EMERGENCY_WATCHDOG_STEPS = 10000
DEFAULT_REMOTE_PRESSURE_REMAINING_RATIO = 0.05

SUFFICIENT_ASSESSMENTS = {"sufficient", "complete", "resolved", "enough"}
INSUFFICIENT_ASSESSMENTS = {"insufficient", "partial", "conflicted", "missing", "incomplete"}
POSITIVE_GAIN_CLASSES = {"positive", "improved", "new_evidence", "useful", "high", "medium", "gaining"}
FLAT_GAIN_CLASSES = {"flat", "none", "no_gain", "stalled", "quality_sufficient"}
CONTINUE_ACTIONS = {"continue", "search", "research", "more_evidence", "replan"}
STOP_ACTIONS = {"stop", "finish", "complete", "sufficient"}


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().casefold() in {"1", "true", "yes", "sim", "on", "active"}


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except Exception:
        return None


def _text(value: Any) -> str:
    return str(value or "").strip().casefold()


def evidence_summary(evidence: dict[str, Any] | None) -> dict[str, Any]:
    row = dict(evidence or {})
    assessment = _text(row.get("assessment"))
    recommended = _text(row.get("recommended_action"))
    conflicts = max(0, _int(row.get("conflict_count"), 0))
    missing = max(0, _int(row.get("missing_evidence_count"), 0))
    next_queries = max(0, _int(row.get("next_query_count"), 0))
    score_gain = _float(row.get("score_gain"))
    gain_class = _text(row.get("evidence_gain_class"))
    quality_sufficient = _bool(row.get("quality_sufficient_after"))
    deterministic_can_continue = _bool(row.get("deterministic_can_continue"))
    unresolved = conflicts > 0 or missing > 0 or assessment in INSUFFICIENT_ASSESSMENTS
    sufficient = assessment in SUFFICIENT_ASSESSMENTS or (
        quality_sufficient and conflicts == 0 and missing == 0
    ) or (
        recommended in STOP_ACTIONS and conflicts == 0 and missing == 0 and next_queries == 0
    )
    positive_gain = bool(
        (score_gain is not None and score_gain > 0.0)
        or gain_class in POSITIVE_GAIN_CLASSES
        or next_queries > 0
    )
    flat_gain = bool(
        (score_gain is not None and score_gain <= 0.0)
        and (not gain_class or gain_class in FLAT_GAIN_CLASSES)
    )
    return {
        "assessment": assessment or None,
        "recommended_action": recommended or None,
        "confidence": _float(row.get("confidence")),
        "conflict_count": conflicts,
        "missing_evidence_count": missing,
        "next_query_count": next_queries,
        "score_gain": score_gain,
        "evidence_gain_class": gain_class or None,
        "quality_sufficient_after": quality_sufficient,
        "deterministic_can_continue": deterministic_can_continue,
        "unresolved_evidence": unresolved,
        "evidence_sufficient": sufficient,
        "expected_information_gain_positive": positive_gain,
        "information_gain_flat": flat_gain,
    }


def _resource_hard_stop(row: dict[str, Any]) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if _bool(row.get("blocked")):
        reasons.append("blocked")
    if _bool(row.get("revoked")):
        reasons.append("revoked")
    if _bool(row.get("rate_limited")):
        reasons.append("rate_limited")
    if _bool(row.get("quota_exhausted")):
        reasons.append("quota_exhausted")
    retry = policy_dynamic_value('dyn_40be275a59d2d931b6cdf567', _float(row.get("retry_after_seconds")))
    if retry is not None and retry > policy_site_value('legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.retry.L100', 'site_34acce5ece63be13f567b50e'):
        reasons.append("retry_window")
    if row.get("credential_ready") is False:
        reasons.append("credential_unavailable")
    return bool(reasons), reasons


def resource_summary(
    resources: list[dict[str, Any]] | None,
    remote_pressure_remaining_ratio: float = DEFAULT_REMOTE_PRESSURE_REMAINING_RATIO,
) -> dict[str, Any]:
    rows = [dict(x) for x in (resources or []) if isinstance(x, dict)]
    local_healthy: list[str] = []
    remote_auto_healthy: list[dict[str, Any]] = policy_site_value('legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.remote_auto_healthy.L113', 'site_5af6aa8f4c5a49cd35cfcec7')
    remote_paused: list[dict[str, Any]] = []
    paid_or_unknown_cost_blocked: list[str] = policy_site_value('legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.paid_or_unknown_cost_blocked.L115', 'site_7160d8e51c8d1c47ed8cd0c0')

    for row in rows:
        provider = policy_dynamic_value('dyn_61d852e3a73a5c553015ee59', str(row.get("provider") or row.get("provider_id") or "unknown"))
        hard_stop, reasons = _resource_hard_stop(row)
        is_local = _bool(row.get("local"))
        if hard_stop:
            remote_paused.append({"provider": provider, "reasons": reasons, "local": is_local})
            continue
        if is_local:
            local_healthy.append(provider)
            continue

        qualified_zero = _bool(row.get("qualified_zero_cost")) or _bool(row.get("verified_free"))
        estimated_cost = _float(row.get("estimated_cost"))
        metered = _bool(row.get("metered"))
        paid = policy_dynamic_value('dyn_38af6fb012c4b1daba010a4d', (estimated_cost is not None and estimated_cost > 0.0) or (metered and not qualified_zero))
        if paid or not qualified_zero:
            paid_or_unknown_cost_blocked.append(provider)
            continue

        limit_value = policy_dynamic_value('dyn_f709fee33256ba37e533d9a3', _float(row.get("quota_limit")))
        remaining_value = _float(row.get("quota_remaining"))
        remaining_ratio = None
        if limit_value is not None and limit_value > policy_site_value('legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.limit_value.L139', 'site_be1d092d61a9d2e7ed191210') and remaining_value is not None:
            remaining_ratio = max(0.0, min(1.0, remaining_value / limit_value))
        remote_auto_healthy.append({
            "provider": provider,
            "remaining_ratio": remaining_ratio,
            "quota_limit": limit_value,
            "quota_remaining": remaining_value,
            "reset_period_seconds": _float(row.get("reset_period_seconds")),
        })

    if remote_auto_healthy:
        known = [x["remaining_ratio"] for x in remote_auto_healthy if x["remaining_ratio"] is not None]
        if known and max(known) <= float(remote_pressure_remaining_ratio):
            remote_mode = "REMOTE_DEPRIORITIZED"
        else:
            remote_mode = "REMOTE_OK"
    elif local_healthy:
        remote_mode = "LOCAL_ONLY"
    else:
        remote_mode = "PAUSE_REMOTE"

    return {
        "remote_mode": remote_mode,
        "healthy_local_providers": local_healthy,
        "healthy_automatic_zero_cost_remote": remote_auto_healthy,
        "hard_stopped_resources": remote_paused,
        "paid_or_unqualified_remote_excluded": paid_or_unknown_cost_blocked,
        "automatic_paid_spend_authorized": False,
        "unknown_quota_is_hard_stop": False,
    }


def decide(
    evidence: dict[str, Any] | None,
    resources: list[dict[str, Any]] | None = None,
    *,
    query_count: int | None = None,
    loop_steps: int = 0,
    emergency_watchdog_steps: int = DEFAULT_EMERGENCY_WATCHDOG_STEPS,
    remote_pressure_remaining_ratio: float = DEFAULT_REMOTE_PRESSURE_REMAINING_RATIO,
) -> dict[str, Any]:
    ev = evidence_summary(evidence)
    rs = resource_summary(resources, remote_pressure_remaining_ratio)
    emergency = int(loop_steps) >= max(1, int(emergency_watchdog_steps))
    reasons: list[str] = []

    if emergency:
        action = "STOP_EMERGENCY_FUSE"
        reasons.append("emergency_watchdog")
    elif ev["evidence_sufficient"]:
        action = "STOP"
        reasons.append("evidence_sufficient")
    elif ev["unresolved_evidence"] and ev["expected_information_gain_positive"]:
        action = "CONTINUE"
        reasons.append("unresolved_evidence_with_positive_expected_gain")
    elif ev["unresolved_evidence"]:
        action = "REPLAN"
        reasons.append("unresolved_evidence_without_positive_expected_gain")
    elif ev["expected_information_gain_positive"]:
        action = "CONTINUE"
        reasons.append("positive_expected_information_gain")
    elif ev["recommended_action"] in STOP_ACTIONS:
        action = "STOP"
        reasons.append("evidence_engine_recommended_stop")
    else:
        action = "REPLAN"
        reasons.append("insufficient_basis_for_normal_stop")

    return {
        "version": VERSION,
        "research_action": action,
        "remote_mode": rs["remote_mode"],
        "normal_stop": action == "STOP",
        "emergency_fuse_triggered": emergency,
        "query_count_observed": query_count,
        "query_count_used_for_normal_stop": False,
        "automatic_paid_spend_authorized": False,
        "reasons": reasons,
        "evidence": ev,
        "resources": rs,
    }


def selftest() -> dict[str, str]:
    local = {"provider": "ollama", "local": True, "credential_ready": True}
    groq = {
        "provider": "groq", "local": False, "credential_ready": True,
        "qualified_zero_cost": True, "verified_free": True,
        "quota_limit": 1000, "quota_remaining": 999, "reset_period_seconds": 86.4,
    }
    sufficient = decide({
        "assessment": "sufficient", "confidence": 1.0, "conflict_count": 0,
        "missing_evidence_count": 0, "next_query_count": 0,
    }, [local, groq], query_count=2)
    assert sufficient["research_action"] == "STOP"

    cont = decide({
        "assessment": "insufficient", "conflict_count": 1, "missing_evidence_count": 1,
        "next_query_count": 3, "score_gain": 2.0, "evidence_gain_class": "positive",
    }, [local, groq], query_count=48)
    assert cont["research_action"] == "CONTINUE"

    replan = decide({
        "assessment": "insufficient", "missing_evidence_count": 1,
        "next_query_count": 0, "score_gain": 0.0, "evidence_gain_class": "flat",
    }, [local, groq], query_count=9999)
    assert replan["research_action"] == "REPLAN"

    limited = policy_dynamic_value('dyn_e8071927cf433af4d215dd83', dict(groq))
    limited.update({"rate_limited": True, "retry_after_seconds": 60})
    local_only = decide(cont["evidence"], [local, limited])
    assert local_only["remote_mode"] == "LOCAL_ONLY"
    assert local_only["research_action"] in {"CONTINUE", "REPLAN"}

    unknown = dict(groq)
    unknown.update({"quota_limit": None, "quota_remaining": None, "reset_period_seconds": None})
    unknown_result = decide(cont["evidence"], [local, unknown])
    assert unknown_result["remote_mode"] == "REMOTE_OK"

    paid = policy_site_value('legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.paid.L258', 'site_eeefaaf95c0741c753eafec5')
    paid_result = policy_dynamic_value('dyn_82a2b3640c786b1161ea4f60', decide(cont["evidence"], [local, paid]))
    assert paid_result["automatic_paid_spend_authorized"] is policy_site_value('legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.paid_result.L260', 'site_ea9407bf3e066ee781c332f2')
    assert paid_result["remote_mode"] == policy_site_value('legacy.novelfinder.services.adaptive_research_stopping_policy_a1101.paid_result.L261', 'site_8b23af4e6cca050b99d9b26e')

    low = dict(groq)
    low.update({"quota_remaining": 1})
    pressure = decide(cont["evidence"], [local, low])
    assert pressure["remote_mode"] == "REMOTE_DEPRIORITIZED"

    q1 = decide(cont["evidence"], [local, groq], query_count=1, loop_steps=10)
    q2 = decide(cont["evidence"], [local, groq], query_count=1000000, loop_steps=10)
    assert q1["research_action"] == q2["research_action"]
    assert q1["remote_mode"] == q2["remote_mode"]
    assert q1["query_count_used_for_normal_stop"] is False

    emergency = decide(cont["evidence"], [local, groq], loop_steps=10000, emergency_watchdog_steps=10000)
    assert emergency["research_action"] == "STOP_EMERGENCY_FUSE"

    return {
        "SUFFICIENT_STOP": "PASS",
        "POSITIVE_GAIN_CONTINUE": "PASS",
        "FLAT_UNRESOLVED_REPLAN": "PASS",
        "REMOTE_HARD_STOP_LOCAL_CONTINUES": "PASS",
        "UNKNOWN_QUOTA_NEUTRAL": "PASS",
        "PAID_SPEND_NOT_AUTHORIZED": "PASS",
        "RESOURCE_PRESSURE_DEPRIORITIZES": "PASS",
        "QUERY_COUNT_INVARIANCE": "PASS",
        "EMERGENCY_WATCHDOG_ONLY": "PASS",
    }
