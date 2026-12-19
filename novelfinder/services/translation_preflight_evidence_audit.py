"""NPPE evaluation eligibility audit: purely structural and fail-closed.

Never fabricates ground truth, probabilities, machine approvals, or provenance.
An independent-confirmation claim is user-supplied metadata, NOT independently
authenticated by this module. Real evaluation requires a separate verifier.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import math
import re
from typing import Any

_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
_ALLOWED_OUTCOMES = {"confirmed_error", "confirmed_correct"}
_ALLOWED_FAMILIES = {"source", "semantic", "timing", "runtime", "rights", "other"}
_ALLOWED_SPLITS = {"development", "holdout"}


def _utc(value: Any, key: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key}_REQUIRED")
    try:
        result = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{key}_INVALID") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError(f"{key}_REQUIRES_TIMEZONE")
    return result.astimezone(timezone.utc)


def audit_evaluation_splits(
    rows: list[dict[str, Any]],
    *,
    holdout_start_utc: str,
    min_holdout_examples: int = 40,
) -> dict[str, Any]:
    """Check structural eligibility, temporal leakage, cohorts and label claims.

    Every row must carry: artifact_sha256, source_sha256, segment_id,
    target_language, model_version, prediction_time_utc, outcome_time_utc,
    split, outcome, error_family, verifier_kind and evidence_sha256.

    verifier_kind must be an independent source of confirmed error (not a
    verdict emitted by NPPE, COMET, the same translation model or UI flag).
    Values such as independent_audio, independent_human_annotation, or
    independent_deterministic_replay are documentation claims only: this code
    does not verify audio, annotations or replay evidence.
    """
    if not isinstance(rows, list):
        raise ValueError("ROWS_LIST_REQUIRED")
    if type(min_holdout_examples) is not int or min_holdout_examples < 2:
        raise ValueError("MIN_HOLDOUT_INVALID")
    cutoff = _utc(holdout_start_utc, "HOLDOUT_START")
    seen_prediction: set[tuple[str, int, str, str]] = set()
    seen_evidence: set[str] = set()
    # A whole artifact must belong to one split. A segment/source ID cannot
    # occur in different splits even when model_version or target changes.
    split_by_document: dict[str, str] = {}
    split_by_source_segment: dict[tuple[str, int], str] = {}
    split_counts: Counter[str] = Counter()
    cohort_counts: Counter[tuple[str, str, str]] = Counter()
    label_counts: Counter[str] = Counter()
    kind_counts: Counter[str] = Counter()
    overlap_count = 0
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"ROW_OBJECT_REQUIRED:{index}")
        artifact = row.get("artifact_sha256")
        source = row.get("source_sha256")
        evidence = row.get("evidence_sha256")
        if any(not isinstance(v, str) or not _HEX64.fullmatch(v)
               for v in (artifact, source, evidence)):
            raise ValueError(f"HASH_PROVENANCE_INVALID:{index}")
        artifact, source, evidence = artifact.lower(), source.lower(), evidence.lower()
        seg_id = row.get("segment_id")
        if type(seg_id) is not int or seg_id < 1:
            raise ValueError(f"SEGMENT_ID_INVALID:{index}")
        language, model = row.get("target_language"), row.get("model_version")
        if (not isinstance(language, str) or not language.strip()
            or not isinstance(model, str) or not model.strip()):
            raise ValueError(f"COHORT_INVALID:{index}")
        language, model = language.strip().casefold(), model.strip()
        split, outcome = row.get("split"), row.get("outcome")
        if split not in _ALLOWED_SPLITS or outcome not in _ALLOWED_OUTCOMES:
            raise ValueError(f"SPLIT_OR_OUTCOME_INVALID:{index}")
        family = row.get("error_family")
        if family not in _ALLOWED_FAMILIES:
            raise ValueError(f"ERROR_FAMILY_INVALID:{index}")
        verifier = row.get("verifier_kind")
        if verifier not in (
            "independent_audio", "independent_human_annotation",
            "independent_deterministic_replay",
        ):
            raise ValueError(f"UNVERIFIED_OR_SELF_REFERENTIAL_LABEL:{index}")
        prediction = _utc(row.get("prediction_time_utc"), "PREDICTION_TIME")
        adjudication = _utc(row.get("outcome_time_utc"), "OUTCOME_TIME")
        if adjudication < prediction:
            raise ValueError(f"OUTCOME_PRECEDES_PREDICTION:{index}")
        # At cutoff, the holdout and all development labels must be separated.
        if split == "holdout" and prediction < cutoff:
            raise ValueError(f"HOLDOUT_BEFORE_CUTOFF:{index}")
        if split == "development" and adjudication >= cutoff:
            raise ValueError(f"DEVELOPMENT_LABEL_AFTER_CUTOFF:{index}")
        if split == "holdout" and adjudication < cutoff:
            raise ValueError(f"HOLDOUT_OUTCOME_BEFORE_CUTOFF:{index}")
        identity = (artifact, seg_id, language, model)
        if identity in seen_prediction:
            raise ValueError(f"DUPLICATE_PREDICTION:{index}")
        seen_prediction.add(identity)
        if evidence in seen_evidence:
            raise ValueError(f"DUPLICATE_EVIDENCE_RECEIPT:{index}")
        seen_evidence.add(evidence)
        document_split = split_by_document.setdefault(artifact, split)
        if document_split != split:
            raise ValueError(f"ARTIFACT_SPLIT_LEAKAGE:{index}")
        segment_key = (source, seg_id)
        segment_split = split_by_source_segment.setdefault(segment_key, split)
        if segment_split != split:
            raise ValueError(f"SOURCE_SEGMENT_SPLIT_LEAKAGE:{index}")
        split_counts[split] += 1
        cohort_counts[(split, language, model)] += 1
        label_counts[f"{split}:{outcome}"] += 1
        kind_counts[verifier] += 1

    holdout_n = split_counts["holdout"]
    return {
        "protocol": "nppe-evaluation-eligibility-v1",
        "rows": len(rows),
        "development": split_counts["development"],
        "holdout": holdout_n,
        "distinct_artifacts": len(split_by_document),
        "distinct_source_segments": len(split_by_source_segment),
        "holdout_start_utc": cutoff.isoformat(),
        "structurally_eligible_for_evaluation": holdout_n >= min_holdout_examples,
        "holdout_minimum_examples": min_holdout_examples,
        "cohorts": [
            {"split": split, "language": language, "model_version": model, "count": count}
            for (split, language, model), count in sorted(cohort_counts.items())
        ],
        "outcome_counts": dict(sorted(label_counts.items())),
        "claimed_verifier_kinds": dict(sorted(kind_counts.items())),
        "evidence_authenticity_independently_verified": False,
        "leakage_warnings": 0,
        "calibrated_probability": None,
        "estimated_error_rate": None,
        "can_approve_translation": False,
        "can_authorize_tts": False,
        "may_modify_production": False,
    }
