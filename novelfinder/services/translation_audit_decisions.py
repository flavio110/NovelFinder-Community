"""Binary, fail-closed machine decisions for semantic translation audits.

An uncertain or invalid model result is a rejection that enters automatic repair.
This helper never authorizes production promotion or dubbing.
"""
from __future__ import annotations

from typing import Any


def _context_text(value: Any) -> str:
    if isinstance(value, list):
        return " ".join(
            str(item.get("translation_pt") or item.get("text") or "")
            for item in value
            if isinstance(item, dict)
        ).strip()
    return str(value or "").strip()


def decide_translation_audit_row(
    row: dict[str, Any],
    *,
    target_language: str = "pt-BR",
    duration: float | None = None,
) -> dict[str, Any]:
    """Return accepted/rejected; REVIEW, invalid output, or blockers always reject."""
    from novelfinder.services.subtitle_quality import (
        has_blocking_quality_issue,
        translation_quality_issues,
    )
    from novelfinder.services.translation_review_signals import review_signals

    source = str(row.get("source_zh") or row.get("text") or "").strip()
    candidate = str(
        row.get("translation_before") or row.get("translation_pt") or ""
    ).strip()
    raw_decision = str(row.get("decision") or "NO_DECISION").strip().upper()
    context_before = _context_text(row.get("context_before"))
    context_after = _context_text(row.get("context_after"))
    issues: list[str] = []
    if source and candidate:
        issues.extend(review_signals(
            source,
            candidate,
            target_language=target_language,
            context_before=context_before,
            context_after=context_after,
        ))
        issues.extend(translation_quality_issues(
            source,
            candidate,
            target_language=target_language,
            duration=duration,
            context_before=context_before,
            context_after=context_after,
        ))
    else:
        issues.append("source_or_candidate_missing")
    issues = list(dict.fromkeys(str(issue) for issue in issues if str(issue)))
    model_failed = bool(row.get("qwen_failure")) or bool(
        row.get("human_adjudication_required")
    )
    accepted = (
        raw_decision == "OK"
        and not model_failed
        and bool(source)
        and bool(candidate)
        and not has_blocking_quality_issue(issues)
    )
    if accepted:
        reason = "all_machine_audit_gates_passed"
    elif model_failed:
        reason = "semantic_audit_unavailable"
    elif raw_decision != "OK":
        reason = "semantic_audit_" + raw_decision.lower()
    else:
        reason = "deterministic_quality_blocker"
    return {
        "machine_decision": "accepted" if accepted else "rejected",
        "automatic_repair_required": not accepted,
        "human_review_required": False,
        "audit_decision": raw_decision,
        "decision_reason": reason,
        "quality_issues": issues,
    }
