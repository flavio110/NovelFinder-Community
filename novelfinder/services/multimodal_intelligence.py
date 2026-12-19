from __future__ import annotations

from typing import Any, Mapping


MULTIMODAL_INTELLIGENCE_VERSION = "1.0.0-hf2"


def fuse_identity_evidence(signals: Mapping[str, float | None]) -> dict[str, Any]:
    weights = {"voice": 0.45, "face": 0.25, "lip": 0.20, "temporal": 0.10}
    available = {
        name: max(0.0, min(1.0, float(value)))
        for name, value in signals.items()
        if name in weights and value is not None
    }
    total = sum(weights[name] for name in available)
    score = sum(available[name] * weights[name] for name in available) / total if total else 0.0
    return {
        "version": MULTIMODAL_INTELLIGENCE_VERSION,
        "score": round(score, 4),
        "signals": available,
        "confidence": "high" if score >= 0.82 and len(available) >= 2 else "medium" if score >= 0.62 else "low",
        "human_review": score < 0.62,
    }

