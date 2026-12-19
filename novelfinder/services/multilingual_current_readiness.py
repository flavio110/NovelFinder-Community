"""Fail-closed reconciliation of historical multilingual errors.

Only a new verified report can supersede a failed old run. An old MP4
on disk is not a reason to discard a translation or audio error.
"""
from __future__ import annotations
from typing import Any, Mapping

def visible_multilingual_errors(
    report_errors: Mapping[str, Any] | None,
    *,
    completed_languages: Mapping[str, bool] | None = None,
    current_translation_approved: Mapping[str, bool] | None = None,
    current_dubbing_verified: Mapping[str, bool] | None = None,
    current_report_verified: bool = False,
) -> dict[str, str]:
    errors = {str(k): str(v) for k,v in (report_errors or {}).items()}
    if not current_report_verified:
        return errors
    completed = completed_languages or {}
    approved = current_translation_approved or {}
    verified = current_dubbing_verified or {}
    return {
        lang: message for lang,message in errors.items()
        if not (completed.get(lang) is True
                and approved.get(lang) is True
                and verified.get(lang) is True)
    }
