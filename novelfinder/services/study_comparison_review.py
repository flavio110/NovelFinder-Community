"""Human and independent AI reviews of held-out translations, without promotion."""
from __future__ import annotations
from copy import deepcopy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services.independent_review_evidence import valid_comparison_review
from novelfinder.services import language_study_human_review as _study


def _load(root):
    base = Path(root).resolve() / "data/diagnostics/study_ab_holdout"
    reports = sorted(base.glob("holdout_*.differential_v1.json"))
    if not reports:
        return None, {}, ""
    path = reports[-1]
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8-sig"))
    if data.get("protocol") != "study_holdout_differential_v1" or data.get("promotion_allowed") is not False:
        raise ValueError("INVALID_COMPARISON_REPORT")
    return path, data, hashlib.sha256(raw).hexdigest()


def _valid_comparison(record, item, digest):
    if (not isinstance(record, dict) or record.get("report_sha256") != digest
            or type(record.get("case_id")) is not int or record["case_id"] != item["id"]
            or record.get("source") != item.get("source")
            or record.get("decision") not in ("baseline_preferred", "glossary_preferred",
                                               "equivalent", "both_inadequate")
            or record.get("model_training") is not False
            or record.get("gold_approved") is not False
            or record.get("production_translation_approved") is not False):
        return False
    if record.get("human_review") is True:
        return "automatic_evidence" not in record
    try:
        check = getattr(_study, "_independent_model", None)
        return (callable(check) and check(record.get("automatic_evidence"))
                and valid_comparison_review(record, item, digest))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return False


def list_comparisons(root):
    path, data, digest = _load(root)
    if not path:
        return []
    directory = Path(root).resolve() / "data/diagnostics/study_ab_holdout/reviewer_decisions"
    rows = []
    for item in data.get("review_rows", []):
        if not item.get("human_review_required"):
            continue
        identifier = int(item["id"])
        decision_file = directory / f"{digest}_{identifier}.json"
        decision = {}
        if decision_file.exists() or decision_file.is_symlink():
            decision = {"decision": "invalid_receipt"}
            if (not decision_file.is_symlink() and decision_file.is_file()
                    and decision_file.stat().st_size <= 40_000):
                try:
                    receipt = json.loads(decision_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    receipt = None
                if _valid_comparison(receipt, item, digest):
                    decision = receipt
        rows.append({**item, "report_path": str(path), "report_sha256": digest,
                     "decision": decision.get("decision") or "pending"})
    return rows


def decide_comparison(root, *, report_sha256, case_id, decision, note, automatic_evidence=None):
    if decision not in {"baseline_preferred", "glossary_preferred", "equivalent", "both_inadequate"}:
        raise ValueError("INVALID_COMPARISON_DECISION")
    if type(case_id) is not int or not str(note or "").strip():
        raise ValueError("COMPARISON_REASON_REQUIRED")
    path, data, digest = _load(root)
    if not path or digest != report_sha256:
        raise ValueError("COMPARISON_REPORT_CHANGED")
    matching = [item for item in data.get("review_rows", []) if item.get("id") == case_id and item.get("human_review_required")]
    if len(matching) != 1:
        raise ValueError("COMPARISON_CASE_NOT_FOUND")
    target = Path(root).resolve() / "data/diagnostics/study_ab_holdout/reviewer_decisions" / f"{digest}_{case_id}.json"
    automatic = automatic_evidence is not None
    record = {
        "decision": decision, "reason": (str(note) if automatic else str(note).strip())[:1000],
        "report_sha256": digest, "case_id": case_id,
        "source": matching[0]["source"],
        "reviewed_at_utc": datetime.now(timezone.utc).isoformat(),
        "human_review": not automatic, "model_training": False, "gold_approved": False,
        "production_translation_approved": False,
    }
    if automatic:
        record["automatic_evidence"] = deepcopy(automatic_evidence)
        if not _valid_comparison(record, matching[0], digest):
            raise ValueError("INVALID_AUTOMATIC_COMPARISON_EVIDENCE")
        reason = record["automatic_evidence"]["result"].get("reason")
        if not isinstance(reason, str) or reason != note:
            raise ValueError("AUTOMATIC_COMPARISON_REASON_MISMATCH")
    if len(json.dumps(record, ensure_ascii=False, indent=2).encode("utf-8")) > 40_000:
        raise ValueError("COMPARISON_RECEIPT_TOO_LARGE")
    from novelfinder.services.study_review_drafts import _exclusive_draft_lock
    with _exclusive_draft_lock(target):
        if target.exists() or target.is_symlink():
            raise ValueError("COMPARISON_ALREADY_REVIEWED")
        current, _, current_digest = _load(root)
        if current != path or current_digest != digest:
            raise ValueError("COMPARISON_REPORT_CHANGED")
        atomic_write_json(target, record)
    return {"record": str(target), "decision": decision, "promoted": False}
