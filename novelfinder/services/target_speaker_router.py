from __future__ import annotations

from typing import Any, Iterable

from novelfinder.services.multimodal_intelligence import fuse_identity_evidence


TARGET_SPEAKER_ROUTER_VERSION = "1.0.0-hf2"


def route_target_speaker(candidates: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    ranked: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
    for candidate in candidates:
        evidence = fuse_identity_evidence(candidate.get("signals") or {})
        continuity = 0.08 if candidate.get("approved_continuity") else 0.0
        ranked.append((float(evidence["score"]) + continuity, dict(candidate), evidence))
    if not ranked:
        return None
    score, candidate, evidence = max(ranked, key=lambda item: item[0])
    return {
        "version": TARGET_SPEAKER_ROUTER_VERSION,
        "speaker": candidate,
        "evidence": evidence,
        "score": round(min(1.0, score), 4),
        "approved": bool(evidence["score"] >= 0.62 or candidate.get("approved_continuity")),
    }

