"""Run a startup callback at most once per process — or, with ttl_seconds,
at most once per ttl across processes and reruns — so Streamlit's
rerun-the-whole-script model doesn't repeat expensive/side-effecting startup
work. The marker file records the last run for diagnostics; without a ttl it
is never used to skip the callback in a new process, because these callbacks
apply per-process effects (process priority, thread limits, resource guard)
whose earlier result would otherwise be reported as if applied now.

Each project root keeps its own results (a second root in the same process
never receives the first root's), and concurrent sessions opening at the
same time run a callback once: the others wait for it and reuse its result.
A callback that fails is not cached, so the next call tries again.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

_in_process_cache: dict[tuple[str, str], Any] = {}
_slot_locks: dict[tuple[str, str], threading.RLock] = {}
_slot_locks_guard = threading.Lock()


def _slot(project_root: Path, key: str) -> tuple[str, str]:
    return str(Path(project_root).resolve()), key


def run_once(project_root: Path, key: str, callback: Callable[[], Any], ttl_seconds: Optional[float] = None) -> Any:
    slot = _slot(project_root, key)
    if ttl_seconds is None and slot in _in_process_cache:
        return _in_process_cache[slot]
    with _slot_locks_guard:
        lock = _slot_locks.setdefault(slot, threading.RLock())
    with lock:
        if ttl_seconds is None and slot in _in_process_cache:  # another session finished it meanwhile
            return _in_process_cache[slot]

        marker_path = Path(project_root) / "data" / "logs" / "startup_once" / f"{key}.json"
        if ttl_seconds is not None and marker_path.exists():
            try:
                cached = json.loads(marker_path.read_text(encoding="utf-8"))
                if (time.time() - cached.get("at", 0)) < ttl_seconds:
                    _in_process_cache[slot] = cached.get("result")
                    return cached["result"]
            except Exception:
                pass

        result = callback()  # a failure propagates and nothing is cached: the next call retries
        _in_process_cache[slot] = result
        try:
            marker_path.parent.mkdir(parents=True, exist_ok=True)
            from novelfinder.services.safe_io import atomic_write_text

            atomic_write_text(
                marker_path,
                json.dumps({"at": time.time(), "result": result}, default=str),
                encoding="utf-8",
            )
        except Exception:
            pass
        return result
