"""Heart watchdog: an independent, simple, PATIENT guardian of the autonomous
self-maintenance loop (codex_solo_autorun_a15182 -- the "heart").

Why this exists
---------------
A self-maintaining system cannot repair its own core loop while that loop is
the thing that is down (bootstrap problem). This watchdog is deliberately
SEPARATE from and SIMPLER than the loop: minimal dependencies, rarely changes,
so it is the stable outer ring that keeps the heart beating.

It solves the real recurring pain: the loop's first cycle is HEAVY (backlog
reconciliation, ~3 min) and shows no progress meanwhile, so it LOOKS hung and
gets killed prematurely -- leaving a stale PID and restart friction. This
watchdog is patient: it only intervenes on a TRUE stall (no cycle advance AND
no last_success AND no CPU movement for a long grace window), never on a slow
but working cycle.

Safety-net for self-modification of the heart
---------------------------------------------
When the loop is observed healthy, the watchdog snapshots the heart source to a
known-good copy. If the heart later enters a crash/stall loop AND its source has
changed since the last good snapshot (i.e. a self-applied change broke it), the
watchdog rolls the heart back to the snapshot before restarting. That is what
lets the system safely maintain its own heart: a bad change to the core is
auto-reverted by the outer ring.

Nothing here mutates the loop's databases or logic; it only starts/stops the
process and restores a byte-for-byte snapshot on rollback.
"""
from __future__ import annotations
from novelfinder.core.config import derive_project_root

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = derive_project_root()
WORK = ROOT / "data" / "work_control" / "a11313a_codex_solo"
PID_FILE = WORK / "autorun_a15182.pid"
STATUS_FILE = WORK / "autorun_a15182_status.json"
STATE_FILE = WORK / "heart_watchdog_state.json"
SNAPSHOT_DIR = ROOT / "backups" / "heart_snapshots"
HEART_SOURCE = ROOT / "novelfinder" / "services" / "codex_solo_autorun_a15182.py"

VENV_PYTHON = ROOT / "venv" / "Scripts" / "python.exe"
LAUNCH_ARGS = ["-m", "novelfinder.services.codex_solo_autorun_a15182"]

# A stall must persist THIS long with zero progress before we act. Deliberately
# generous so a heavy-but-working cycle is never killed (the whole point).
HANG_GRACE_SECONDS = 1200.0        # 20 min of total silence = truly stuck
# Snapshot the heart as known-good only after it has been healthy this long.
HEALTHY_SNAPSHOT_SECONDS = 300.0   # 5 min of healthy running
# Crash-loop brake: more than this many restarts in the window => stop + alert.
MAX_RESTARTS_IN_WINDOW = 3
RESTART_WINDOW_SECONDS = 1800.0    # 30 min
_MKDIR_CACHE: set[str] = set()


def _utc() -> float:
    return time.time()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    _wj_pd = str(path.parent)
    if _wj_pd not in _MKDIR_CACHE:
        path.parent.mkdir(parents=True, exist_ok=True)
        _MKDIR_CACHE.add(_wj_pd)
    tmp = path.with_suffix(path.suffix + ".tmp." + os.urandom(4).hex())
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _pid_alive(pid: Any) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        import psutil  # type: ignore
        return psutil.pid_exists(pid)
    except Exception:
        pass
    # Fallback: tasklist on Windows.
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True, text=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return str(pid) in (out.stdout or "")
    except Exception:
        return False


def _proc_cpu(pid: Any) -> float:
    try:
        import psutil  # type: ignore
        return float(psutil.Process(int(pid)).cpu_times().user + psutil.Process(int(pid)).cpu_times().system)
    except Exception:
        return -1.0


def _loop_pid() -> int | None:
    status = _read_json(STATUS_FILE)
    pid = status.get("pid")
    try:
        return int(pid)
    except (TypeError, ValueError):
        return None


def _kill_tree(pid: int) -> None:
    try:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass


