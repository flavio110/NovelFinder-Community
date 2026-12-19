"""Truthful, input-bound evidence for automatic source-text review.

Hashes bind the review to the evaluated input and output. They are integrity
checks, not signatures or proof that a model is correct. Only a real reviewer
invocation/import may create evidence; counters and model claims never approve.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

PROTOCOL = "independent_ai_text_review_v1"
KINDS = {"assistant_ai_independent", "local_ai_independent"}
SCOPES = {"gold", "comparison", "study"}


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def gold_inputs(row: dict[str, Any], language: str) -> dict[str, Any]:
    return {"language": language, "id": str(row.get("id") or ""),
            "source": str(row.get("source") or ""),
            "current_translation": str(row.get("current_translation") or ""),
            **({"verified_text_context": row["review_source_context"]} if row.get("review_source_context") else {})}


def comparison_inputs(row: dict[str, Any], report_sha256: str) -> dict[str, Any]:
    return {"report_sha256": report_sha256, "case_id": row["id"],
            "source": str(row.get("source") or ""),
            "baseline": str(row.get("baseline") or ""),
            "with_glossary": str(row.get("with_glossary") or "")}


def study_inputs(row: dict[str, Any], source_sha256: str, index: int) -> dict[str, Any]:
    return {"source_sha256": source_sha256, "row_index": index,
            "source": str(row.get("zh") or ""),
            "original_portuguese": str(row.get("pt-BR") or ""),
            "original_english": str(row.get("en") or ""),
            "timestamp": str(row.get("timestamp") or "")}


def make_evidence(*, scope: str, inputs: dict[str, Any], result: dict[str, Any],
                  reviewer_kind: str, reviewer_model: str, reviewer_run: str,
                  independence_basis: str, generator_models: list[str],
                  reviewer_model_digest: str | None = None,
                  generator_model_digests: list[str] | None = None,
                  reviewer_weight_digest: str | None = None,
                  generator_weight_digests: list[str] | None = None,
                  generator_engines: list[str] | None = None,
                  source_origin: dict[str, Any] | None = None) -> dict[str, Any]:
    if scope not in SCOPES or reviewer_kind not in KINDS:
        raise ValueError("INVALID_AUTOMATIC_REVIEW_SCOPE")
    if (not reviewer_model.strip() or not reviewer_run.strip() or len(independence_basis.strip()) < 12
            or (reviewer_kind == "local_ai_independent" and
                (reviewer_model.casefold() in {x.casefold() for x in generator_models}
                 or not reviewer_model_digest or not reviewer_weight_digest
                 or not (generator_models or generator_engines)
                 or (generator_models and (not generator_model_digests or not generator_weight_digests))
                 or reviewer_model_digest in (generator_model_digests or [])
                 or reviewer_weight_digest in (generator_weight_digests or [])
                 or set(generator_engines or []) - {"m2m100", "argos"}
                 or not source_origin or source_origin.get("state") != "identified"))):
        raise ValueError("INDEPENDENT_REVIEWER_REQUIRED")
    if not isinstance(result, dict) or not str(result.get("reason") or "").strip():
        raise ValueError("AUTOMATIC_REVIEW_REASON_REQUIRED")
    evidence = {
        "protocol": PROTOCOL, "scope": scope, "inputs": inputs,
        "input_sha256": digest(inputs), "result": result, "result_sha256": digest(result),
        "reviewer_kind": reviewer_kind, "reviewer_model": reviewer_model,
        "reviewer_run": reviewer_run, "independence_basis": independence_basis,
        "generator_models": list(generator_models),
        "reviewer_model_digest": reviewer_model_digest,
        "generator_model_digests": list(generator_model_digests or []),
        "reviewer_weight_digest": reviewer_weight_digest,
        "generator_weight_digests": list(generator_weight_digests or []),
        "generator_engines": list(generator_engines or []),
        "source_origin": source_origin,
        "reviewed_at_utc": datetime.now(timezone.utc).isoformat(),
        "human_reviewed": False, "source_text_reviewed": True,
        "audio_verified": False, "timing_verified": False,
        "same_speaker_verified": False, "same_scene_verified": False,
        "dubbing_authorized": False, "publication_authorized": False,
        "training_performed": False,
    }
    evidence["evidence_sha256"] = digest(evidence)
    return evidence


def validate_evidence(evidence: Any, *, scope: str, inputs: dict[str, Any]) -> bool:
    try:
        if not isinstance(evidence, dict) or len(json.dumps(evidence, ensure_ascii=False)) > 30_000:
            return False
        if (evidence.get("protocol") != PROTOCOL or evidence.get("scope") != scope
                or scope not in SCOPES or evidence.get("reviewer_kind") not in KINDS
                or evidence.get("inputs") != inputs or evidence.get("input_sha256") != digest(inputs)
                or not isinstance(evidence.get("result"), dict)
                or not str(evidence["result"].get("reason") or "").strip()
                or evidence.get("result_sha256") != digest(evidence["result"])
                or evidence.get("evidence_sha256") != digest({k: v for k, v in evidence.items() if k != "evidence_sha256"})
                or not str(evidence.get("reviewer_model") or "").strip()
                or not str(evidence.get("reviewer_run") or "").strip()
                or len(str(evidence.get("independence_basis") or "").strip()) < 12
                or evidence.get("human_reviewed") is not False
                or evidence.get("source_text_reviewed") is not True
                or any(evidence.get(k) is not False for k in ("audio_verified", "timing_verified",
                    "same_speaker_verified", "same_scene_verified", "dubbing_authorized",
                    "publication_authorized", "training_performed"))):
            return False
        when = datetime.fromisoformat(str(evidence.get("reviewed_at_utc") or ""))
        if when.tzinfo is None or when.timestamp() > datetime.now(timezone.utc).timestamp() + 300:
            return False
        generators = evidence.get("generator_models")
        if not isinstance(generators, list) or not all(isinstance(x, str) for x in generators):
            return False
        if evidence["reviewer_kind"] == "local_ai_independent":
            engines = evidence.get("generator_engines") or []
            origin = evidence.get("source_origin") or {}
            if (evidence["reviewer_model"].casefold() in {x.casefold() for x in generators}
                    or not evidence.get("reviewer_model_digest") or not evidence.get("reviewer_weight_digest")
                    or not (generators or engines) or set(engines) - {"m2m100", "argos"}
                    or (generators and (not evidence.get("generator_model_digests") or not evidence.get("generator_weight_digests")))
                    or evidence["reviewer_model_digest"] in evidence.get("generator_model_digests", [])
                    or evidence["reviewer_weight_digest"] in evidence.get("generator_weight_digests", [])
                    or origin.get("state") != "identified" or origin.get("models") != generators
                    or origin.get("engines", []) != engines or len(str(origin.get("origin_sha256") or "")) != 64):
                return False
        return True
    except (ValueError, TypeError, KeyError, OverflowError):
        return False


def valid_study_review(record: dict[str, Any], row: dict[str, Any], digest_: str, index: int) -> bool:
    if record.get("human_reviewed") is True and not record.get("automatic_evidence"):
        return True
    ev = record.get("automatic_evidence")
    if record.get("human_reviewed") is not False or not validate_evidence(
        ev, scope="study", inputs=study_inputs(row, digest_, index)
    ):
        return False
    result = ev["result"]
    return (result.get("decision") == record.get("decision")
            and str(result.get("portuguese") or "").strip() == record.get("portuguese")
            and str(result.get("english") or "").strip() == record.get("english")
            and (record.get("decision") != "approved_reference" or result.get("source_text_sufficient") is True))


def valid_comparison_review(record: dict[str, Any], row: dict[str, Any], report_hash: str) -> bool:
    if record.get("human_review") is True and not record.get("automatic_evidence"):
        return True
    ev = record.get("automatic_evidence")
    return (record.get("human_review") is False
            and validate_evidence(ev, scope="comparison", inputs=comparison_inputs(row, report_hash))
            and ev["result"].get("decision") == record.get("decision")
            and str(ev["result"].get("reason") or "")[:1000] == record.get("reason"))
