"""Start the real sovereign local controller once per process."""
from __future__ import annotations

import threading
import sqlite3
import time
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[2]
_lock = threading.Lock()
_thread: threading.Thread | None = None
_controller: Any = None
_last_error = ""


def _external_controller_fresh(max_age_seconds: float = 15.0) -> dict[str, Any] | None:
    db = _ROOT / "data" / "work_control" / "sovereign_runtime" / "sovereign_runtime.sqlite"
    if not db.is_file():
        return None
    try:
        con = sqlite3.connect(db, timeout=1.0)
        try:
            row = con.execute("SELECT owner,epoch,heartbeat FROM controller WHERE singleton=1").fetchone()
        finally:
            con.close()
        if not row:
            return None
        age = time.time() - float(row[2])
        if age <= float(max_age_seconds):
            return {"owner": str(row[0]), "epoch": int(row[1]), "heartbeat_age_seconds": age}
    except Exception:
        return None
    return None


def _runner() -> None:
    global _last_error
    try:
        assert _controller is not None
        _controller.run_forever()
    except Exception as exc:
        _last_error = f"{type(exc).__name__}: {exc}"[:500]


def sovereign_runtime_status() -> dict[str, Any]:
    thread = _thread
    local_alive = bool(thread is not None and thread.is_alive())
    external = None if local_alive else _external_controller_fresh()
    external_alive = external is not None
    return {
        "ok": bool(local_alive or external_alive),
        "started": bool(thread is not None or external_alive),
        "alive": bool(local_alive or external_alive),
        "thread_name": thread.name if thread is not None else ("external-sovereign-runtime" if external_alive else ""),
        "controller_owner": (
            str(getattr(_controller, "owner", "") or "")
            if local_alive else str((external or {}).get("owner") or "")
        ),
        "controller_epoch": (
            getattr(_controller, "epoch", None)
            if local_alive else (external or {}).get("epoch")
        ),
        "last_error": _last_error,
        "external_controller": bool(external_alive),
        "heartbeat_age_seconds": (round(float(external["heartbeat_age_seconds"]), 3) if external_alive else None),
    }


def start_sovereign_runtime_once() -> dict[str, Any]:
    global _thread, _controller, _last_error
    with _lock:
        if _thread is not None and _thread.is_alive():
            status = sovereign_runtime_status()
            status["already_running"] = True
            return status
        external = _external_controller_fresh()
        if external is not None:
            return {
                "ok": True, "started": False, "alive": False,
                "thread_name": "", "controller_owner": external["owner"],
                "controller_epoch": external["epoch"], "last_error": "",
                "already_running": True, "external_controller": True,
                "heartbeat_age_seconds": round(float(external["heartbeat_age_seconds"]), 3),
            }
        from novelfinder.services.sovereign_runtime_controller_a11313a108 import SovereignController
        _last_error = ""
        _controller = SovereignController(_ROOT)
        _thread = threading.Thread(target=_runner, daemon=True, name="novelfinder-sovereign-runtime")
        _thread.start()
        status = sovereign_runtime_status()
        status["already_running"] = False
        return status


__all__ = ["start_sovereign_runtime_once", "sovereign_runtime_status"]
