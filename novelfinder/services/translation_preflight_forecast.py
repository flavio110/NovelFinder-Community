"""Conservative read-only forecast for translation and dubbing preflight.

Priority is heuristic, never a calibrated probability or authorization.
"""
from __future__ import annotations
import hashlib
import json
import math
from typing import Any

VERSION = "nppe-preflight-v1"
SIGNALS = {
    "asr_ocr_conflict": ("source", 0.9, "verify_independent_audio"),
    "vad_coverage_risk": ("source", 0.7, "check_speech_and_silence"),
    "speaker_overlap": ("source", 0.8, "check_diarization"),
    "number_risk": ("semantic", 0.9, "recheck_number_validator"),
    "negation_risk": ("semantic", 0.9, "recheck_negation_validator"),
    "entity_risk": ("semantic", 0.7, "recheck_names_glossary"),
    "context_risk": ("semantic", 0.5, "review_context"),
    "provider_instability": ("runtime", 0.4, "check_local_fallback"),
    "source_structure_risk": ("source", 0.75, "inspect_source_structure_with_audio"),
    "source_review_hint": ("source", 0.65, "verify_suspected_source_issue_with_independent_audio"),
    "source_money_fragment_risk": ("source", 0.8, "verify_money_fragment_audio"),
    "untranslated_target_risk": ("semantic", 0.85, "check_target_language_and_retranslate"),
    "quality_warning_risk": ("semantic", 0.4, "inspect_translation_quality_warnings"),
}


def forecast_segment(
    *, segment_id: int, phase: str, source_text: str,
    target_text: str | None = None, start_s: float | None = None,
    end_s: float | None = None, expected_target_chars_p90: int | None = None,
    official_max_cps: float | None = None,
    source_proof_verified: bool | None = None,
    hard_gate_failures: tuple[str, ...] = (),
    observed_signals: dict[str, float] | None = None,
    source_sha256: str | None = None, policy_version: str | None = None,
) -> dict[str, Any]:
    if type(segment_id) is not int or segment_id < 1:
        raise ValueError("INVALID_SEGMENT_ID")
    if phase not in ("pretranslate", "predubbing"):
        raise ValueError("INVALID_PHASE")
    if not isinstance(source_text, str) or (
        target_text is not None and not isinstance(target_text, str)
    ):
        raise ValueError("INVALID_TEXT")
    if source_proof_verified is not None and type(source_proof_verified) is not bool:
        raise ValueError("INVALID_PROOF_STATE")
    if any(not isinstance(v, str) or not v for v in hard_gate_failures):
        raise ValueError("INVALID_GATE")
    if (start_s is None) != (end_s is None):
        raise ValueError("INCOMPLETE_TIME_PAIR")
    for field in (start_s, end_s, official_max_cps):
        if field is not None and (type(field) not in (float, int)
                                  or not math.isfinite(field) or field < 0):
            raise ValueError("INVALID_TIME_OR_POLICY")
    if official_max_cps == 0:
        raise ValueError("INVALID_POLICY_LIMIT")
    if expected_target_chars_p90 is not None and (
        type(expected_target_chars_p90) is not int or expected_target_chars_p90 < 0
    ):
        raise ValueError("INVALID_EXPECTED_CHARS")
    signals = dict(observed_signals or {})
    if set(signals) - set(SIGNALS):
        raise ValueError("UNKNOWN_SIGNAL")
    if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1
           for v in signals.values()):
        raise ValueError("INVALID_SIGNAL_SEVERITY")
    holds, findings = [], []
    def add(code: str, family: str, points: float, action: str) -> None:
        findings.append({"code": code, "family": family,
                         "priority_points": round(points, 2), "action": action})
    if not source_text.strip():
        holds.append("source_text_missing")
        add("SOURCE_MISSING", "source", 100, "recover_source")
    if source_proof_verified is not True:
        add("SOURCE_PROOF_UNKNOWN", "source", 95, "verify_independent_audio")
        if phase == "predubbing":
            holds.append("source_proof_unverified")
    if hard_gate_failures:
        holds.append("existing_gate_failed")
        add("HARD_GATE_FAILED", "policy", 100, "resolve_existing_gates")
    if phase == "predubbing" and not str(target_text or "").strip():
        holds.append("translation_missing")
        add("TARGET_MISSING", "policy", 100, "recover_translation")
    duration = None if start_s is None else end_s - start_s
    if duration is not None and duration <= 0:
        holds.append("invalid_timing")
        add("INVALID_TIMING", "timing", 100, "repair_timing")
    if phase == "predubbing" and duration is None:
        holds.append("timing_missing")
        add("TIMING_MISSING", "timing", 90, "verify_timing")
    if phase == "predubbing" and official_max_cps is None:
        holds.append("official_policy_unknown")
        add("OFFICIAL_POLICY_UNKNOWN", "policy", 80, "load_official_policy")
    char_count = (len(target_text.strip()) if target_text is not None
                  else expected_target_chars_p90)
    cps = char_count / duration if char_count is not None and duration and duration > 0 else None
    if cps is not None and official_max_cps is not None and cps > official_max_cps:
        add("DENSITY_FORECAST", "timing",
            min(100, 60 + (cps / official_max_cps - 1) * 50),
            "revise_length_and_alignment_before_tts")
        if phase == "predubbing":
            holds.append("current_density_exceeds_policy")
    for name, strength in signals.items():
        if strength:
            family, weight, action = SIGNALS[name]
            add(name.upper(), family, 100 * weight * strength, action)
    order = {"source": 0, "policy": 1, "timing": 2, "semantic": 3, "runtime": 4}
    findings.sort(key=lambda x: (order[x["family"]], -x["priority_points"], x["code"]))
    values = sorted((f["priority_points"] for f in findings), reverse=True)
    priority = min(100, values[0] + 0.15 * sum(values[1:])) if values else 0
    evidence = dict(version=VERSION, segment_id=segment_id, phase=phase,
                    source_text=source_text, target_text=target_text,
                    start_s=start_s, end_s=end_s, official_max_cps=official_max_cps,
                    expected_target_chars_p90=expected_target_chars_p90,
                    source_proof_verified=source_proof_verified,
                    hard_gate_failures=hard_gate_failures, observed_signals=signals,
                    source_sha256=source_sha256, policy_version=policy_version)
    digest = hashlib.sha256(json.dumps(evidence, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()
    return {
        "version": VERSION, "input_sha256": digest, "source_sha256": source_sha256,
        "policy_version": policy_version, "segment_id": segment_id, "phase": phase,
        "priority_score_heuristic": round(priority, 2),
        "holds": sorted(set(holds)), "findings": findings,
        "suggested_actions": list(dict.fromkeys(f["action"] for f in findings)),
        "measured_or_expected_cps": round(cps, 3) if cps is not None else None,
        "calibrated_error_probability": None, "requires_existing_gates": True,
        "can_approve_translation": False, "can_authorize_tts": False,
        "can_publish": False, "writes_production": False,
    }


def empirical_error_rate(confirmed_errors: list[bool], min_samples: int = 40) -> dict:
    """Observed frequency only; never convert it into per-segment confidence."""
    if type(min_samples) is not int or min_samples < 2:
        raise ValueError("INVALID_MIN_SAMPLES")
    if any(type(v) is not bool for v in confirmed_errors):
        raise ValueError("UNCONFIRMED_OUTCOME")
    n = len(confirmed_errors)
    return {"samples": n, "errors": sum(confirmed_errors),
            "observed_rate": (sum(confirmed_errors) / n if n else None),
            "enough_for_initial_study": n >= min_samples,
            "calibrated_error_probability": None}
