"""Controlled self-restart for the NovelFinder Streamlit listener."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

from novelfinder.services.safe_io import atomic_write_json

VERSION = "controlled-streamlit-restart-a1"

RESTART_LOCK_STALE_SECONDS = 90.0

def _restart_lock_path(root: Path) -> Path:
    return root / "data" / "diagnostics" / "streamlit_restart.lock"

def _acquire_restart_lock(root: Path, target_pid: int) -> tuple[bool, dict[str, Any]]:
    path = _restart_lock_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    try:
        if path.is_file():
            try:
                current = json.loads(path.read_text(encoding="utf-8-sig"))
            except Exception:
                current = {}
            created = float(current.get("created_at") or 0.0)
            if created and now - created < RESTART_LOCK_STALE_SECONDS:
                return False, current
            try:
                path.unlink()
            except OSError:
                return False, current
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        payload = {
            "version": VERSION,
            "created_at": now,
            "request_pid": os.getpid(),
            "target_pid": int(target_pid),
        }
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        return True, payload
    except FileExistsError:
        try:
            return False, json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            return False, {}

def _release_restart_lock(root: Path) -> None:
    try:
        _restart_lock_path(root).unlink(missing_ok=True)
    except Exception:
        pass


def _owns_listener(pid: int, port: int = 8501) -> bool:
    try:
        import psutil  # type: ignore
        return any(conn.status == psutil.CONN_LISTEN and conn.laddr and int(conn.laddr.port) == port and conn.pid == pid for conn in psutil.net_connections(kind="tcp"))
    except Exception:
        return False


def request_restart(root: str | Path, *, pid: int, dry_run: bool = False) -> dict[str, Any]:
    root_path = Path(root).resolve()
    if not _owns_listener(int(pid), 8501):
        return {"version": VERSION, "accepted": False, "status": "PID_DOES_NOT_OWN_8501", "pid": int(pid)}
    if dry_run:
        return {"version": VERSION, "accepted": True, "status": "DRY_RUN_VALIDATED", "pid": int(pid)}

    acquired, lock = _acquire_restart_lock(root_path, int(pid))
    if not acquired:
        return {
            "version": VERSION,
            "accepted": False,
            "status": "RESTART_ALREADY_IN_PROGRESS",
            "pid": int(pid),
            "lock": lock,
        }

    command = [sys.executable, "-m", "novelfinder.services.controlled_streamlit_restart_a1", "--worker", str(int(pid)), str(root_path)]
    flags = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) | int(getattr(subprocess, "DETACHED_PROCESS", 0)) | int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        subprocess.Popen(command, cwd=str(root_path), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    except Exception:
        _release_restart_lock(root_path)
        raise
    return {"version": VERSION, "accepted": True, "status": "RESTART_SCHEDULED", "pid": int(pid)}


def _worker(pid: int, root: Path) -> int:
    evidence_path = root / "data" / "diagnostics" / "system_restart_result.json"
    evidence: dict[str, Any] = {"version": VERSION, "target_pid": pid, "started_at": time.time(), "checkpoint_reset": False}
    try:
        time.sleep(1.5)
        if not _owns_listener(pid, 8501):
            evidence.update(status="TARGET_NO_LONGER_OWNS_8501")
        else:
            import psutil  # type: ignore
            process = psutil.Process(pid); process.terminate()
            try: process.wait(timeout=8)
            except psutil.TimeoutExpired: process.kill(); process.wait(timeout=4)
            evidence.update(status="TARGET_STOPPED")
        from novelfinder.services.completion_native_binding_a113 import _start_streamlit
        started = _start_streamlit(root, port=8501)
        evidence.update(start=started, healthy=bool(started.get("healthy")), finished_at=time.time())
        evidence["status"] = "RESTARTED_HEALTHY" if evidence["healthy"] else "RESTART_START_PENDING"
    except Exception as exc:
        evidence.update(status="RESTART_FAILED", error=type(exc).__name__ + ": " + str(exc)[:800], finished_at=time.time())
    atomic_write_json(evidence_path, evidence)
    _release_restart_lock(root)
    return 0 if evidence.get("healthy") else 1


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--worker":
        raise SystemExit(_worker(int(sys.argv[2]), Path(sys.argv[3]).resolve()))
    raise SystemExit(2)
