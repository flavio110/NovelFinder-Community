"""Display and revalidate translations without rewriting saved artifacts."""
from __future__ import annotations
import hashlib
import json
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

SAVED_QUALITY_REVISION = 2

_DEFAULTS: dict[str, Any] = {
    "coverage_percent": 0.0,
    "source_segment_count": 0,
    "segment_count": 0,
    "needs_review_count": 0,
    "dubbable_count": 0,
    "blocking_review_count": 0,
    "repair_segment_count": 0,
    "original_fallback_count": 0,
    "legacy_import_count": 0,
    "new_segments_translated": 0,
    "translation_status": "",
    "translation_mode": "",
    "pause_reason": "",
    "safe_for_full_dubbing": False,
    "translation_content_fingerprint": "",
    "translation_quality_version": "",
    "translation_diagnostics": {},
}


def normalize_translation_artifacts(data: Optional[dict]) -> dict:
    """*data* with every known counter defaulted and extras preserved; {} when
    there is no translation, so app.py's `if translated_artifacts:` stays false."""
    if not isinstance(data, dict) or not data:
        return {}
    result = dict(_DEFAULTS, translation_diagnostics={})
    result.update(data)
    _apply_saved_quality_revalidation(result)
    return result


@lru_cache(maxsize=48)
def _saved_quality_revalidation(
    json_path: str,
    file_size: int,
    modified_ns: int,
    quality_version: str,
    content_sha256: str,
) -> dict[str, Any]:
    from novelfinder.services.subtitle_quality import (
        has_blocking_quality_issue,
        source_contexts_by_id,
        translation_quality_issues,
    )

    # A transient read failure must not become a cached quality decision.
    raw = Path(json_path).read_bytes()
    if len(raw) != file_size or hashlib.sha256(raw).hexdigest() != content_sha256:
        raise ValueError("Translation changed during revalidation")
    payload = json.loads(raw.decode("utf-8-sig"))
    del raw
    rows = payload.get("segments") if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or not rows:
        return {"performed": True, "read_error": True, "blocking_ids": [], "warning_count": 0}
    target_language = str(payload.get("target_language") or "") if isinstance(payload, dict) else ""
    source_language = str(payload.get("source_language") or "") if isinstance(payload, dict) else ""
    if any(not isinstance(row, dict) for row in rows):
        return {"performed": True, "read_error": True, "blocking_ids": [], "warning_count": 0}
    try:
        identifiers = [int(row.get("id", index)) for index, row in enumerate(rows, 1)]
    except (ValueError, TypeError, OverflowError):
        return {"performed": True, "read_error": True, "blocking_ids": [], "warning_count": 0}
    if len(set(identifiers)) != len(identifiers) or min(identifiers) < 1:
        return {"performed": True, "read_error": True, "blocking_ids": [], "warning_count": 0}
    decision = str(payload.get("translation_decision") or "").casefold() if isinstance(payload, dict) else ""
    header_valid = bool(
        isinstance(payload, dict) and target_language.strip()
        and str(payload.get("source_transcript_fingerprint") or "").strip()
        and decision in {"accepted", "rejected"}
        and type(payload.get("segment_count")) is int and payload["segment_count"] == len(rows)
        and all(type(row.get("id")) is int for row in rows)
    )
    accepted_count = 0
    excluded_count = 0
    source_contexts = source_contexts_by_id(rows)

    blocking_ids: list[int] = []
    warning_count = 0
    issue_counts: dict[str, int] = {}
    for index, row in enumerate(rows, start=1):
        segment_id = identifiers[index - 1]
        acceptance = str(row.get("acceptance_status") or "").casefold()
        if acceptance == "excluded":
            from novelfinder.services.translation_source_recovery import is_evidence_backed_exclusion
            if is_evidence_backed_exclusion(row):
                excluded_count += 1
                continue
        raw_issues = row.get("quality_issues") or []
        issues = [str(item).strip() for item in raw_issues if str(item).strip()] if isinstance(raw_issues, list) else [str(raw_issues).strip()]
        source_text = str(row.get("text") or row.get("source_text") or "").strip()
        translated_text = str(row.get("translated_text") or row.get("tts_text") or "").strip()
        if source_text and translated_text and target_language:
            # Saved caption quality must use the same validated display interval
            # as SRT generation while leaving source/audio timings untouched.
            from novelfinder.services.translation import caption_display_interval
            display_interval = caption_display_interval(row)
            if display_interval is None:
                if row.get("caption_start") is not None or row.get("caption_end") is not None:
                    issues.append("caption_display_timing_invalid")
                try:
                    duration = max(0.25, float(row.get("end")) - float(row.get("start")))
                except (TypeError, ValueError):
                    duration = None
            else:
                duration = max(0.25, display_interval[1] - display_interval[0])
            context = source_contexts.get(segment_id, {})
            current_issues = translation_quality_issues(
                source_text,
                translated_text,
                target_language=target_language,
                duration=duration,
                context_before=context.get("before", ""),
                context_after=context.get("after", ""),
            )
            if source_text == translated_text and source_language.casefold() == target_language.casefold():
                current_issues = [
                    issue for issue in current_issues
                    if str(issue or "").casefold() != "texto de destino idêntico ao original"
                ]
            issues.extend(current_issues)
            issues = list(dict.fromkeys(issue for issue in issues if issue))
        for issue in issues:
            if issue:
                category = issue.split("(", 1)[0].strip()
                issue_counts[category] = issue_counts.get(category, 0) + 1
        blocked = has_blocking_quality_issue(issues) or str(row.get("translation_status") or "").casefold() in {"needs_review", "blocked"}
        # These are deterministic counters. Semantic evidence is checked independently.
        if acceptance and acceptance != "accepted":
            blocked = True
        if header_valid and (acceptance != "accepted" or not source_text or not translated_text):
            blocked = True
        if blocked:
            blocking_ids.append(segment_id)
        else:
            if acceptance == "accepted" and source_text and translated_text:
                accepted_count += 1
            if issues:
                warning_count += 1

    return {
        "header_valid": header_valid,
        "translation_decision": decision,
        "content_sha256": content_sha256,
        "accepted_count": accepted_count,
        "excluded_count": excluded_count,
        "rejected_count": len(blocking_ids),
        "performed": True,
        "read_error": False,
        "quality_version": quality_version,
        "segment_count": len(rows),
        "blocking_ids": sorted(set(blocking_ids)),
        "warning_count": warning_count,
        "issue_counts": dict(sorted(issue_counts.items())),
    }


