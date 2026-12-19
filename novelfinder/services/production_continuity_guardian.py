"""Independent production-continuity guardian for NovelFinder.

It never resets checkpoints. On a proven UI stall it writes the existing
FullCycle autoresume contract, recycles only the Streamlit listener, verifies
health on the next cycles, and lets the canonical app resume the exact run.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from typing import Any

from novelfinder.services.safe_io import atomic_write_json

VERSION = "1.0.0-production-continuity"
LOOP_SECONDS = 15.0
HEARTBEAT_STALE_SECONDS = 180.0
PROGRESS_STALE_SECONDS = 240.0
RESTART_COOLDOWN_SECONDS = 180.0
RESTART_WINDOW_SECONDS = 1800.0
MAX_RESTARTS_IN_WINDOW = 3


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _pid_alive(pid: int) -> bool:
    try:
        import psutil
        return bool(pid > 0 and psutil.pid_exists(pid) and psutil.Process(pid).is_running())
    except Exception:
        return False


def _listener_pid(port: int = 8501) -> int:
    try:
        import psutil
        for conn in psutil.net_connections(kind="tcp"):
            if conn.status == psutil.CONN_LISTEN and conn.laddr and int(conn.laddr.port) == int(port) and conn.pid:
                return int(conn.pid)
    except Exception:
        pass
    return 0


def _durable_production_status(root: Path) -> dict[str, Any]:
    """Return health of persistent jobs independently from browser/UI health."""
    db = root / "data" / "job_server" / "jobs.sqlite"
    if not db.is_file():
        return {"active": False, "healthy": False}
    try:
        conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """
            SELECT job_id,kind,state,worker_pid,heartbeat_at,updated_at,progress,message
            FROM jobs
            WHERE state IN ('queued','running')
            ORDER BY CASE state WHEN 'running' THEN 0 ELSE 1 END,
                     created_at DESC
            LIMIT 1
            """
        ).fetchone()
        conn.close()
        if row is None:
            return {"active": False, "healthy": False}
        job = dict(row)
        now = time.time()
        hb = float(job.get("heartbeat_at") or job.get("updated_at") or 0.0)
        heartbeat_age = max(0.0, now - hb) if hb else 1.0e9
        pid = int(job.get("worker_pid") or 0)
        alive = _pid_alive(pid) if str(job.get("state") or "") == "running" else True
        healthy = bool(
            str(job.get("state") or "") == "queued"
            or (alive and heartbeat_age < 30.0)
        )
        return {
            "active": True,
            "healthy": healthy,
            "heartbeat_age": heartbeat_age,
            "worker_alive": alive,
            **job,
        }
    except Exception as exc:
        return {
            "active": False,
            "healthy": False,
            "error": f"{type(exc).__name__}: {exc}"[:500],
        }


def _activity_ages(root: Path) -> dict[str, float]:
    db = root / "data" / "runtime_activity.sqlite"
    if not db.is_file():
        return {"heartbeat_age": 1e9, "progress_age": 1e9}
    try:
        conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=2.0)
        now = time.time()
        hb = conn.execute("SELECT max(updated_at) FROM heartbeat").fetchone()[0] or 0.0
        active = conn.execute(
            "SELECT max(updated_at) FROM activity WHERE lower(COALESCE(state,'')) IN ('running','waiting','slow')"
        ).fetchone()[0] or 0.0
        conn.close()
        return {
            "heartbeat_age": max(0.0, now - float(hb)) if hb else 1e9,
            "progress_age": max(0.0, now - float(active)) if active else 1e9,
        }
    except Exception:
        return {"heartbeat_age": 1e9, "progress_age": 1e9}


def _latest_recoverable(root: Path) -> dict[str, Any]:
    best: dict[str, Any] = {}
    for db in (root / "data" / "analyses").glob("*/full_cycle.sqlite"):
        try:
            conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=1.5)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                """
                SELECT * FROM full_cycle_runs
                WHERE lower(COALESCE(status,'')) NOT IN
                  ('complete','completed','done','success','passed','cancelled','obsolete',
                   'ready','ready_for_publication','published')
                ORDER BY created_at DESC, updated_at DESC LIMIT 1
                """
            ).fetchone()
            if row is None:
                conn.close()
                continue
            run = dict(row)
            run_id = str(run.get("run_id") or "")
            stage = conn.execute(
                """
                SELECT stage,status,updated_at,error FROM full_cycle_stages
                WHERE run_id=? AND lower(COALESCE(status,'')) IN ('running','pending','blocked')
                ORDER BY CASE lower(COALESCE(status,'')) WHEN 'running' THEN 0 WHEN 'blocked' THEN 1 ELSE 2 END,
                         stage_order LIMIT 1
                """,
                (run_id,),
            ).fetchone()
            conn.close()
            stamp = float(run.get("created_at") or run.get("updated_at") or 0.0)
            if not best or stamp > float(best.get("_stamp") or 0.0):
                best = {
                    "_stamp": stamp,
                    "db": str(db),
                    "project_dir": str(db.parent),
                    "video_id": str(run.get("video_id") or db.parent.name),
                    "run_id": run_id,
                    "run_status": str(run.get("status") or ""),
                    "stage": dict(stage) if stage is not None else {},
                }
        except Exception:
            continue
    return best


def _explicit_user_pause(run: dict[str, Any]) -> bool:
    project_dir = Path(str(run.get("project_dir") or ""))
    return bool(project_dir and (project_dir / ".project_paused").is_file())


def _write_wake(root: Path, run: dict[str, Any]) -> dict[str, Any]:
    wake = root / "data" / "diagnostics" / "boot_guardian" / "autoresume_wake.json"
    existing = _read_json(wake) if wake.is_file() else {}
    video_id = str(run.get("video_id") or "")
    run_id = str(run.get("run_id") or "")
    if existing:
        same = (
            str(existing.get("action") or "") == "wake_existing_full_cycle"
            and str(existing.get("video_id") or "") == video_id
            and str(existing.get("run_id") or "") == run_id
        )
        if same:
            return {"status": "WAKE_ALREADY_PRESENT", "path": str(wake)}
        return {"status": "WAKE_BUSY_OTHER_RUN", "path": str(wake), "existing": existing}
    payload = {
        "version": VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "created_epoch": time.time(),
        "action": "wake_existing_full_cycle",
        "video_id": video_id,
        "run_id": run_id,
        "source": "production_continuity_guardian",
        "pipeline_status": str(run.get("run_status") or ""),
        "continuity": {
            "stage": str((run.get("stage") or {}).get("stage") or ""),
            "source_db": str(run.get("db") or ""),
            "checkpoint_reset": False,
            "tts_cache_deleted": False,
        },
    }
    atomic_write_json(wake, payload)
    return {"status": "WAKE_WRITTEN", "path": str(wake)}


def _state_path(root: Path) -> Path:
    return root / "data" / "diagnostics" / "production_continuity" / "guardian.json"


def _intent_path(root: Path) -> Path:
    return root / "data" / "diagnostics" / "production_continuity" / "maintenance_intent.json"


def snapshot(root: str | Path) -> dict[str, Any]:
    root = Path(root).resolve()
    ages = _activity_ages(root)
    run = _latest_recoverable(root)
    listener = _listener_pid()
    return {
        "version": VERSION,
        "at": time.time(),
        "listener_pid": listener,
        **ages,
        "recoverable": run,
        "user_paused": _explicit_user_pause(run) if run else False,
    }


def _trim_restarts(values: list[Any], now: float) -> list[float]:
    return [float(x) for x in values if now - float(x) <= RESTART_WINDOW_SECONDS]


def _restart(root: Path, snap: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """Legacy compatibility shim.

    UI restart authority belongs exclusively to streamlit_supervisor_a16.
    Keeping this function non-operative prevents future callers from creating
    a second recovery loop.
    """
    return {
        "status": "UI_SUPERVISOR_OWNS_RECOVERY",
        "restart_performed": False,
    }

def guardian_cycle(root: str | Path, state: dict[str, Any] | None = None) -> dict[str, Any]:
    root = Path(root).resolve()
    state = dict(state or {})
    # The durable job server is independent from Streamlit. Keep it alive even
    # when no browser/UI is open so queued/running media work survives UI restarts.
    try:
        from novelfinder.services.durable_job_client import ensure_server
        state["job_server"] = ensure_server(root)
    except Exception as exc:
        state["job_server"] = {"running": False, "error": f"{type(exc).__name__}: {exc}"[:500]}
    snap = snapshot(root)
    durable = _durable_production_status(root)
    snap["durable_production"] = durable
    run = dict(snap.get("recoverable") or {})
    result: dict[str, Any] = {"snapshot": snap, "action": {"status": "OBSERVE"}}

    # An explicit user pause is an authority boundary.
    if run and bool(snap.get("user_paused")):
        result["action"] = {"status": "USER_PAUSE_RESPECTED"}
        return result

    listener = int(snap.get("listener_pid") or 0)
    hb_age = float(snap.get("heartbeat_age") or 1e9)
    progress_age = float(snap.get("progress_age") or 1e9)

    # Single restart authority:
    # - durable Job Server owns production continuity;
    # - streamlit_supervisor_a16 alone owns UI restart/recovery;
    # - this guardian never recycles Streamlit.
    if bool(durable.get("active")) and bool(durable.get("healthy")):
        result["action"] = {
            "status": "PRODUCTION_HEALTHY_UI_INDEPENDENT",
            "job_id": str(durable.get("job_id") or ""),
            "kind": str(durable.get("kind") or ""),
        }
    elif listener and (hb_age < 60.0 or progress_age < 60.0):
        intent = _intent_path(root)
        if intent.is_file():
            old = _read_json(intent)
            old.update(status="RECOVERED_HEALTHY", recovered_at=time.time(), listener_pid=listener)
            atomic_write_json(intent, old)
        result["action"] = {"status": "HEALTHY"}
    elif not listener:
        result["action"] = {
            "status": "UI_SUPERVISOR_OWNS_RECOVERY",
            "reason": "no_listener",
        }
    elif hb_age >= HEARTBEAT_STALE_SECONDS and progress_age >= PROGRESS_STALE_SECONDS:
        result["action"] = {
            "status": "UI_SUPERVISOR_OWNS_RECOVERY",
            "reason": "ui_or_activity_stale",
        }

    return result


def start_guardian(root: str | Path) -> dict[str, Any]:
    root = Path(root).resolve()
    state_path = _state_path(root)
    prior = _read_json(state_path)
    pid = int(prior.get("guardian_pid") or 0)
    if _pid_alive(pid):
        return {"version": VERSION, "status": "ALREADY_RUNNING", "pid": pid}

    command = [sys.executable, "-m", "novelfinder.services.production_continuity_guardian", "--daemon", str(root)]
    flags = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) | int(getattr(subprocess, "DETACHED_PROCESS", 0)) | int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    proc = subprocess.Popen(
        command, cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True,
        env={**os.environ, "PYTHONPATH": str(root)},
    )
    payload = {
        "version": VERSION, "status": "STARTED", "guardian_pid": int(proc.pid),
        "started_at": time.time(), "restarts": _trim_restarts(list(prior.get("restarts") or []), time.time()),
    }
    atomic_write_json(state_path, payload)
    return payload


def _daemon(root: Path) -> int:
    state_path = _state_path(root)
    state = _read_json(state_path)
    state.update(version=VERSION, guardian_pid=os.getpid(), status="RUNNING", started_at=state.get("started_at") or time.time())
    atomic_write_json(state_path, state)
    while True:
        try:
            result = guardian_cycle(root, state)
            state.update(
                status="RUNNING", guardian_pid=os.getpid(), heartbeat_at=time.time(),
                last_snapshot=result.get("snapshot"), last_cycle_action=result.get("action"),
            )
            state["restarts"] = _trim_restarts(list(state.get("restarts") or []), time.time())
            atomic_write_json(state_path, state)
        except Exception as exc:
            state.update(status="DEGRADED", heartbeat_at=time.time(), last_error=f"{type(exc).__name__}: {exc}"[:1200])
            atomic_write_json(state_path, state)
        time.sleep(LOOP_SECONDS)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--daemon":
        raise SystemExit(_daemon(Path(sys.argv[2]).resolve()))
    if len(sys.argv) == 3 and sys.argv[1] == "--snapshot":
        print(json.dumps(snapshot(Path(sys.argv[2]).resolve()), ensure_ascii=False, indent=2, default=str))
        raise SystemExit(0)
    raise SystemExit(2)
