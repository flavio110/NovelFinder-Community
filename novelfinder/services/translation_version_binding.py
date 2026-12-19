"""Fail-closed translation version binding for downstream media reuse."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path


def translation_version_status(translation_path, downstream=None, *, require_full_dubbing_acceptance=True):
    path = Path(str(translation_path or ""))
    if not path.is_file():
        return {"ready": False, "reasons": ["translation_missing"], "sha256": ""}
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        return {"ready": False, "reasons": ["translation_invalid"], "sha256": sha}
    reasons = []
    if not isinstance(doc, dict) or not isinstance(doc.get("segments"), list):
        reasons.append("translation_segments_invalid")
    if isinstance(doc, dict) and doc.get("requires_revalidation") is True:
        reasons.append("translation_requires_revalidation")
    if (
        require_full_dubbing_acceptance and isinstance(doc, dict)
        and doc.get("safe_for_full_dubbing") is False
    ):
        reasons.append("translation_requires_revalidation")
    media = dict(downstream or {})
    bound = str(media.get("translation_sha256") or media.get("source_translation_sha256") or "").strip()
    if media and media.get("requires_regeneration"):
        reasons.append("downstream_requires_regeneration")
    if media and not bound:
        reasons.append("downstream_translation_hash_missing")
    elif bound and bound != sha:
        reasons.append("downstream_translation_hash_mismatch")
    return {"ready": not reasons, "reasons": reasons, "sha256": sha}
