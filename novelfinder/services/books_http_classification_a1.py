"""Classify HTTP failures for retry/recovery decisions."""
from __future__ import annotations

def classify_http(status_code: int | None, error: str = "") -> dict:
    text = error.casefold()
    if status_code == 404: kind, retryable = "404", False
    elif status_code == 429: kind, retryable = "429", True
    elif status_code is not None and 500 <= status_code < 600: kind, retryable = "5xx", True
    elif status_code in (301,302,307,308): kind, retryable = "redirect", True
    elif status_code in (401,403): kind, retryable = "challenge" if "challenge" in text else str(status_code), False
    elif "timeout" in text: kind, retryable = "timeout", True
    else: kind, retryable = "other", False
    return {"status_code": status_code, "response_type": kind, "retryable": retryable, "error": error}
