"""Disclosure from accepted Azure translation provenance, never configuration.

This helper does not validate translation quality or grant publication rights.
When an artifact names a JSON, that exact bounded file is authoritative; stale
summary diagnostics cannot attribute a different delivered generation.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

AZURE_TRANSLATION_NOTICE = "Este conteúdo inclui tradução automática produzida pelo Azure Translator."
AZURE_TRANSLATION_NOTICES = {
    "pt-BR": AZURE_TRANSLATION_NOTICE,
    "en-US": "This content includes machine translation produced by Azure Translator.",
    "zh-Hans": "此内容包含由 Azure Translator 生成的机器翻译。",
}
_MAX_JSON_BYTES = 32 * 1024 * 1024
_AZURE_PROVIDERS = frozenset({"microsoft_translator_free_f0", "azure_translator"})
_AZURE_STATUSES = frozenset({
    "translated_auto_repair_microsoft_translator_free_f0",
    "translated_auto_repair_azure_translator",
})
_FAILED_STATES = frozenset({"failed", "error", "cancelled", "canceled"})


def _local_json_payload(path_value: Any, *, expected_sha256: str = "") -> dict[str, Any] | None:
    """Read one explicitly supplied regular JSON, bounded to 32 MiB."""
    if not isinstance(path_value, (str, Path)):
        return None
    text = str(path_value).strip()
    if not text or "://" in text or text.startswith(("\\\\", "//")):
        return None
    path = Path(text)
    if path.suffix.casefold() != ".json":
        return None
    expected = str(expected_sha256 or "").strip().casefold()
    if expected and re.fullmatch(r"[0-9a-f]{64}", expected) is None:
        return None
    try:
        before = path.stat()
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= _MAX_JSON_BYTES:
            return None
        with path.open("rb") as handle:
            opened = os.fstat(handle.fileno())
            if (opened.st_ino, opened.st_size, opened.st_mtime_ns) != (
                before.st_ino, before.st_size, before.st_mtime_ns
            ):
                return None
            raw = handle.read(_MAX_JSON_BYTES + 1)
        after = path.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_ino, after.st_size, after.st_mtime_ns
        ) or len(raw) != before.st_size:
            return None
        if expected and hashlib.sha256(raw).hexdigest() != expected:
            return None
        payload = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
        return None
    return payload if isinstance(payload, dict) else None


def _accepted_azure_payload(payload: dict[str, Any]) -> bool:
    if any(str(payload.get(key) or "").strip().casefold() in _FAILED_STATES
           for key in ("state", "status", "translation_status")):
        return False
    diagnostics = payload.get("translation_diagnostics")
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    repair = diagnostics.get("automatic_repair")
    repair = repair if isinstance(repair, dict) else {}
    providers = repair.get("accepted_provider_by_id")
    providers = providers if isinstance(providers, dict) else {}

    # Delivered rows take precedence over historical acceptance counters.
    if "segments" in payload:
        rows = payload.get("segments")
        if not isinstance(rows, list):
            return False
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get("acceptance_status") or "").casefold() != "accepted":
                continue
            candidate = row.get("translated_text")
            if not isinstance(candidate, str) or not candidate.strip():
                continue
            status = str(row.get("translation_status") or "").strip().casefold()
            provider = str(providers.get(str(row.get("id"))) or "").strip().casefold()
            if status in _AZURE_STATUSES:
                return True
            if status in {"", "translated"} and provider in _AZURE_PROVIDERS:
                return True
        return False

    # Summary artifacts can carry actual accepted-provider receipts. Mere
    # attempts, enabled flags, selected engines and provider errors never count.
    if any(str(provider or "").strip().casefold() in _AZURE_PROVIDERS
           for provider in providers.values()):
        return True
    counts = repair.get("accepted_by_provider")
    if isinstance(counts, dict):
        return any(
            str(provider).strip().casefold() in _AZURE_PROVIDERS
            and type(count) is int and count > 0
            for provider, count in counts.items()
        )
    return False


def _language_identity(value: Any) -> str:
    language = str(value or "").strip().replace("_", "-").casefold()
    # These explicit Chinese script aliases are used by the existing pipeline.
    return {"zh-cn": "zh-hans", "zh-tw": "zh-hant"}.get(language, language)


def azure_translation_notice(artifacts: dict[str, Any]) -> str:
    """Return the disclosure only for accepted Azure output in this artifact."""
    if not isinstance(artifacts, dict):
        return ""
    if artifacts.get("json_path"):
        payload = _local_json_payload(
            artifacts["json_path"],
            expected_sha256=str(artifacts.get("translation_sha256") or ""),
        )
        if payload is None:
            return ""
        expected_language = _language_identity(artifacts.get("target_language"))
        actual_language = _language_identity(payload.get("target_language"))
        if expected_language and expected_language != actual_language:
            return ""
    else:
        payload = artifacts
    return AZURE_TRANSLATION_NOTICE if _accepted_azure_payload(payload) else ""