def snapshot_heart(reason: str = "healthy") -> dict[str, Any]:
    _snap_pd = str(SNAPSHOT_DIR)
    if _snap_pd not in _MKDIR_CACHE:
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        _MKDIR_CACHE.add(_snap_pd)
    good = SNAPSHOT_DIR / "heart_known_good.py"
    shutil.copy2(HEART_SOURCE, good)
    meta = {
        "snapshotted_at": datetime.now(timezone.utc).isoformat(),
        "reason": reason,
        "source": str(HEART_SOURCE),
        "size": HEART_SOURCE.stat().st_size,
    }
    _write_json(SNAPSHOT_DIR / "heart_known_good.meta.json", meta)
    return meta


def rollback_heart() -> bool:
    good = SNAPSHOT_DIR / "heart_known_good.py"
    if not good.is_file():
        return False
    # Keep a copy of the broken version for forensics before reverting.
    try:
        broken = SNAPSHOT_DIR / f"heart_broken_{int(_utc())}.py"
        shutil.copy2(HEART_SOURCE, broken)
    except Exception:
        pass
    shutil.copy2(good, HEART_SOURCE)
    return True


def _heart_changed_since_snapshot() -> bool:
    good = SNAPSHOT_DIR / "heart_known_good.py"
    if not good.is_file():
        return False
    try:
        return good.read_bytes() != HEART_SOURCE.read_bytes()
    except OSError:
        return False


def start_heart() -> dict[str, Any]:
    try:
        PID_FILE.unlink()
    except OSError:
        pass
    py = str(VENV_PYTHON) if VENV_PYTHON.is_file() else sys.executable
    proc = subprocess.Popen(
        [py, *LAUNCH_ARGS],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=(
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
        ),
    )
    return {"launched_pid": proc.pid, "python": py}


def evaluate(state: dict[str, Any]) -> dict[str, Any]:
    """Classify the heart: HEALTHY / DEAD / HUNG, comparing to prior state."""
    status = _read_json(STATUS_FILE)
    pid = _loop_pid()
    now = _utc()
    cycle = status.get("cycle_number")
    last_success = str(status.get("last_success_at") or "")
    cpu = _proc_cpu(pid) if pid else -1.0

    alive = _pid_alive(pid) if pid else False

    prev_cycle = state.get("cycle")
    prev_success = state.get("last_success")
    prev_cpu = state.get("cpu")
    progressed = (
        cycle != prev_cycle
        or last_success != prev_success
        or (isinstance(cpu, float) and isinstance(prev_cpu, (int, float)) and cpu - prev_cpu > 0.5)
    )

    if not alive:
        verdict = "DEAD"
    elif progressed:
        verdict = "HEALTHY"
    else:
        # No progress since last check. Only "HUNG" once the silence has
        # persisted past the generous grace window (heavy cycles are fine).
        silent_since = float(state.get("silent_since") or now)
        verdict = "HUNG" if (now - silent_since) >= HANG_GRACE_SECONDS else "HEALTHY_SLOW"

    return {
        "verdict": verdict, "pid": pid, "alive": alive, "cycle": cycle,
        "last_success": last_success, "cpu": cpu, "progressed": progressed, "now": now,
    }


