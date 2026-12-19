from __future__ import annotations
from typing import Any

def promotion_readiness(comparison: dict[str, Any], *, segment_count: int, failures: int = 0, max_duration_delta: float = 0.1, quality_evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    reasons=[]
    if not comparison.get("same_codecs"): reasons.append("codec_mismatch")
    if abs(float(comparison.get("duration_delta_seconds") or 0)) > max_duration_delta: reasons.append("duration_delta")
    if segment_count < 1: reasons.append("no_segments")
    if failures: reasons.append("tts_failures")
    if quality_evidence:
        acoustics = quality_evidence.get("acoustics") or {}
        intelligibility = quality_evidence.get("intelligibility") or {}
        if acoustics.get("clipping_detected"): reasons.append("clipping")
        if intelligibility and not intelligibility.get("semantic_match"): reasons.append("semantic_mismatch")
    return {"ready": not reasons, "reasons": reasons, "criteria": {"same_codecs": bool(comparison.get("same_codecs")), "duration_delta_seconds": comparison.get("duration_delta_seconds"), "segment_count": segment_count, "failures": failures, "max_duration_delta": max_duration_delta, "quality_checked": bool(quality_evidence)}}
