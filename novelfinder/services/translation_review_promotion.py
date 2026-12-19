"""Guarded promotion and rollback of reviewed translation candidates.

Promotes only after a distinct explicit approval and conservative validation.
Never touches dubbing files: stale downstream artifacts are blocked by a marker.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from novelfinder.services.safe_io import atomic_write_json


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _validated(candidate, original):
    from novelfinder.services.subtitle_quality import (
        has_blocking_quality_issue, source_contexts_by_id, translation_quality_issues,
    )
    from novelfinder.services.translation_review_signals import review_signals
    old = json.loads(Path(original).read_text(encoding="utf-8-sig"))
    new = json.loads(Path(candidate).read_text(encoding="utf-8-sig"))
    if not isinstance(old, dict) or not isinstance(new, dict):
        raise ValueError("DOCUMENT_INVALID")
    src = old.get("segments")
    dst = new.get("segments")
    if not isinstance(src, list) or not isinstance(dst, list) or len(src) != len(dst):
        raise ValueError("SEGMENT_COUNT_CHANGED")
    if old.get("source_language") != new.get("source_language") or old.get("target_language") != new.get("target_language"):
        raise ValueError("LANGUAGE_CHANGED")
    changed = []
    target = str(old.get("target_language") or "")
    contexts = source_contexts_by_id(src)
    for a, b in zip(src, dst):
        if not isinstance(a, dict) or not isinstance(b, dict) or a.get("id") != b.get("id") or a.get("text") != b.get("text"):
            raise ValueError("SOURCE_SEGMENT_CHANGED")
        if a.get("translated_text") != b.get("translated_text"):
            if not str(b.get("translated_text") or "").strip():
                raise ValueError("EMPTY_TRANSLATION")
            source_text = str(a.get("text") or "")
            translated_text = str(b.get("translated_text") or "")
            context = contexts.get(int(a["id"]), {})
            warnings = review_signals(
                source_text, translated_text, target_language=target,
                context_before=context.get("before", ""), context_after=context.get("after", ""),
            )
            quality_issues = translation_quality_issues(
                source_text, translated_text, target_language=target,
                context_before=context.get("before", ""), context_after=context.get("after", ""),
            )
            if has_blocking_quality_issue([*quality_issues, *warnings]):
                raise ValueError("QUALITY_BLOCKER")
            changed.append(int(a["id"]))
    if len(changed) != 1:
        raise ValueError("REQUIRE_ONE_REVIEWED_SEGMENT")
    return old, new, changed[0]


def promote_reviewed(*, original_path, candidate_path, audit_path, approval_text, expected_source_hash,
                     archive_directory):
    """Fail closed; caller must explicitly type PROMOVER to authorize."""
    if approval_text != "PROMOVER":
        raise ValueError("EXPLICIT_APPROVAL_REQUIRED")
    original = Path(original_path)
    candidate = Path(candidate_path)
    archive = Path(archive_directory)
    if not original.is_file() or not candidate.is_file() or not Path(audit_path).is_file():
        raise ValueError("SOURCE_OR_CANDIDATE_MISSING")
    audit = json.loads(Path(audit_path).read_text(encoding="utf-8-sig"))
    if audit.get("candidate") != str(candidate) or audit.get("original_path") != str(original):
        raise ValueError("AUDIT_PATH_MISMATCH")
    if audit.get("source_sha256") != expected_source_hash or _sha(original) != expected_source_hash:
        raise ValueError("ORIGINAL_CHANGED")
    old, new, segment_id = _validated(candidate, original)
    if segment_id != audit.get("segment_id"):
        raise ValueError("SEGMENT_MISMATCH")
    # Candidate remains blocked from automatic use, even after promotion.
    if new.get("safe_for_full_dubbing") is not False or not new.get("requires_revalidation"):
        raise ValueError("CANDIDATE_NOT_QUARANTINED")
    # A staged promotion creates a reviewed copy. The original is deliberately
    # NOT replaced while the live Streamlit app and checkpoints may reference it.
    archive.mkdir(parents=True, exist_ok=True)
    tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = f"segment_{segment_id}_{tag}_{expected_source_hash[:12]}"
    backup = archive / f"{base}.original.json"
    promoted = archive / f"{base}.reviewed.json"
    marker = archive / f"{base}.stale_downstream.json"
    if any(x.exists() for x in (backup, promoted, marker)):
        raise ValueError("VERSION_COLLISION")
    shutil.copy2(original, backup)
    shutil.copy2(candidate, promoted)
    if _sha(backup) != expected_source_hash:
        raise ValueError("BACKUP_VERIFICATION_FAILED")
    info = {"status":"PROMOTED_TO_ISOLATED_REVIEWED_VERSION",
            "original_path":str(original), "original_hash":expected_source_hash,
            "backup_path":str(backup), "reviewed_path":str(promoted),
            "segment_id":segment_id, "source_unchanged":_sha(original)==expected_source_hash,
            "downstream_stale":True, "requires_revalidation":True,
            "dubbing_authorized":False, "publication_authorized":False,
            "applied_to_live_project":False}
    atomic_write_json(marker, info, indent=2)
    return info


def restore_review_archive(marker_path, *, expected_original_hash):
    """Rollback staged review by verifying source, never touching running jobs."""
    info = json.loads(Path(marker_path).read_text(encoding="utf-8-sig"))
    if info.get("applied_to_live_project") is not False:
        raise ValueError("LIVE_RESTORE_UNSUPPORTED")
    if _sha(info["original_path"]) != expected_original_hash or expected_original_hash != info.get("original_hash"):
        raise ValueError("LIVE_SOURCE_CHANGED")
    if _sha(info["backup_path"]) != expected_original_hash:
        raise ValueError("BACKUP_CHANGED")
    # Nothing was changed in live project, so restoration is a no-op.
    return {"status":"LIVE_SOURCE_ALREADY_ORIGINAL", "original_unchanged":True}
