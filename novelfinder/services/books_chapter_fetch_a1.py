"""Bounded chapter fetch with structured retry telemetry.

Only an HTTP 200 response whose final URL stays on the requested origin is
a success.  Every other outcome -- a returned non-200 status, a cross-origin
redirect, an unsafe URL, or a transport exception -- fails closed with the
ordered attempt telemetry attached as ``books_fetch_telemetry`` so callers
can persist the trace without ever treating an error body as chapter text.
"""
from __future__ import annotations

import time
from typing import Any, Callable
from urllib.parse import urlsplit

from novelfinder.services.books_http_classification_a1 import classify_http
from novelfinder.services.books_retry_policy_a1 import retry_decision


class BooksHTTPStatusError(RuntimeError):
    """A returned HTTP status that is not a usable chapter response."""

    def __init__(self, status_code: int, url: str = "") -> None:
        self.status_code = int(status_code)
        self.url = url
        self.books_fetch_telemetry: list[dict[str, Any]] = []
        super().__init__(f"BOOKS_HTTP_STATUS_{self.status_code}")


def _unsafe_url_text(value: Any) -> bool:
    text = str(value or "")
    return (
        not text
        or text != text.strip()
        or "\\" in text
        or any(ord(char) <= 32 or ord(char) == 127 for char in text)
    )


def _http_origin(value: str) -> tuple[str, str, int]:
    """Return the validated (scheme, host, port) origin of an HTTP(S) URL."""
    if _unsafe_url_text(value):
        raise ValueError("BOOKS_SOURCE_INVALID_ORIGIN")
    parts = urlsplit(str(value))
    scheme = parts.scheme.casefold()
    if scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("BOOKS_SOURCE_INVALID_ORIGIN")
    if parts.username is not None or parts.password is not None:
        raise ValueError("BOOKS_SOURCE_INVALID_ORIGIN")
    try:
        port = parts.port
    except ValueError:
        raise ValueError("BOOKS_SOURCE_INVALID_ORIGIN") from None
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("BOOKS_SOURCE_INVALID_ORIGIN")
    return scheme, parts.hostname.casefold(), port or (443 if scheme == "https" else 80)


def _row(url: str, attempt: int, started: float, *, status_code: Any,
         response_type: str, retryable: bool, error: str = "") -> dict[str, Any]:
    row: dict[str, Any] = {
        "url": url,
        "method": "GET",
        "status_code": status_code,
        "attempt": attempt,
        "elapsed": time.perf_counter() - started,
        "response_type": response_type,
        "retryable": bool(retryable),
    }
    if error:
        row["error"] = error[:300]
    return row


def fetch_chapter(*, url: str, fetcher: Callable[..., tuple[str, str, int]],
                  max_attempts: int = 3) -> tuple[str, str, int, list[dict[str, Any]]]:
    """Fetch one chapter page with bounded retries and full telemetry.

    Raises ``BooksHTTPStatusError`` for a returned non-200 status (after any
    retryable attempts), ``ValueError`` for an unsafe requested URL or a
    cross-origin final URL, and re-raises the original transport exception
    otherwise.  The final exception always carries ``books_fetch_telemetry``
    with one row per attempt, in order, and the last row is never retryable.
    """
    origin = _http_origin(url)
    try:
        attempts_limit = max(1, min(int(max_attempts), 5))
    except (TypeError, ValueError):
        attempts_limit = 1
    telemetry: list[dict[str, Any]] = []
    for attempt in range(1, attempts_limit + 1):
        started = time.perf_counter()
        try:
            final_url, body, status = fetcher(url, timeout=20, max_bytes=4_000_000)
        except Exception as exc:
            raw_status = getattr(exc, "status_code", None)
            status_code = raw_status if type(raw_status) is int else None
            classified = classify_http(status_code, type(exc).__name__ + ": " + str(exc))
            decision = retry_decision(
                classified["response_type"], attempt, max_attempts=attempts_limit)
            telemetry.append(_row(
                url, attempt, started, status_code=status_code,
                response_type=classified["response_type"],
                retryable=decision["retryable"], error=classified["error"]))
            if not decision["retryable"]:
                exc.books_fetch_telemetry = telemetry  # type: ignore[attr-defined]
                raise
            time.sleep(decision["backoff_seconds"])
            continue
        status_code = int(status)
        try:
            final_origin = _http_origin(str(final_url or ""))
        except ValueError:
            final_origin = None
        if final_origin != origin:
            telemetry.append(_row(
                url, attempt, started, status_code=status_code,
                response_type="invalid_url", retryable=False,
                error="BOOKS_FETCH_CROSS_ORIGIN_REDIRECT"))
            error = ValueError("BOOKS_FETCH_CROSS_ORIGIN_REDIRECT")
            error.books_fetch_telemetry = telemetry  # type: ignore[attr-defined]
            raise error
        if status_code != 200:
            classified = classify_http(status_code, f"HTTP {status_code}")
            decision = retry_decision(
                classified["response_type"], attempt, max_attempts=attempts_limit)
            telemetry.append(_row(
                url, attempt, started, status_code=status_code,
                response_type=classified["response_type"],
                retryable=decision["retryable"], error=classified["error"]))
            if decision["retryable"]:
                time.sleep(decision["backoff_seconds"])
                continue
            error = BooksHTTPStatusError(status_code, url)
            error.books_fetch_telemetry = telemetry
            raise error
        telemetry.append(_row(
            url, attempt, started, status_code=status_code,
            response_type="success", retryable=False))
        return final_url, body, status_code, telemetry
    raise RuntimeError("BOOKS_FETCH_ATTEMPTS_EXHAUSTED")
