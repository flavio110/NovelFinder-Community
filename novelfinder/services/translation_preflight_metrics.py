"""Pure quality/forecast backtesting on independently confirmed held-out outcomes.

Not an authorizer, not a tuner of NovelFinder policy thresholds. Scores are
heuristic priorities until separately calibrated with independent labels.
"""
from __future__ import annotations
import math
from typing import Any


def backtest_confirmed_outcomes(
    observations: list[dict[str, Any]], *, min_examples: int = 40,
    action_priority: float = 70.0,
    bins: int = 10,
) -> dict[str, Any]:
    """Compute operational alert metrics without claiming probability calibration.

    Observations must be labelled from independent adjudication/actual outcome,
    not from NPPE itself; keys: priority_score_heuristic, confirmed_error,
    source_sha256, segment_id, model_version, target_language.
    """
    if type(min_examples) is not int or min_examples < 2:
        raise ValueError("INVALID_MIN_EXAMPLES")
    if type(bins) is not int or not 2 <= bins <= 50:
        raise ValueError("INVALID_BINS")
    if type(action_priority) not in (int, float) or not math.isfinite(action_priority) or not 0 <= action_priority <= 100:
        raise ValueError("INVALID_THRESHOLD")
    if not isinstance(observations, list):
        raise ValueError("INVALID_OBSERVATIONS")
    errors = []
    seen: set[tuple[str, int, str, str]] = set()
    rows: list[tuple[float, bool]] = []
    for i, item in enumerate(observations):
        if not isinstance(item, dict):
            raise ValueError(f"INVALID_ROW_{i}")
        if type(item.get("confirmed_error")) is not bool:
            raise ValueError(f"UNCONFIRMED_OUTCOME_{i}")
        score = item.get("priority_score_heuristic")
        if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 100:
            raise ValueError(f"INVALID_SCORE_{i}")
        source_sha = item.get("source_sha256")
        segment_id = item.get("segment_id")
        model = item.get("model_version")
        lang = item.get("target_language")
        if (not isinstance(source_sha, str) or len(source_sha) != 64
            or any(c not in "0123456789abcdefABCDEF" for c in source_sha)
            or type(segment_id) is not int or segment_id < 1
            or not isinstance(model, str) or not model.strip()
            or not isinstance(lang, str) or not lang.strip()):
            raise ValueError(f"INVALID_PROVENANCE_{i}")
        key = (source_sha.lower(), segment_id, model, lang)
        if key in seen:
            raise ValueError(f"DUPLICATE_EVIDENCE_{i}")
        seen.add(key)
        rows.append((float(score), item["confirmed_error"]))
    count = len(rows)
    tp = sum(label and score >= action_priority for score, label in rows)
    fp = sum(not label and score >= action_priority for score, label in rows)
    fn = sum(label and score < action_priority for score, label in rows)
    tn = count - tp - fp - fn
    precision = (tp / (tp + fp)) if (tp + fp) else None
    recall = (tp / (tp + fn)) if (tp + fn) else None
    flagged = tp + fp
    return {
        "samples": count, "distinct_provenance_keys": len(seen),
        "observed_error_count": tp + fn,
        "threshold_priority_points": action_priority,
        "confusion": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "precision": round(precision, 4) if precision is not None else None,
        "critical_error_recall": round(recall, 4) if recall is not None else None,
        "alert_coverage": round(flagged / count, 4) if count else None,
        "enough_for_initial_study": count >= min_examples,
        "calibrated_probability": None,
        "brier_score": None,
        "expected_calibration_error": None,
        "requires_independent_temporal_holdout": True,
        "can_authorize_translation": False,
        "can_authorize_tts": False,
        "can_modify_policy": False,
    }
