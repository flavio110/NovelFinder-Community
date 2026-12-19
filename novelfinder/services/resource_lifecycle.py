"""Small lifecycle hooks for in-process resources and the background reaper."""
from __future__ import annotations

import atexit
import math
import threading
from collections.abc import Callable
from typing import Any

_reaper_thread: threading.Thread | None = None
_stop_event = threading.Event()
_lifecycle_lock = threading.RLock()
_cleanup_callbacks: dict[str, Callable[[], Any]] = {}


def register_cleanup(name: str, callback: Callable[[], Any]) -> dict[str, Any]:
    """Register an in-process cleanup callback to run once during shutdown."""
    key = str(name or "").strip()
    if not key:
        raise ValueError("Cleanup name must not be empty.")
    if not callable(callback):
        raise TypeError("Cleanup callback must be callable.")

    with _lifecycle_lock:
        already_registered = _cleanup_callbacks.get(key) is callback
        if not already_registered:
            _cleanup_callbacks[key] = callback
    return {"ok": True, "name": key, "already_registered": already_registered}


def run_registered_cleanups() -> dict[str, Any]:
    """Run registered callbacks once in reverse registration order."""
    with _lifecycle_lock:
        callbacks = list(_cleanup_callbacks.items())
        _cleanup_callbacks.clear()

    errors: list[str] = []
    for name, callback in reversed(callbacks):
        try:
            callback()
        except Exception:
            errors.append(name)

    return {
        "ok": not errors,
        "attempted": len(callbacks),
        "completed": len(callbacks) - len(errors),
        "errors": errors,
    }


def _stop_global_resource_reaper() -> None:
    _stop_event.set()


def _reap_loop(interval_seconds: float) -> None:
    import gc

    while not _stop_event.wait(interval_seconds):
        gc.collect()


def start_global_resource_reaper(interval_seconds: float = 300.0) -> dict[str, Any]:
    global _reaper_thread
    interval = float(interval_seconds)
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("interval_seconds must be a finite positive number.")

    with _lifecycle_lock:
        if _reaper_thread is not None and _reaper_thread.is_alive():
            return {"ok": True, "already_running": True}

        _stop_event.clear()
        _reaper_thread = threading.Thread(target=_reap_loop, args=(interval,), daemon=True)
        _reaper_thread.start()
        return {"ok": True, "already_running": False}


atexit.register(run_registered_cleanups)
atexit.register(_stop_global_resource_reaper)
