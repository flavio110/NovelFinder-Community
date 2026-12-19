"""Explicit manual publication with honest quality warnings and current lineage.

The user's publication decision never changes translation or TTS acceptance.
Automated callers keep the strict default; the upload boundary additionally
requires an explicit user request before allowing these warnings.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

POLICY_VERSION = "manual_quality_warnings_v1"


def publication_translation_review(
    translation_json_path: str | Path,
    *,
    expected_sha256: str,
    expected_target_language: str,
    allow_quality_warnings: bool = False,
) -> dict[str, Any]:
    from novelfinder.services.translation_semantic_review import (
        _load_translation_bytes,
        _semantic_source_ids_current,
        require_current_translation_semantic_review,
        semantic_review_allows_dubbing,
        translation_semantic_review_status,
    )

    if not allow_quality_warnings:
        status = require_current_translation_semantic_review(
            translation_json_path, expected_sha256=expected_sha256,
            expected_target_language=expected_target_language, automatic=False,
        )
        return {"status": status, "warnings": [], "policy": "machine_acceptance_required"}

    path = Path(translation_json_path)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if not expected_sha256 or digest != expected_sha256:
        raise ValueError("PUBLICATION_TRANSLATION_HASH_CHANGED")
    payload, rows = _load_translation_bytes(raw)
    language = str(payload.get("target_language") or "").strip()
    if not expected_target_language or language.casefold() != expected_target_language.strip().casefold():
        raise ValueError("PUBLICATION_TARGET_LANGUAGE_MISMATCH")
    if payload.get("requires_revalidation") is True:
        raise ValueError("PUBLICATION_TRANSLATION_REVALIDATION_REQUIRED")
    current, reason = _semantic_source_ids_current(
        path, payload, rows, verify_recovered_media=True,
    )
    if not current:
        raise ValueError("PUBLICATION_SOURCE_NOT_CURRENT:" + str(reason))

    status = translation_semantic_review_status(path, verify_recovered_media=True)
    if status.get("translation_sha256") != digest or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("PUBLICATION_TRANSLATION_CHANGED_DURING_CHECK")
    # A source change discovered by the second read is an identity failure,
    # never a quality warning. Recheck lineage after obtaining that status too.
    status_reason = str(status.get("semantic_review_reason") or "")
    if status_reason.startswith(("TRANSLATION_SOURCE_", "TRANSLATION_SEMANTIC_VERSION_")):
        raise ValueError("PUBLICATION_SOURCE_CHANGED_DURING_CHECK")
    current, reason = _semantic_source_ids_current(path, payload, rows, verify_recovered_media=True)
    if not current:
        raise ValueError("PUBLICATION_SOURCE_NOT_CURRENT:" + str(reason))
    warnings: list[dict[str, Any]] = []
    if not semantic_review_allows_dubbing(status):
        warnings.append({
            "code": "TRANSLATION_QUALITY_NOT_ACCEPTED",
            "language": language,
            "message": f"{language}: tradução com pendências de qualidade; publicação manual permitida com avisos.",
            "machine_review_status": str(status.get("semantic_review_status") or "unknown"),
            "automatic_quality_accepted": status.get("automatic_quality_accepted") is True,
            "automatic_dubbing_authorized": status.get("automatic_dubbing_authorized") is True,
            "translation_sha256": digest,
        })
    return {"status": status, "warnings": warnings, "policy": POLICY_VERSION}
