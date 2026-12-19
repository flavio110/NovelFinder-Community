"""Short-lived provider circuit breakers shared by free translation fallbacks.

Only provider, a hash of the scope, a sanitized status and retry time are stored.
Source text, candidates, URLs and credentials are never written here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any


_LOCK = threading.RLock()
_429_SECONDS = 6 * 60 * 60
_QUOTA_SECONDS = 24 * 60 * 60
_DEFAULT_ERROR_SECONDS = 15 * 60
_PROVIDER_RE = re.compile(r"[^a-z0-9_-]+")


def _scope_digest(provider: str, scope: str) -> str:
    name = str(provider or "").strip().casefold()
    normalized_scope = str(scope or "").strip().casefold()
    if name == "youtube":
        # Preserve the format used by the first YouTube cooldown implementation.
        payload = normalized_scope
    else:
        payload = f"{name}\0{normalized_scope}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def provider_cooldown_file(provider: str, scope: str) -> Path:
    """Return a temp-cache path with no raw scope data in its name."""
    name = _PROVIDER_RE.sub("_", str(provider or "provider").strip().casefold())[:32] or "provider"
    return (
        Path(tempfile.gettempdir())
        / "NovelFinder"
        / "provider-cooldowns"
        / f"{name}-{_scope_digest(name, scope)}.json"
    )


def _failure_seconds(status: str) -> int:
    value = str(status or "").casefold()
    if "quota" in value:
        return _QUOTA_SECONDS
    if "429" in value or "rate_limit" in value or "too_many_requests" in value:
        return _429_SECONDS
    return _DEFAULT_ERROR_SECONDS


def get_provider_cooldown(
    provider: str,
    scope: str,
    *,
    state_file: Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    path = state_file or provider_cooldown_file(provider, scope)
    try:
        if path.stat().st_size > 4096:
            return {}
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return {}
    if str(payload.get("provider") or "").casefold() != str(provider or "").casefold():
        return {}
    if payload.get("scope_sha256") != _scope_digest(provider, scope):
        return {}
    try:
        remaining = int(float(payload.get("retry_after")) - (time.time() if now is None else now))
    except (TypeError, ValueError):
        return {}
    if remaining <= 0:
        return {}
    return {
        "status": str(payload.get("status") or "provider_unavailable")[:40],
        "retry_after_seconds": remaining,
    }


def remember_provider_failure(
    provider: str,
    scope: str,
    status: str,
    *,
    state_file: Path | None = None,
    retry_after_seconds: int | None = None,
    now: float | None = None,
) -> int:
    name = str(provider or "provider").strip().casefold()[:40]
    scope_digest = _scope_digest(name, scope)
    normalized_status = re.sub(
        r"[^a-zA-Z0-9_.:-]+", "_", str(status or "provider_unavailable")
    )[:40]
    seconds = _failure_seconds(normalized_status) if retry_after_seconds is None else max(
        30, min(_QUOTA_SECONDS, int(retry_after_seconds))
    )
    path = state_file or provider_cooldown_file(name, scope)
    timestamp = time.time() if now is None else float(now)
    payload = json.dumps(
        {
            "version": 1,
            "provider": name,
            "scope_sha256": scope_digest,
            "status": normalized_status,
            "retry_after": timestamp + seconds,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with _LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(payload, encoding="utf-8")
            os.replace(temporary, path)
    except OSError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
    return seconds


def clear_provider_failure(
    provider: str,
    scope: str,
    *,
    state_file: Path | None = None,
) -> None:
    path = state_file or provider_cooldown_file(provider, scope)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def classify_provider_exception(exc: BaseException) -> str:
    """Map an HTTP/network exception to a short persisted status code."""
    code = getattr(exc, "code", None) or getattr(exc, "status", None)
    try:
        status_code = int(code)
    except (TypeError, ValueError):
        status_code = 0
    if status_code == 456:
        # DeepL uses 456 when the account's character quota is exhausted.
        return "quota_exhausted"
    if status_code == 403:
        # Azure Translator reports exhausted F0 quota as error code 403001.
        # Inspect only a bounded JSON error body; never persist its message.
        try:
            raw = exc.read(4097)
            if isinstance(raw, bytes) and len(raw) <= 4096:
                payload = json.loads(raw)
                detail = payload.get("error") if isinstance(payload, dict) else None
                if isinstance(detail, dict) and str(detail.get("code")) == "403001":
                    return "quota_exhausted"
        except (AttributeError, OSError, ValueError, TypeError):
            pass
    if status_code == 429:
        return "http_429"
    message = str(exc).casefold()
    if "429" in message or "too many requests" in message:
        return "http_429"
    if "quota" in message:
        return "quota_exhausted"
    if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.casefold():
        return "provider_timeout"
    return f"provider_error:{type(exc).__name__}"
