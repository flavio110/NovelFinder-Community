from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
import json, os, signal, subprocess, time, uuid

VERSION = "A1.13.12.10.13A.4.3.6"

class LiveExecutionWatchdog:
    """Runs verified entrypoints, checkpoints each probe and records repairable failures."""
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.diag = self.root / "data" / "diagnostics" / "live_execution_watchdog"
        self.work = self.root / "data" / "work_control"
        self.diag.mkdir(parents=True, exist_ok=True); self.work.mkdir(parents=True, exist_ok=True)

    def _write(self, name: str, value: dict) -> Path:
        path = self.work / name
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return path

    def _kill_tree(self, pid: int) -> bool:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=20)
            else:
                os.killpg(os.getpgid(pid), signal.SIGKILL)
            return True
        except Exception:
            return False

    def run(self, *, capability: str, command: list[str], cwd: Path, timeout: float, target_file: str) -> dict:
        run_id = uuid.uuid4().hex
        started = time.monotonic()
        state = {"version": VERSION, "run_id": run_id, "capability": capability, "state": "RUNNING",
                 "started_at": datetime.now(timezone.utc).isoformat(), "target_file": target_file,
                 "heartbeat_at": datetime.now(timezone.utc).isoformat(), "timeout_seconds": timeout}
        self._write("live_execution_watchdog_latest.json", state)
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        kwargs = {"cwd": str(cwd), "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True,
                  "encoding": "utf-8", "errors": "replace", "creationflags": flags}
        if os.name != "nt": kwargs["start_new_session"] = True
        process = subprocess.Popen(command, **kwargs)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
            state.update({"state": "PASS" if process.returncode == 0 else "FAILED", "returncode": process.returncode,
                          "stdout_tail": stdout[-8000:], "stderr_tail": stderr[-8000:]})
        except subprocess.TimeoutExpired:
            killed = self._kill_tree(process.pid)
            try:
                stdout, stderr = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate(timeout=10)
            state.update({"state": "TIMEOUT", "process_tree_killed": killed, "returncode": process.returncode,
                          "stdout_tail": stdout[-8000:], "stderr_tail": stderr[-8000:]})
        finally:
            state.update({"finished_at": datetime.now(timezone.utc).isoformat(),
                          "seconds": round(time.monotonic() - started, 3)})
            self._write("live_execution_watchdog_latest.json", state)
            report = self.diag / f"watchdog_{run_id}.json"
            report.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        if state["state"] != "PASS":
            item = {"id": f"watchdog-{run_id}", "domain": "code", "state": "failed", "stage": "runtime_watchdog",
                    "summary": f"{capability} {state['state'].lower()}", "target_file": target_file,
                    "evidence_path": str(report), "reversible": True, "created_at": state["finished_at"]}
            self._write("live_execution_watchdog_work_item.json", item)
        return state