def watch_once() -> dict[str, Any]:
    state = _read_json(STATE_FILE)
    ev = evaluate(state)
    now = ev["now"]
    action = "none"

    # Update stall tracking.
    if ev["progressed"] or ev["verdict"] == "DEAD":
        state["silent_since"] = now
        state["healthy_since"] = state.get("healthy_since") or now
    else:
        state.setdefault("silent_since", now)

    restarts = [t for t in (state.get("restarts") or []) if now - float(t) <= RESTART_WINDOW_SECONDS]

    if ev["verdict"] in ("DEAD", "HUNG"):
        if len(restarts) >= MAX_RESTARTS_IN_WINDOW:
            action = "crash_loop_halt"
            # If a self-applied change broke the heart, revert it before giving up.
            if _heart_changed_since_snapshot() and rollback_heart():
                action = "rollback_and_restart"
                if ev["pid"] and ev["verdict"] == "HUNG":
                    _kill_tree(int(ev["pid"]))
                start_heart()
                restarts.append(now)
        else:
            if ev["verdict"] == "HUNG" and ev["pid"]:
                _kill_tree(int(ev["pid"]))
            start_heart()
            action = "restart"
            restarts.append(now)
        state["healthy_since"] = None
    elif ev["verdict"] == "HEALTHY":
        # Snapshot the heart as known-good after sustained health.
        healthy_since = state.get("healthy_since") or now
        state["healthy_since"] = healthy_since
        if now - float(healthy_since) >= HEALTHY_SNAPSHOT_SECONDS and _heart_changed_since_snapshot():
            snapshot_heart("sustained_health")
            action = "snapshot"

    state.update({
        "cycle": ev["cycle"], "last_success": ev["last_success"], "cpu": ev["cpu"],
        "restarts": restarts, "last_check": now, "last_verdict": ev["verdict"],
        "last_action": action,
    })
    _write_json(STATE_FILE, state)
    ev["action"] = action
    return ev


def run(interval_seconds: float = 60.0) -> int:
    """Persistent watchdog loop. Register as a Windows scheduled task for
    reboot-survivable guardianship of the heart."""
    while True:
        try:
            ev = watch_once()
            print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(), **{k: ev[k] for k in ("verdict", "action", "cycle", "pid")}}, default=str), flush=True)
        except Exception as exc:  # noqa: BLE001 - the guardian must never die on a transient error
            print(f"watchdog_tick_error: {type(exc).__name__}: {exc}", flush=True)
        # Continuous defensive self-awareness: the security self-scan is
        # resource-aware and throttled (1x/hour) internally, so calling it every
        # tick is cheap and keeps the vulnerability report fresh without touching
        # the spine loop. Failures never affect the guardian's core duty.
        try:
            from novelfinder.services.security_scan_a16 import produce_security_scan_if_due
            sec = produce_security_scan_if_due(ROOT)
            if str(sec.get("status")) == "SCANNED":
                print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(), "security_scan": sec}, default=str), flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"security_scan_tick_error: {type(exc).__name__}: {exc}", flush=True)
        # Fleet defense: keep worker SSH locked to the current public IP (survives
        # dynamic-IP changes) and monitor each worker's security posture. Both are
        # throttled internally and fail soft when AWS creds are expired.
        try:
            from novelfinder.services.worker_access_sync_a16 import produce_access_sync_if_due
            syn = produce_access_sync_if_due()
            if syn.get("changed"):
                print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(), "access_sync": syn}, default=str), flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"access_sync_tick_error: {type(exc).__name__}: {exc}", flush=True)
        try:
            from novelfinder.services.worker_defense_a16 import produce_worker_defense_if_due
            wd = produce_worker_defense_if_due(ROOT)
            if str(wd.get("status")) == "CHECKED" and wd.get("high_risk"):
                print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(), "worker_defense_ALERT": wd}, default=str), flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"worker_defense_tick_error: {type(exc).__name__}: {exc}", flush=True)
        # Free self-research (bounded): learn useful skills from the web, one seed
        # topic/hour on an idle machine. Stored as PASSIVE reference knowledge
        # (tagged untrusted) -- never a command, never drives code or actions.
        try:
            from novelfinder.services.research_knowledge_a16 import produce_research_if_due
            rk = produce_research_if_due(ROOT)
            if str(rk.get("status")) == "INGESTED":
                print(json.dumps({"ts": datetime.now(timezone.utc).isoformat(), "research": rk}, default=str), flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"research_tick_error: {type(exc).__name__}: {exc}", flush=True)
        time.sleep(max(15.0, interval_seconds))


if __name__ == "__main__":
    if "--once" in sys.argv:
        print(json.dumps(watch_once(), default=str, ensure_ascii=False, indent=2))
    else:
        raise SystemExit(run())
