"""Local process/interface health checks for the runtime health panel.

The original Windows-native launcher supervised two separate OS processes (a
web interface and a background "brain" worker) via Task Scheduler. This
sandbox has no such supervisor, so both checks fall back to honest
cross-platform signals: an HTTP probe of Streamlit's own health endpoint, and
the shared runtime-activity heartbeat table that every render already writes
to (see novelfinder/services/activity.py, ActivityStore.app_heartbeat).
"""
from __future__ import annotations

import http.client
import os
import sqlite3
import time
from pathlib import Path
from typing import Any


def interface_status(timeout: float = 0.8) -> dict[str, Any]:
    port = os.environ.get("STREAMLIT_SERVER_PORT", "8501")
    connection = None
    healthy = False
    error = ""
    try:
        connection = http.client.HTTPConnection(
            "127.0.0.1", int(port), timeout=float(timeout),
        )
        connection.request("GET", "/_stcore/health")
        response = connection.getresponse()
        status = int(response.status)
        healthy = 200 <= status < 300
        error = "" if healthy else f"HTTP {status}"
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"[:180]
    if connection is not None:
        try:
            connection.close()
        except Exception as exc:
            healthy = False
            if not error:
                error = f"{type(exc).__name__}: {exc}"[:180]
    return {"healthy": healthy, "error": error}


def worker_status(project_root: Path, max_age_seconds: float = 30.0) -> dict[str, Any]:
    database_path = Path(project_root) / "data" / "runtime_activity.sqlite"
    if not database_path.is_file():
        return {"alive": False, "state": "idle", "message": "Nenhum heartbeat registrado ainda."}
    try:
        conn = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True, timeout=1.0)
        try:
            row = conn.execute(
                "SELECT stage, process_id, updated_at FROM heartbeat ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
    except Exception as exc:
        return {"alive": False, "state": "error", "message": f"{type(exc).__name__}: {exc}"[:180]}
    if row is None:
        return {"alive": False, "state": "idle", "message": "Nenhum heartbeat registrado ainda."}
    stage, process_id, updated_at = row
    age = max(0.0, time.time() - float(updated_at or 0))
    recent = age <= max_age_seconds
    process_alive = False
    try:
        import psutil
        process_alive = bool(process_id) and psutil.pid_exists(int(process_id))
    except Exception:
        process_alive = False
    alive = bool(recent or process_alive)
    if recent:
        message = f"?ltima atividade h? {age:.0f} s (PID {process_id}, etapa {stage})."
    elif process_alive:
        message = f"Processo PID {process_id} ativo; heartbeat sem atualização há {age:.0f} s (etapa {stage})."
    else:
        message = f"?ltima atividade h? {age:.0f} s (PID {process_id}, etapa {stage})."
    return {"alive": alive, "state": stage or "running", "message": message, "heartbeat_recent": recent, "process_alive": process_alive}