def _apply_saved_quality_revalidation(artifacts: dict[str, Any]) -> None:
    json_path_value = str(artifacts.get("json_path") or "").strip()
    if not json_path_value:
        return
    path = Path(json_path_value)
    from novelfinder.services.subtitle_quality import TRANSLATION_QUALITY_VERSION

    def stamp():
        stat = path.stat()
        return stat.st_size, stat.st_mtime_ns, stat.st_ino, stat.st_dev

    try:
        before = stamp()
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if stamp() != before:
            raise ValueError("Translation changed while hashing")
        summary = _saved_quality_revalidation(
            str(path.resolve()), before[0], before[1], TRANSLATION_QUALITY_VERSION, digest,
        )
        if stamp() != before or not summary.get("performed"):
            raise ValueError("Unstable translation")
    except (OSError, ValueError, OverflowError, TypeError, RecursionError):
        _mark_quality_unverified(artifacts)
        return
    diagnostics_value = artifacts.get("translation_diagnostics")
    diagnostics = dict(diagnostics_value) if isinstance(diagnostics_value, dict) else {}
    diagnostics["saved_quality_revalidation"] = deepcopy(summary)
    artifacts["translation_diagnostics"] = diagnostics
    if summary.get("read_error"):
        _mark_quality_unverified(artifacts)
        return

    current_ids = set(summary.get("blocking_ids") or [])
    persisted_ids = set()
    for value in artifacts.get("blocking_ids") or []:
        try:
            persisted_ids.add(int(value))
        except (TypeError, ValueError):
            continue
    blocker_count = max(
        int(artifacts.get("blocking_review_count") or 0),
        int(artifacts.get("repair_segment_count") or 0),
        int(artifacts.get("rejected_count") or 0),
        len(current_ids | persisted_ids),
    )
    # Never promote a rejected artifact on the strength of display counters.
    artifacts["safe_for_full_dubbing"] = bool(
        artifacts.get("safe_for_full_dubbing") is True
        and summary["header_valid"] and summary["translation_decision"] == "accepted"
        and not blocker_count and not artifacts.get("quality_revalidation_error")
        and summary["accepted_count"] > 0
        and summary["accepted_count"] + summary["excluded_count"] == summary["segment_count"]
    )
    artifacts.update({
        "blocking_review_count": blocker_count,
        "repair_segment_count": blocker_count,
        "needs_review_count": max(int(artifacts.get("needs_review_count") or 0), blocker_count),
        "blocking_ids": sorted(persisted_ids | current_ids),
        "warning_review_count": int(summary.get("warning_count") or 0),
        "rejected_count": blocker_count,
        "accepted_count": min(summary["accepted_count"], max(0, summary["segment_count"] - blocker_count)),
    })


