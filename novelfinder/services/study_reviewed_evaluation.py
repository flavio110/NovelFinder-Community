"""Versioned evidence from human A/B preferences; NOT translation approval.

The only source is a previously completed held-out evaluation and its
manual decisions. Neither model training nor Gold promotion occurs here.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from novelfinder.services.safe_io import atomic_write_json

_ALLOWED = {"baseline_preferred", "glossary_preferred", "equivalent", "both_inadequate"}
MAX_REPORT_SIZE = 2_000_000
MAX_DECISION_SIZE = 10_000


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _read_small(path: Path, max_bytes: int) -> tuple[dict, bytes]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > max_bytes:
        raise ValueError("INVALID_EVALUATION_FILE")
    raw = path.read_bytes()
    obj = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError("INVALID_EVALUATION_CONTENT")
    return obj, raw


def _verified_report(root: Path):
    base = root / "data/diagnostics/study_ab_holdout"
    audits = sorted(base.glob("holdout_*.differential_v1.json"))
    if not audits:
        return None
    path = audits[-1]
    data, raw = _read_small(path, MAX_REPORT_SIZE)
    if (data.get("protocol") != "study_holdout_differential_v1"
            or data.get("promotion_allowed") is not False
            or data.get("trained") is not False
            or data.get("approved") is not False):
        raise ValueError("UNTRUSTED_COMPARISON_REPORT")
    original = Path(str(data.get("benchmark_source") or "")).resolve()
    if not original.is_relative_to(base.resolve()) or original.suffix != ".json":
        raise ValueError("UNTRUSTED_BENCHMARK_ORIGIN")
    _original, original_bytes = _read_small(original, MAX_REPORT_SIZE)
    if _sha(original_bytes) != str(data.get("source_sha256") or ""):
        raise ValueError("COMPARISON_ORIGINAL_HASH_MISMATCH")
    return base, path, data, _sha(raw)


def compile_study_feedback(root: str | Path) -> dict:
    """Compile only verified human preference receipts into immutable snapshots.

    These are diagnostic labels, not independently certified translations.
    No human choice by itself proves a generalizable model improvement.
    """
    project = Path(root).resolve()
    found = _verified_report(project)
    if found is None:
        return {"state": "no_evaluation_report", "reviewed": 0, "pending": 0,
                "promoted": False, "training_performed": False}
    base, audit_path, report, audit_sha = found
    rows = report.get("review_rows")
    if not isinstance(rows, list) or len(rows) > 1000:
        raise ValueError("EVALUATION_ROWS_INVALID")
    decisions = base / "reviewer_decisions"
    evidence = []
    problems = []
    pending = 0
    receipt_hashes = []
    seen = set()
    counts = {key: 0 for key in sorted(_ALLOWED)}
    for row in rows:
        if not isinstance(row, dict) or type(row.get("id")) is not int:
            raise ValueError("INVALID_EVALUATION_ROW")
        case_id = row["id"]
        if case_id in seen:
            raise ValueError("DUPLICATE_EVALUATION_CASE")
        seen.add(case_id)
        if not row.get("human_review_required"):
            continue
        receipt = decisions / f"{audit_sha}_{case_id}.json"
        if not receipt.exists():
            pending += 1
            continue
        try:
            data, raw = _read_small(receipt, MAX_DECISION_SIZE)
            if (
                data.get("report_sha256") != audit_sha
                or type(data.get("case_id")) is not int
                or data["case_id"] != case_id
                or data.get("source") != row.get("source")
                or data.get("decision") not in _ALLOWED
                or data.get("human_review") is not True
                or data.get("model_training") is not False
                or data.get("gold_approved") is not False
                or data.get("production_translation_approved") is not False
                or not str(data.get("reason") or "").strip()
                or not str(data.get("reviewed_at_utc") or "").strip()
            ):
                raise ValueError("INVALID_COMPARISON_RECEIPT")
            choice = data["decision"]
            selected = (str(row.get("baseline") or "") if choice == "baseline_preferred"
                        else str(row.get("with_glossary") or "") if choice == "glossary_preferred"
                        else None)
            evidence.append({
                "case_id": case_id, "source": str(row.get("source") or ""),
                "baseline": str(row.get("baseline") or ""),
                "with_glossary": str(row.get("with_glossary") or ""),
                "reviewer_choice": choice, "preferred_draft_for_evaluation_only": selected,
                "human_reason": str(data["reason"])[:1000],
                "reviewed_at_utc": data["reviewed_at_utc"],
                "receipt_sha256": _sha(raw),
                "semantically_certified": False,
                "eligible_for_model_training": False,
                "eligible_for_translation_memory": False,
                "eligible_for_gold_corpus": False,
                "authorizes_dubbing": False,
            })
            receipt_hashes.append(f"{case_id}:{_sha(raw)}")
            counts[choice] += 1
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            problems.append({"case_id": case_id, "reason": type(exc).__name__})
    revision = _sha(
        (audit_sha + "|" + "|".join(sorted(receipt_hashes))
         + "|" + "|".join(str(x["case_id"]) for x in problems)).encode("utf-8")
    )[:16]
    dest = base / "feedback_datasets" / f"human_preferences_{revision}.json"
    snapshot = {
        "schema_version": 1,
        "purpose": "human_preference_audit_only",
        "audit_source": str(audit_path),
        "audit_sha256": audit_sha,
        "state": "complete" if pending == 0 and not problems else "pending_human_review",
        "total_eligible_cases": len(evidence) + pending + len(problems),
        "reviewed": len(evidence), "pending": pending, "quarantined": len(problems),
        "preference_counts": counts,
        "source_evidence": evidence, "invalid_receipts": problems,
        "baseline_outperforms_glossary_verified": False,
        "glossary_improves_general_translation_verified": False,
        "automatic_promotion": False, "training_performed": False,
        "gold_corpus_modified": False, "production_modified": False,
    }
    if dest.exists():
        old, _raw = _read_small(dest, MAX_REPORT_SIZE)
        if old != snapshot:
            raise ValueError("IMMUTABLE_EVALUATION_SNAPSHOT_CONFLICT")
    else:
        atomic_write_json(dest, snapshot)
    return {
        "state": snapshot["state"], "output": str(dest),
        "reviewed": snapshot["reviewed"], "pending": pending,
        "quarantined": len(problems), "preferences": counts,
        "promoted": False, "training_performed": False,
    }
