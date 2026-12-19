from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import json
import threading
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Any

VERSION = "0.9.11.4-r7.2.3.43-gpu-lock-recovery"
_ROOT = Path(__file__).resolve().parents[2]
_DIAG = _ROOT / "diagnostics" / "gpu_lock_recovery_latest.json"

_LOCKS: dict[str, threading.RLock] = {}
_STATE_LOCK = threading.RLock()
_STATE: dict[str, dict[str, Any]] = {}


def _atomic_report() -> None:
    data = {
        "version": VERSION,
        "updated_at": time.time(),
        "locks": list(_STATE.values()),
    }
    _DIAG.parent.mkdir(parents=True, exist_ok=True)
    tmp = _DIAG.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(_DIAG)


def _lock_for(name: str) -> threading.RLock:
    with _STATE_LOCK:
        return _LOCKS.setdefault(str(name), threading.RLock())


@contextmanager
def gpu_lock(
    name: str = "gpu",
    *,
    owner: str = "",
    timeout: float = 1.0,
):
    """Timeout-aware GPU lock. Never waits forever."""
    lock = _lock_for(name)
    started = time.time()
    acquired = lock.acquire(timeout=max(1.0, float(timeout)))
    if not acquired:
        with _STATE_LOCK:
            _STATE[str(name)] = {
                "name": str(name),
                "owner": owner,
                "status": "timeout",
                "timeout_seconds": timeout,
                "at": time.time(),
                "waited_seconds": round(time.time() - started, 3),
                "thread_id": threading.get_ident(),
                "stack": "".join(traceback.format_stack(limit=12))[-5000:],
            }
            _atomic_report()
        raise TimeoutError(
            f"GPU_LOCK_TIMEOUT: {name} ficou ocupado por mais de {timeout:.0f}s. "
            "A tarefa foi interrompida para preservar a interface."
        )

    with _STATE_LOCK:
        _STATE[str(name)] = {
            "name": str(name),
            "owner": owner,
            "status": "held",
            "acquired_at": time.time(),
            "thread_id": threading.get_ident(),
        }
        _atomic_report()
    try:
        yield
    finally:
        try:
            lock.release()
        finally:
            with _STATE_LOCK:
                _STATE[str(name)] = {
                    "name": str(name),
                    "owner": owner,
                    "status": "released",
                    "released_at": time.time(),
                    "thread_id": threading.get_ident(),
                }
                _atomic_report()


def gpu_lock_status() -> dict[str, Any]:
    with _STATE_LOCK:
        return {
            "version": VERSION,
            "locks": [dict(v) for v in _STATE.values()],
        }
