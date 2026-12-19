"""Initialize the real cross-subsystem convergence kernel once per process."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[2]
_lock = threading.Lock()
_started = False
_status: dict[str, Any] = {}


def convergence_runtime_status() -> dict[str, Any]:
    return dict(_status or {"ok": False, "started": False, "reason": "not_initialized"})


def start_convergence_runtime() -> dict[str, Any]:
    global _started, _status
    with _lock:
        if _started:
            result = convergence_runtime_status()
            result["already_running"] = True
            return result
        try:
            from novelfinder.services.convergence_kernel import VERSION, get_kernel

            kernel = get_kernel(_ROOT)
            violations = list(kernel.invariant_violations())
            _status = {
                "ok": not violations,
                "started": True,
                "kernel_version": VERSION,
                "db_path": str(kernel.db_path),
                "invariant_violations": violations,
                "reason": "kernel_ready" if not violations else "kernel_invariant_violation",
            }
        except Exception as exc:
            _status = {
                "ok": False,
                "started": False,
                "reason": "kernel_initialization_failed",
                "error": f"{type(exc).__name__}: {exc}"[:500],
            }
        _started = bool(_status.get("started"))
        result = convergence_runtime_status()
        result["already_running"] = False
        return result


__all__ = ["start_convergence_runtime", "convergence_runtime_status"]
