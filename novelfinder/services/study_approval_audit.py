"""Read-only, bounded integrity inventory for study-review decisions.

Classifies valid approved/rejected receipts, missing decisions, corrupt receipts,
and orphan receipts. Never edits approval, draft, source or training state.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from novelfinder.services.language_study_human_review import (
    MAX_STUDY_SOURCES, _decision_path, _source,
)
from novelfinder.services import language_study_human_review as _study
from novelfinder.services.study_review_drafts import _draft_path, _read_record
from novelfinder.services.safe_io import atomic_write_json

PROTOCOL = "study_approval_integrity_v1"
MAX_CASES = 2000
MAX_RECEIPTS = 2500
MAX_ISSUES = 50
MAX_RECEIPT_BYTES = 40_000


def _validate_receipt(path: Path, source_path: Path, digest: str, index: int, row: dict) -> tuple[str, str]:
    """Return status and reason for this *exact* source/version/row."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_RECEIPT_BYTES:
        return "invalid", "unsafe_or_oversized_receipt"
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return "invalid", "corrupted_receipt_json"
    except (OSError, UnicodeError):
        return "invalid", "unreadable_receipt"
    if not isinstance(receipt, dict):
        return "invalid", "malformed_receipt"
    decision = receipt.get("decision")
    if decision not in ("approved_reference", "rejected"):
        return "invalid", "invalid_decision"
    if (receipt.get("source_path") != str(source_path)
            or receipt.get("source_sha256") != digest):
        return "invalid", "source_version_mismatch"
    if (type(receipt.get("row_index")) is not int
            or receipt["row_index"] != index
            or receipt.get("timestamp") != str(row.get("timestamp") or "")
            or receipt.get("chinese") != str(row.get("zh") or "")):
        return "invalid", "source_row_mismatch"
    validate = getattr(_study, "_valid_study_decision", None)
    valid = (validate(receipt, row, digest, index) if callable(validate)
             else receipt.get("human_reviewed") is True and "automatic_evidence" not in receipt)
    if (not valid
            or receipt.get("dubbing_authorized") is not False
            or receipt.get("publication_authorized") is not False
            or receipt.get("training_performed") is not False):
        return "invalid", "unsafe_review_flags"
    pt, en = receipt.get("portuguese"), receipt.get("english")
    if (not isinstance(pt, str) or pt.strip() != pt or len(pt) > 2000
            or not isinstance(en, str) or en.strip() != en or len(en) > 2000):
        return "invalid", "invalid_translated_text"
    if decision == "approved_reference" and (not pt or not en or not row.get("zh")):
        return "invalid", "incomplete_approval"
    revision = receipt.get("draft_revision")
    if revision is not None and (
        not isinstance(revision, str) or len(revision) != 64
        or any(ch not in "0123456789abcdef" for ch in revision)
    ):
        return "invalid", "invalid_revision"
    try:
        draft = _read_record(_draft_path(source_path.parents[4], digest, index),
                             source_path, digest, index)
    except json.JSONDecodeError:
        return "invalid", "corrupted_draft_json"
    except (OSError, ValueError, TypeError, UnicodeError):
        return "invalid", "unreadable_draft"
    if draft is None:
        if revision is not None or decision == "approved_reference":
            return "invalid", "missing_approved_draft"
    elif draft[1] != revision:
        return "invalid", "draft_version_mismatch"
    elif draft[0]["pt"] != pt or draft[0]["en"] != en:
        return "invalid", "draft_text_mismatch"
    return ("valid_approved", "verified") if decision == "approved_reference" else ("valid_rejected", "verified")


def audit_study_approvals(root: str | Path) -> dict:
    """Full local inventory within explicit resource bounds; fail closed.

    No report is written by this function, including in the Streamlit panel.
    """
    root = Path(root).resolve()
    library = root / "data/learning/source_films"
    decisions = root / "data/learning/study_review_decisions"
    report = {
        "protocol": PROTOCOL, "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "complete": True, "sources_found": 0, "sources_checked": 0,
        "cases_checked": 0, "pending": 0, "valid_approved": 0,
        "valid_rejected": 0, "invalid_receipts": 0, "orphan_receipts": 0,
        "source_errors": 0, "uninspected_receipts": 0, "issues": [],
        "automatic_approval": False, "training_performed": False,
        "dubbing_authorized": False, "publication_authorized": False,
        "decisions_modified": False,
    }

    def issue(source: str, row_index: int | None, reason: str):
        if len(report["issues"]) < MAX_ISSUES:
            report["issues"].append({
                "source": str(source)[:120], "row_index": row_index,
                "reason": reason,
            })

    sources = sorted(library.glob("*/licensed_study_candidates_*.json"))
    report["sources_found"] = len(sources)
    if len(sources) > MAX_STUDY_SOURCES:
        report["complete"] = False
        issue("", None, "source_limit_reached")
    inspected = set()
    seen_receipts = set()
    for source_file in sources[:MAX_STUDY_SOURCES]:
        try:
            if source_file.is_symlink():
                raise ValueError("symlink_source")
            canonical, digest, rows = _source(root, source_file)
            report["sources_checked"] += 1
        except (OSError, ValueError, TypeError, KeyError, UnicodeError):
            report["source_errors"] += 1
            report["complete"] = False
            issue(source_file.name, None, "unreadable_or_invalid_source")
            continue
        if len(rows) > 5000:
            report["complete"] = False
            issue(source_file.name, None, "source_row_limit_reached")
        for index, row in enumerate(rows[:5000]):
            if report["cases_checked"] >= MAX_CASES:
                report["complete"] = False
                issue("", None, "case_limit_reached")
                break
            report["cases_checked"] += 1
            path = _decision_path(root, digest, index)
            # Identify every expected receipt, even when its JSON is malformed.
            inspected.add(path)
            if not isinstance(row, dict):
                report["invalid_receipts"] += 1
                issue(source_file.name, index, "invalid_source_row")
            elif not path.exists() and not path.is_symlink():
                report["pending"] += 1
            else:
                status, reason = _validate_receipt(path, canonical, digest, index, row)
                if status == "valid_approved":
                    report["valid_approved"] += 1
                    seen_receipts.add(path)
                elif status == "valid_rejected":
                    report["valid_rejected"] += 1
                    seen_receipts.add(path)
                else:
                    report["invalid_receipts"] += 1
                    issue(source_file.name, index, reason)
        if report["cases_checked"] >= MAX_CASES:
            break

    if decisions.is_symlink():
        report["complete"] = False
        report["source_errors"] += 1
        issue("study_review_decisions", None, "unsafe_decision_directory")
    else:
        receipts = sorted(decisions.glob("*.json"))
        if len(receipts) > MAX_RECEIPTS:
            report["complete"] = False
            report["uninspected_receipts"] = len(receipts) - MAX_RECEIPTS
            issue("study_review_decisions", None, "receipt_limit_reached")
        for path in receipts[:MAX_RECEIPTS]:
            if path in inspected:
                continue
            report["orphan_receipts"] += 1
            issue(path.name, None, "orphan_or_unscanned_receipt")

    return report


def write_study_approval_audit(root: str | Path) -> dict:
    """Store only a diagnostic summary; never mutate human review evidence."""
    root = Path(root).resolve()
    result = audit_study_approvals(root)
    atomic_write_json(
        root / "data/learning/study_approval_audit_latest.json", result,
    )
    return result


if __name__ == "__main__":
    result = write_study_approval_audit(Path(__file__).resolve().parents[2])
    print(json.dumps({
        key: value for key, value in result.items()
        if key not in ("issues",)
    }, ensure_ascii=False))
