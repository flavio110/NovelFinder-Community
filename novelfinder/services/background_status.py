"""Generic non-blocking background status cache.

A probe that might touch the filesystem or a network share should never run
on Streamlit's render thread — a slow or hung probe would freeze the whole
page. BackgroundStatusCache runs the probe once in a daemon thread and caches
the result; `.snapshot()` never blocks: on the very first call (nothing
computed yet) it returns state="pending" immediately while the probe runs in
the background, and afterwards it returns the last known good value even
while a refresh is in flight.
"""
from __future__ import annotations

import copy
import math
import threading
import time
from pathlib import Path
from typing import Any, Callable

_ROOT = Path(__file__).resolve().parents[2]


class BackgroundStatusCache:
    def __init__(self, probe: Callable[[], dict[str, Any]], *, refresh_seconds: float = 30.0) -> None:
        self._probe = probe
        self._refresh_seconds = max(1.0, float(refresh_seconds))
        self._lock = threading.Lock()
        self._state = "pending"
        self._value: dict[str, Any] | None = None
        self._error_type = ""
        self._last_computed: float | None = None
        self._thread: threading.Thread | None = None

    def _run(self) -> None:
        try:
            value = copy.deepcopy(self._probe())
            state, error_type = "ready", ""
        except Exception as exc:
            state, value, error_type = "error", None, type(exc).__name__
        with self._lock:
            self._state, self._value, self._error_type = state, value, error_type
            self._last_computed = time.monotonic()

    def _ensure_refreshing(self, retry_after: float | None = None) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            # Another caller may have completed a refresh since snapshot().
            interval = self._refresh_seconds if retry_after is None else retry_after
            if self._last_computed is not None and time.monotonic() - self._last_computed < interval:
                return
            thread = threading.Thread(target=self._run, daemon=True, name="nf-background-status")
            self._thread = thread
            # Start while holding the lock so two simultaneous page sessions
            # cannot both see an unstarted thread and launch duplicate probes.
            thread.start()

    def snapshot(self) -> dict[str, Any]:
        """Never blocks; retries inconclusive probes sooner and expires stale heartbeats."""
        with self._lock:
            now = time.monotonic()
            age = max(0.0, now - self._last_computed) if self._last_computed is not None else None
            state, value, error_type = self._state, self._value, self._error_type
        value = copy.deepcopy(value)

        retry_after = self._refresh_seconds
        if state == "error" or (isinstance(value, dict) and value.get("checked") is False):
            retry_after = min(retry_after, 5.0)
        if isinstance(value, dict) and age is not None:
            def seconds(key: str, default=None):
                raw = value.get(key, default)
                if (isinstance(raw, (int, float)) and not isinstance(raw, bool)
                        and math.isfinite(raw) and raw >= 0):
                    return float(raw)
                return None

            duration = seconds("health_probe_seconds", 0.0)
            prior_age = seconds("health_probe_result_age_seconds", 0.0)
            sample_age = age + (duration or 0.0) + (prior_age or 0.0)
            heartbeat_age = value.get("heartbeat_age_seconds")
            if isinstance(heartbeat_age, (int, float)) and not isinstance(heartbeat_age, bool) and math.isfinite(float(heartbeat_age)):
                value["heartbeat_age_seconds"] = round(max(0.0, float(heartbeat_age) + sample_age), 1)
            valid_for = seconds("heartbeat_valid_for_seconds")
            if valid_for is not None:
                valid_for = max(0.0, valid_for - sample_age)
                value["heartbeat_valid_for_seconds"] = valid_for
            if value.get("eligible") is True:
                if (value.get("checked") is not True or duration is None or prior_age is None
                        or valid_for is None or valid_for <= 0.0):
                    value.update(eligible=False, checked=False, heartbeat_online=False)
                    value["heartbeat_valid_for_seconds"] = 0.0
                    value["reasons"] = ["CHECK_STALE: heartbeat ausente, invalido ou expirado"]
                    value["error"] = "Aguardando nova leitura de saude do worker."
                    retry_after = min(retry_after, 5.0)

        if age is None or age >= retry_after:
            self._ensure_refreshing(retry_after)
        return {"state": state, "value": value, "error_type": error_type, "age_seconds": age}


def _probe_distributed_worker() -> dict[str, Any]:
    """Run network and SSH checks in a killable process, off the UI thread."""
    from novelfinder.services.worker_health_process import isolated_worker_status

    return isolated_worker_status(
        _ROOT, passive=False, timeout=6.0, wait_timeout=6.5, result_ttl=0.0,
    )


# NF-WORKER01 is eligible only when its current heartbeat, storage, protocol,
# SSH authentication, CPU, memory and disk checks pass. A healthy observation
# never proves that a specific job was assigned to the worker.
distributed_worker_status = BackgroundStatusCache(_probe_distributed_worker, refresh_seconds=30.0)
