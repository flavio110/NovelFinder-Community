"""Bounded retry policy for chapter acquisition."""
from __future__ import annotations

def retry_decision(response_type: str, attempt: int, max_attempts: int = 3) -> dict:
    retryable = response_type in {"429", "5xx", "timeout", "redirect"}
    return {"attempt": attempt, "max_attempts": max_attempts, "retryable": retryable and attempt < max_attempts, "backoff_seconds": min(30, 2 ** max(0, attempt - 1)) if retryable else 0}
