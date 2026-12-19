"""Initialize the real cross-system controller once per process.

The controller itself is in-process and instrumentation-driven; it does not
need a background thread. Importing it hydrates persisted state, and this
bootstrap verifies that its public runtime surfaces are available.
"""
from __future__ import annotations

import threading
from typing import Any

_lock = threading.Lock()
_started = False
_status: dict[str, Any] = {}


def universal_orchestrator_status() -> dict[str, Any]:
    return dict(_status or {"ok": False, "started": False, "reason": "not_initialized"})


def ensure_universal_orchestrator_started() -> dict[str, Any]:
    global _started, _status
    with _lock:
        if _started:
            result = universal_orchestrator_status()
            result["already_running"] = True
            return result
        try:
            from novelfinder.services.universal_cross_system_active_controller_a112042 import (
                adaptation_snapshot,
                cross_system_graph,
                runtime_state,
            )
            runtime = runtime_state()
            graph = cross_system_graph()
            adaptation = adaptation_snapshot()
            _status = {
                "ok": True,
                "started": True,
                "mode": "in_process_instrumentation",
                "runtime_domains": len(runtime),
                "graph_roots": len(graph),
                "adaptation": adaptation,
                "reason": "controller_hydrated",
            }
        except Exception as exc:
            _status = {
                "ok": False,
                "started": False,
                "mode": "in_process_instrumentation",
                "reason": "controller_initialization_failed",
                "error": f"{type(exc).__name__}: {exc}"[:500],
            }
        _started = bool(_status.get("ok"))
        result = universal_orchestrator_status()
        result["already_running"] = False
        return result


__all__ = ["ensure_universal_orchestrator_started", "universal_orchestrator_status"]