def _mark_quality_unverified(artifacts: dict[str, Any]) -> None:
    diagnostics = artifacts.get("translation_diagnostics")
    if isinstance(diagnostics, dict):
        diagnostics = dict(diagnostics)
        diagnostics.pop("saved_quality_revalidation", None)
        artifacts["translation_diagnostics"] = diagnostics
    artifacts["safe_for_full_dubbing"] = False
    artifacts["quality_revalidation_error"] = "translation_json_unreadable"
    artifacts["blocking_review_count"] = max(1, int(artifacts.get("blocking_review_count") or 0))
    artifacts["repair_segment_count"] = max(1, int(artifacts.get("repair_segment_count") or 0))
    artifacts["needs_review_count"] = max(1, int(artifacts.get("needs_review_count") or 0))


def translation_matches_review(artifacts: Optional[dict], review: dict) -> bool:
    """An interrupted refresh must never pair a decision with another file."""
    if not artifacts or artifacts.get("quality_revalidation_error") or not review:
        return False
    diagnostics = artifacts.get("translation_diagnostics")
    if not isinstance(diagnostics, dict):
        return False
    summary = diagnostics.get("saved_quality_revalidation")
    if not isinstance(summary, dict) or summary.get("read_error"):
        return False
    digest = summary.get("content_sha256")
    return bool(digest and digest == review.get("translation_sha256"))


def translation_review_display_counters(artifacts: dict, review: dict) -> dict:
    """Keep pending media evidence separate from actual segment rejections."""
    def _count(data: dict, field: str) -> int:
        try:
            return max(0, int(data.get(field) or 0))
        except (TypeError, ValueError, OverflowError):
            return 0

    reason = str(review.get("semantic_review_reason") or "")
    media_pending = reason == "TRANSLATION_SOURCE_MEDIA_VERIFICATION_REQUIRED"
    source_blocked = reason.startswith("TRANSLATION_SOURCE_")
    if source_blocked:
        saved = artifacts.get("translation_diagnostics")
        saved = saved if isinstance(saved, dict) else {}
        checked = saved.get("saved_quality_revalidation") or {}
        if isinstance(checked, dict) and checked.get("header_valid") and not checked.get("read_error"):
            artifacts = checked
    return {
        "media_verification_required": media_pending,
        "source_evidence_pending": source_blocked,
        "accepted_count": _count(artifacts if source_blocked else review, "accepted_count" if source_blocked else "machine_accepted_count"),
        "rejected_count": _count(artifacts if source_blocked else review, "rejected_count" if source_blocked else "machine_rejected_count"),
    }


def translation_review_decision_label(review: dict, *, accepted: bool) -> str:
    """Keep a global source-evidence block distinct from a segment rejection."""
    reason = str((review or {}).get("semantic_review_reason") or "")
    if reason.startswith("TRANSLATION_SOURCE_"):
        return "PENDENTE"
    return "ACEITA" if accepted else "REJEITADA"


def normalized_translation_quality(artifacts: Optional[dict]) -> dict:
    return translation_quality_display(normalize_translation_artifacts(artifacts))


def translation_quality_display(artifacts: dict) -> dict:
    """Use one immediately preceding normalization for the same render."""
    needs_review = int(artifacts.get("needs_review_count") or 0)
    blocker_count = int(artifacts.get("blocking_review_count") or artifacts.get("repair_segment_count") or 0)
    pending_count = int(artifacts.get("original_fallback_count") or 0)
    loop_count = int(artifacts.get("loop_count") or 0)
    return {
        "coverage_percent": float(artifacts.get("coverage_percent") or 0.0),
        "blocker_count": blocker_count,
        "loop_count": loop_count,
        "warning_review_count": int(artifacts.get("warning_review_count", max(0, needs_review - blocker_count)) or 0),
        "pending_count": pending_count,
        "safe_for_full_dubbing": bool(artifacts.get("safe_for_full_dubbing"))
        and not blocker_count and artifacts.get("runtime_safe_for_full_dubbing") is not False
        and not artifacts.get("source_media_verification_required")
        and not artifacts.get("source_evidence_verification_required"),
        "source_media_verification_required": bool(artifacts.get("source_media_verification_required")),
        "source_evidence_verification_required": bool(artifacts.get("source_evidence_verification_required")),
    }
