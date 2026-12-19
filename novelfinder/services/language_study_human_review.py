"""Human or independently evaluated decisions on local subtitle examples.

Evidence is versioned, stored outside production translation checkpoints and
never used as an automatic dubbing or publishing approval.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services.independent_review_evidence import valid_study_review

MAX_STUDY_SOURCES = 20


def _source(root, file_path, *, include_screen_digest=False):
    base = (Path(root).resolve() / "data" / "learning" / "source_films").resolve()
    path = Path(file_path).resolve()
    if not path.is_relative_to(base) or not path.name.startswith("licensed_study_candidates_") or path.suffix != ".json":
        raise ValueError("INVALID_STUDY_SOURCE_PATH")
    if not path.is_file() or path.stat().st_size > 1_000_000:
        raise ValueError("INVALID_STUDY_SOURCE")
    raw = path.read_bytes()
    if len(raw) > 1_000_000:
        raise ValueError("INVALID_STUDY_SOURCE")
    payload = json.loads(raw.decode("utf-8-sig"))
    if (not isinstance(payload, dict) or payload.get("purpose") != "language_study_candidates_only"
            or not isinstance(payload.get("candidates"), list)):
        raise ValueError("INVALID_STUDY_PROVENANCE")
    result = path, hashlib.sha256(raw).hexdigest(), payload["candidates"]
    if include_screen_digest:
        # Bind source and quality report to one read, even during an update.
        screen = hashlib.sha256(b"language-study-screen-v2:")
        screen.update(raw)
        return (*result, screen.hexdigest())
    return result


def _decision_path(root, digest, index):
    return Path(root).resolve() / "data" / "learning" / "study_review_decisions" / f"{digest}_{index}.json"


def _independent_model(evidence):
    """Reject a known generator acting as its own reviewer, including imports."""
    if not isinstance(evidence, dict):
        return False
    model = evidence.get("reviewer_model")
    generators = evidence.get("generator_models")
    return (isinstance(model, str) and bool(model.strip())
            and isinstance(generators, list)
            and all(isinstance(g, str) and g.strip().casefold() != model.strip().casefold()
                    for g in generators))


def _valid_study_decision(record, row, digest, index):
    if record.get("human_reviewed") is True:
        return "automatic_evidence" not in record
    try:
        if not (_independent_model(record.get("automatic_evidence"))
                and valid_study_review(record, row, digest, index)):
            return False
        if record.get("decision") == "approved_reference":
            from novelfinder.services.translation_review_signals import review_signals
            source = str(row.get("zh") or "")
            return not (review_signals(source, record["portuguese"], target_language="pt-BR")
                        or review_signals(source, record["english"], target_language="en-US"))
        return record.get("decision") == "rejected"
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return False


def list_study_cases(root, *, limit=100):
    directory = Path(root).resolve() / "data" / "learning" / "source_films"
    rows = []
    for candidate_file in sorted(directory.glob("*/licensed_study_candidates_*.json"))[:MAX_STUDY_SOURCES]:
        try:
            path, digest, candidates, screened_digest = _source(
                root, candidate_file, include_screen_digest=True
            )
            quality_path = path.with_name("study_quality_" + screened_digest[:16] + ".json")
            quality = json.loads(quality_path.read_text(encoding="utf-8")) if quality_path.exists() else {}
            warnings_by_row = {
                warning["index"]: warning.get("warnings") or []
                for warning in quality.get("review_queue", [])
                if isinstance(warning, dict) and type(warning.get("index")) is int
            }
            for index, row in enumerate(candidates[:5000]):
                if not isinstance(row, dict):
                    continue
                decision_file = _decision_path(root, digest, index)
                decision = {}
                if decision_file.exists() or decision_file.is_symlink():
                    decision = {"decision": "invalid_receipt"}
                    if (not decision_file.is_symlink() and decision_file.is_file()
                            and decision_file.stat().st_size <= 40_000):
                        try:
                            receipt = json.loads(decision_file.read_text(encoding="utf-8"))
                        except (OSError, ValueError):
                            receipt = None
                        if (isinstance(receipt, dict) and receipt.get("source_path") == str(path)
                                and receipt.get("source_sha256") == digest
                                and type(receipt.get("row_index")) is int and receipt["row_index"] == index
                                and _valid_study_decision(receipt, row, digest, index)):
                            decision = receipt
                rows.append({
                    "source_path": str(path), "source_sha256": digest,
                    "row_index": index, "timestamp": str(row.get("timestamp") or ""),
                    "zh": str(row.get("zh") or ""), "en": str(row.get("en") or ""),
                    "pt-BR": str(row.get("pt-BR") or ""),
                    "decision": str(decision.get("decision") or "pending"),
                    "warnings": warnings_by_row.get(index, []),
                })
                if len(rows) >= max(1, min(int(limit), 200)):
                    return rows
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return rows


def decide_study_case(root, *, source_path, source_sha256, row_index,
                      decision, portuguese, english, expected_draft_revision,
                      reviewer="human_ui", automatic_evidence=None):
    """Record a decision only against the exact observed draft revision.

    An explicit None means that the reviewer observed no draft. It may be
    used to reject a source, but approval requires a saved, current draft.
    The old legacy_no_draft_check bypass is intentionally unsupported.
    """
    automatic = reviewer == "independent_ai"
    if (decision not in {"approved_reference", "rejected"}
            or (not automatic and reviewer != "human_ui")
            or automatic != (automatic_evidence is not None)):
        raise ValueError("HUMAN_REVIEW_REQUIRED")
    path, digest, candidates = _source(root, source_path)
    if digest != str(source_sha256):
        raise ValueError("STUDY_SOURCE_CHANGED")
    if type(row_index) is not int or row_index < 0 or row_index >= len(candidates):
        raise ValueError("INVALID_STUDY_INDEX")
    source_row = candidates[row_index]
    if not isinstance(source_row, dict):
        raise ValueError("INVALID_STUDY_ROW")
    pt, en = str(portuguese or "").strip(), str(english or "").strip()
    if len(pt) > 2000 or len(en) > 2000 or (decision == "approved_reference" and (not pt or not en or not source_row.get("zh"))):
        raise ValueError("INVALID_STUDY_EDIT")
    target = _decision_path(root, digest, row_index)
    from novelfinder.services.study_review_drafts import (
        _draft_path, _read_record, _exclusive_draft_lock,
    )
    if expected_draft_revision is not None and (
        not isinstance(expected_draft_revision, str)
        or len(expected_draft_revision) != 64
        or any(c not in "0123456789abcdef" for c in expected_draft_revision)
    ):
        raise ValueError("INVALID_STUDY_DECISION_DRAFT_REVISION")
    record = {
        "source_path": str(path), "source_sha256": digest,
        "row_index": row_index, "timestamp": str(source_row.get("timestamp") or ""),
        "chinese": str(source_row.get("zh") or ""),
        "portuguese": pt, "english": en,
        "decision": decision, "human_reviewed": not automatic,
        "reviewed_at_utc": datetime.now(timezone.utc).isoformat(),
        "dubbing_authorized": False, "publication_authorized": False,
        "training_performed": False,
    }
    if automatic:
        record["automatic_evidence"] = deepcopy(automatic_evidence)
        if not _valid_study_decision(record, source_row, digest, row_index):
            raise ValueError("INVALID_AUTOMATIC_STUDY_EVIDENCE")
    with _exclusive_draft_lock(_draft_path(root, digest, row_index)):
        if target.exists() or target.is_symlink():
            raise ValueError("STUDY_DECISION_ALREADY_RECORDED")
        draft = _read_record(_draft_path(root, digest, row_index), path, digest, row_index)
        actual = draft[1] if draft else None
        if actual != expected_draft_revision:
            raise ValueError("STUDY_DECISION_STALE_DRAFT")
        if decision == "approved_reference" and draft is None:
            raise ValueError("STUDY_DECISION_SAVED_DRAFT_REQUIRED")
        if draft is not None and (draft[0]["pt"] != pt or draft[0]["en"] != en):
            raise ValueError("STUDY_DECISION_UNSAVED_EDIT")
        latest_path, latest_digest, _ = _source(root, source_path)
        if latest_path != path or latest_digest != digest:
            raise ValueError("STUDY_SOURCE_CHANGED")
        record["draft_revision"] = draft[1] if draft else None
        if len(json.dumps(record, ensure_ascii=False, indent=2).encode("utf-8")) > 40_000:
            raise ValueError("STUDY_RECEIPT_TOO_LARGE")
        atomic_write_json(target, record)
    return {"decision": decision, "receipt": str(target), "approved_for_dubbing": False}


def approved_study_references(root):
    """Use only approvals whose exact saved draft and source still verify.

    This is a fail-closed READ path: missing/changed receipts or drafts are
    ignored, never repaired, promoted, or used as translation-memory examples.
    """
    from novelfinder.services.study_review_drafts import _draft_path, _read_record

    results = []
    for item in list_study_cases(root, limit=200):
        if item["decision"] != "approved_reference":
            continue
        file = _decision_path(root, item["source_sha256"], item["row_index"])
        try:
            if file.is_symlink() or not file.is_file() or file.stat().st_size > 40_000:
                continue
            evidence = json.loads(file.read_text(encoding="utf-8"))
            if not isinstance(evidence, dict):
                continue
            path, digest, rows = _source(root, item["source_path"])
            index = item["row_index"]
            if type(index) is not int or not 0 <= index < len(rows):
                continue
            source_row = rows[index]
            if not isinstance(source_row, dict):
                continue
            if (evidence.get("source_path") != str(path)
                    or evidence.get("source_sha256") != digest
                    or type(evidence.get("row_index")) is not int
                    or evidence["row_index"] != index
                    or evidence.get("chinese") != str(source_row.get("zh") or "")
                    or evidence.get("timestamp") != str(source_row.get("timestamp") or "")
                    or evidence.get("decision") != "approved_reference"
                    or not _valid_study_decision(evidence, source_row, digest, index)
                    or evidence.get("dubbing_authorized") is not False
                    or evidence.get("publication_authorized") is not False
                    or evidence.get("training_performed") is not False):
                continue
            pt, en = evidence.get("portuguese"), evidence.get("english")
            if (not isinstance(pt, str) or not pt or pt.strip() != pt
                    or not isinstance(en, str) or not en or en.strip() != en):
                continue
            revision = evidence.get("draft_revision")
            if (not isinstance(revision, str) or len(revision) != 64
                    or any(c not in "0123456789abcdef" for c in revision)):
                continue
            draft = _read_record(_draft_path(root, digest, index), path, digest, index)
            if (draft is None or draft[1] != revision
                    or draft[0]["pt"] != pt or draft[0]["en"] != en):
                continue
            results.append({k: evidence[k] for k in (
                "chinese", "portuguese", "english", "source_sha256", "row_index",
            )})
        except (OSError, ValueError, KeyError, TypeError, UnicodeError):
            continue
    return results
