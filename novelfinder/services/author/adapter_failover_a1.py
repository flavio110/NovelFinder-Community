"""Fail-closed adapter selection policy; no backend is started here."""
from __future__ import annotations
from typing import Any

VERSION = "author-adapter-failover-a1"

def choose_ready_adapter(adapters: list[dict[str, Any]], failed_backend: str | None = None) -> dict[str, Any] | None:
    for adapter in adapters:
        if adapter.get("backend") == failed_backend:
            continue
        if adapter.get("status") == "READY" and adapter.get("microtest") == "PASS":
            return adapter
    return None

def classify_failure(error: BaseException) -> str:
    name = type(error).__name__
    return "RESOURCE_PAUSE" if name == "ResourceGuardPause" else "BACKEND_FAILURE"
