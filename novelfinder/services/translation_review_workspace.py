"""Isolated, versioned human-review proposals for any NovelFinder video.

Never overwrites a translation in-place. Approved edits create a new candidate
artifact and preserve the exact source bytes for audit and rollback.
"""
from __future__ import annotations
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from novelfinder.services.safe_io import atomic_write_json


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def proposals_for_video(root, video_id, *, limit=100):
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,50}", str(video_id)):
        return []
    folder = Path(root) / "data" / "diagnostics" / "translation_review"
    items = []
    for path in sorted(folder.glob(f"{video_id}_segment_*_local_suggestion.json"))[:min(max(0, limit), 200)]:
        try:
            record = _read(path)
            if record.get("segment_id") is None:
                continue
            proposal = record.get("suggestion") or {}
            if proposal.get("status") != "suggestion_pending_human_approval":
                continue
            items.append({"segment_id": record["segment_id"],
                          "suggestion": str(proposal.get("suggestion") or ""),
                          "asr": str((record.get("asr") or {}).get("text") or ""),
                          "file_path": str(path)})
        except (OSError, ValueError, TypeError):
            continue
    return items


def save_edited_candidate(*, translation_path, proposal_path, revision_dir,
                          corrected_text, expected_translation_hash):
    """Create a separate candidate; NEVER authorize media, dubbing or publication."""
    source = Path(translation_path)
    proposal = _read(proposal_path)
    segment_id = proposal.get("segment_id")
    corrected_text = str(corrected_text or "").strip()
    if type(segment_id) is not int or not corrected_text or len(corrected_text) > 1800:
        raise ValueError("INVALID_EDIT")
    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != str(expected_translation_hash):
        raise ValueError("TRANSLATION_HASH_CHANGED")
    doc = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(doc, dict) or not isinstance(doc.get("segments"), list):
        raise ValueError("TRANSLATION_FORMAT_INVALID")
    matches = [row for row in doc["segments"] if isinstance(row, dict) and row.get("id") == segment_id]
    if len(matches) != 1:
        raise ValueError("SEGMENT_NOT_UNIQUE")
    previous = str(matches[0].get("translated_text") or "")
    if previous == corrected_text:
        raise ValueError("UNCHANGED_EDIT")
    matches[0]["translated_text"] = corrected_text
    matches[0]["translation_status"] = "needs_review"
    # The original machine verdict belongs to the previous text. A candidate
    # must remain closed even when source files are present beside its copy.
    matches[0]["acceptance_status"] = "pending_revalidation"
    matches[0]["semantic_judge_status"] = "pending"
    matches[0]["quality_issues"] = ["manual_revision_requires_revalidation"]
    matches[0].pop("tts_text", None)
    doc["safe_for_full_dubbing"] = False
    doc["translation_status"] = "needs_review"
    doc["requires_revalidation"] = True
    doc["translation_decision"] = "pending_revalidation"
    doc["semantic_review_approved"] = False
    doc["automatic_quality_accepted"] = False
    doc["automatic_dubbing_authorized"] = False
    doc["translation_content_fingerprint"] = ""
    doc["needs_review_count"] = max(1, int(doc.get("needs_review_count") or 0))
    folder = Path(revision_dir)
    if source.resolve() == folder.resolve() or folder.resolve() == source.parent.resolve():
        raise ValueError("REVISION_DIRECTORY_MUST_BE_ISOLATED")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    suffix = f"{segment_id}_{stamp}_{digest[:10]}"
    candidate = folder / f"candidate_{suffix}.json"
    if candidate.exists():
        raise ValueError("CANDIDATE_ALREADY_EXISTS")
    atomic_write_json(candidate, doc, indent=2)
    audit = {"candidate":str(candidate), "original_path":str(source),
             "source_sha256":digest, "segment_id":segment_id,
             "original_translation":previous, "proposed_translation":corrected_text,
             "original_untouched":hashlib.sha256(source.read_bytes()).hexdigest()==digest,
             "dubbing_authorized":False, "publication_authorized":False,
             "applied_to_project":False}
    atomic_write_json(folder / f"audit_{suffix}.json", audit, indent=2)
    return audit
