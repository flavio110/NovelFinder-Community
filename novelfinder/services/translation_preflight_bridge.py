"""Read-only bridge from existing NovelFinder analyzers into NPPE.

No approval, source-proof issuance, DB writes, provider calls or retries.
Analyzer issues are hints, not verified errors. Callers supply actual source proof
and official policy; the bridge NEVER upgrades them.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from novelfinder.services.translation_preflight_forecast import forecast_segment


def _codes_to_risk(*, source_codes: list[str], review_codes: list[str],
                   quality_codes: list[str]) -> dict[str, float]:
    observed: dict[str, float] = {}
    def put(key: str, value: float) -> None:
        observed[key] = max(observed.get(key, 0.0), value)
    for code in source_codes:
        if code == "approximate_money_fragment_timing":
            put("source_money_fragment_risk", 0.95)
        else:
            put("source_structure_risk", 0.75)
    for code in review_codes + quality_codes:
        lower = code.casefold()
        if "number" in lower or "numeric" in lower or "numer" in lower or "financeir" in lower or "monet" in lower or "moeda" in lower:
            put("number_risk", 0.9)
        if "negation" in lower or "negacao" in lower or "negação" in lower:
            put("negation_risk", 0.9)
        if "parentesco" in lower or "nome" in lower or "identidade" in lower:
            put("entity_risk", 0.7)
        if "origem" in lower or "source" in lower or "asr" in lower:
            # Existing text validator gives a hypothesis, never independent ASR/OCR proof.
            put("source_review_hint", 0.8)
        if "han_text_remaining" in lower or "provável trecho não traduzido" in lower:
            put("untranslated_target_risk", 0.95)
        if not observed or ("fidelidade" in lower or "repeti" in lower or "expandid" in lower):
            put("quality_warning_risk", 0.6)
    return observed


def evaluate_existing_signals(
    *, segment: dict[str, Any], phase: str, target_language: str,
    source_proof_verified: bool | None = None,
    official_max_cps: float | None = None,
    expected_target_chars_p90: int | None = None,
    hard_gate_failures: tuple[str, ...] = (),
    source_sha256: str | None = None,
    policy_version: str | None = None,
    context_before: str = "", context_after: str = "",
) -> dict[str, Any]:
    """Discover existing *advisory* issues on a supplied segment.

    No live-file access. For pretranslate, review only source, never invent an
    empty target translation. If an analyzer raises, fail closed: propagate
    the exception, never quietly set an empty risk.
    """
    from novelfinder.services.translation_source_recovery import source_anomaly_reasons
    from novelfinder.services.translation_review_signals import (
        contextual_source_review_signals, review_signals,
    )
    from novelfinder.services.subtitle_quality import translation_quality_issues
    if not isinstance(segment, dict):
        raise ValueError("SEGMENT_MAPPING_REQUIRED")
    if not isinstance(target_language, str) or not target_language.strip():
        raise ValueError("TARGET_LANGUAGE_REQUIRED")
    for value in (context_before, context_after):
        if not isinstance(value, str):
            raise ValueError("INVALID_CONTEXT")
    source_text = str(segment.get("text") or segment.get("source_text") or "")
    target_text = segment.get("translated_text")
    if target_text is not None and not isinstance(target_text, str):
        raise ValueError("INVALID_TARGET")
    source = {
        "id": segment.get("id"),
        "start": segment.get("start"),
        "end": segment.get("end"),
        "text": source_text,
    }
    if source["start"] is not None and source["end"] is not None:
        start, end = float(source["start"]), float(source["end"])
    else:
        start, end = None, None
    if (start is None) != (end is None):
        raise ValueError("INCOMPLETE_TIME_PAIR")
    if phase == "predubbing" and target_text is None:
        # Explicitly empty candidate is a deterministic pending condition.
        target_text = ""

    source_codes = source_anomaly_reasons(source)
    evaluate_target = phase == "predubbing" and bool(target_text and target_text.strip())
    review_codes = (
        review_signals(
            source_text, target_text, target_language=target_language,
            context_before=context_before, context_after=context_after,
        )
        if evaluate_target else
        contextual_source_review_signals(
            source_text, context_before=context_before,
            context_after=context_after,
        )
    )
    quality_codes = (
        translation_quality_issues(
            source_text, target_text, target_language=target_language,
            context_before=context_before, context_after=context_after,
        )
        if evaluate_target else []
    )
    signals = _codes_to_risk(
        source_codes=source_codes,
        review_codes=review_codes,
        quality_codes=quality_codes,
    )
    forecast = forecast_segment(
        segment_id=segment.get("id"), phase=phase, source_text=source_text,
        target_text=target_text if phase == "predubbing" else None,
        start_s=start, end_s=end,
        expected_target_chars_p90=expected_target_chars_p90,
        official_max_cps=official_max_cps,
        source_proof_verified=source_proof_verified,
        hard_gate_failures=hard_gate_failures,
        observed_signals=signals,
        source_sha256=source_sha256, policy_version=policy_version,
    )
    # Summary contains codes only; do not return private source/target content.
    forecast["advisory_issue_codes"] = {
        "source": tuple(sorted(set(source_codes))),
        "translation": tuple(sorted(set(review_codes))),
        "quality": tuple(sorted(set(quality_codes))),
    }
    forecast["language"] = target_language
    forecast["provenance"] = "existing_local_advisory_validators"
    return forecast


def evaluate_shadow_batch(
    segments: list[dict[str, Any]], *, phase: str, target_language: str,
    source_proof_by_id: dict[int, bool | None] | None = None,
    official_max_cps: float | None = None,
    source_sha256: str | None = None,
    policy_version: str | None = None,
) -> dict[str, Any]:
    """In-memory shadow result, no writes and no automatic authorizations.

    The caller must furnish current approved proof/official threshold.
    Missing proof remains unknown. A partial batch is never counted complete.
    """
    if not isinstance(segments, list) or not segments:
        raise ValueError("NONEMPTY_SEGMENTS_REQUIRED")
    source_proof_by_id = source_proof_by_id or {}
    if not isinstance(source_proof_by_id, dict):
        raise ValueError("INVALID_PROOFS")
    ids = [s.get("id") for s in segments if isinstance(s, dict)]
    if len(ids) != len(segments) or any(type(i) is not int for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("SEGMENT_IDS_INVALID")
    if set(source_proof_by_id) - set(ids):
        raise ValueError("EXTRANEOUS_PROOF_ID")
    forecasts = []
    for s in segments:
        forecasts.append(evaluate_existing_signals(
            segment=s, phase=phase, target_language=target_language,
            source_proof_verified=source_proof_by_id.get(s["id"]),
            official_max_cps=official_max_cps,
            source_sha256=source_sha256, policy_version=policy_version,
        ))
    held = sum(bool(v["holds"]) for v in forecasts)
    flagged = sum(bool(v["findings"]) for v in forecasts)
    return {
        "protocol": "nppe-shadow-batch-v1", "segments_input": len(segments),
        "segments_processed": len(forecasts), "segment_ids_preserved": ids,
        "held_count": held, "flagged_count": flagged,
        "source_sha256": source_sha256, "policy_version": policy_version,
        "can_promote": False, "can_authorize_tts": False, "production_modified": False,
        "forecasts": forecasts,
    }
