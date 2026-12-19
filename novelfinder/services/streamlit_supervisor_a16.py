"""Self-healing supervisor for the NovelFinder Streamlit interface.

The interface (``streamlit run app.py``, port 8501) can wedge under load: while a
full-app rerun holds the GIL, Tornado cannot answer the browser's websocket pings
and the page shows "Connection timed out", occasionally never recovering. The
heavy pipeline/autopilot work runs in SEPARATE background processes (started by
ABRIR_APP.bat / windows_launcher), so restarting only the UI process is safe --
it reconnects the dashboard without losing dubbing/translation progress, which is
checkpoint-based.

This supervisor polls the health endpoint and restarts the UI ONLY when it is
genuinely down or hung, never when it is merely busy:

* server process gone (nothing listening on 8501, confirmed over a few checks);
* health failing continuously past a patient grace window AND the UI process's
  CPU time is NOT advancing (flat CPU == truly stuck, not doing work).

A busy-but-progressing server (CPU climbing) is left alone, so an in-process
"Fazer ciclo completo" is never interrupted. A crash-loop brake prevents thrash.

Run standalone:  python -m novelfinder.services.streamlit_supervisor_a16 --root C:\\NovelFinder
One-shot check:  python -m novelfinder.services.streamlit_supervisor_a16 --once
"""

from __future__ import annotations

import argparse
import json
import http.client
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Optional

try:  # optional, gives CPU-progress ("busy vs hung") discrimination
    import psutil  # type: ignore

    _HAVE_PSUTIL = True
except Exception:  # noqa: BLE001
    psutil = None  # type: ignore
    _HAVE_PSUTIL = False


ROOT = Path(__file__).resolve().parents[2]
PORT = 8501
HEALTH_URL = f"http://127.0.0.1:{PORT}/_stcore/health"

CHECK_INTERVAL = 10.0          # seconds between probes
HEALTH_TIMEOUT = 5.0           # per-probe timeout
PORT_DOWN_CONFIRM = 3          # consecutive "no listener" checks -> server gone
HANG_SECONDS = 180.0          # health failing this long (process alive) = suspect
CPU_FLAT_EPS = 1.5             # CPU-seconds gained over the window below this = flat/hung
NO_PSUTIL_HANG_FACTOR = 2.0    # without CPU insight, wait twice as long before acting

MAX_RESTARTS = 3               # within RESTART_WINDOW ...
RESTART_WINDOW = 1800.0        # ... 30 minutes ...
CRASH_LOOP_BACKOFF = 1800.0    # ... then back off this long
_MKDIR_CACHE: set[str] = set()


def _diag_dir(root: Path) -> Path:
    return root / "data" / "diagnostics" / "interface"


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    _awj_pd = str(path.parent)
    if _awj_pd not in _MKDIR_CACHE:
        path.parent.mkdir(parents=True, exist_ok=True)
        _MKDIR_CACHE.add(_awj_pd)
    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", prefix=path.name + ".", suffix=".tmp",
        dir=path.parent, delete=False,
    )
    tmp = Path(handle.name)
    try:
        with handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _log(root: Path, message: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}"
    try:
        log_path = _diag_dir(root) / "streamlit_supervisor.log"
        _log_pd = str(log_path.parent)
        if _log_pd not in _MKDIR_CACHE:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            _MKDIR_CACHE.add(_log_pd)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
    print(line, flush=True)


def health_ok() -> bool:
    connection = None
    healthy = False
    try:
        connection = http.client.HTTPConnection(
            "127.0.0.1", PORT, timeout=HEALTH_TIMEOUT,
        )
        connection.request("GET", "/_stcore/health")
        response = connection.getresponse()
        body = response.read(32).decode("ascii", "ignore").strip().lower()
        healthy = int(response.status) == 200 and "ok" in body
    except Exception:  # noqa: BLE001 - any failure counts as "not healthy"
        healthy = False
    if connection is not None:
        try:
            connection.close()
        except Exception:  # noqa: BLE001 - close failure fails closed
            healthy = False
    return healthy


def _listener_pid() -> Optional[int]:
    """PID listening on PORT, or None if nothing is listening."""
    if _HAVE_PSUTIL:
        try:
            for conn in psutil.net_connections(kind="inet"):
                laddr = getattr(conn, "laddr", None)
                if (
                    laddr
                    and getattr(laddr, "port", None) == PORT
                    and conn.status == psutil.CONN_LISTEN
                ):
                    return conn.pid
            return None
        except Exception:  # noqa: BLE001 - fall through to netstat
            pass
    # Fallback: parse netstat for a LISTENING owner on the port.
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True, text=True, timeout=10,
        ).stdout
    except Exception:  # noqa: BLE001
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
            local = parts[1]
            if local.rsplit(":", 1)[-1] == str(PORT):
                try:
                    return int(parts[4])
                except ValueError:
                    return None
    return None


def _port_listening() -> bool:
    """Cheap check that *something* accepts TCP on the port (no PID needed)."""
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=3):
            return True
    except OSError:
        return False


def _process_cpu_seconds(pid: int) -> Optional[float]:
    if not _HAVE_PSUTIL or pid is None:
        return None
    try:
        t = psutil.Process(pid).cpu_times()
        return float(t.user) + float(t.system)
    except Exception:  # noqa: BLE001
        return None


def _process_create_time(pid: int) -> Optional[float]:
    """Process start time -- identifies a PID across recycling."""
    if not _HAVE_PSUTIL or pid is None:
        return None
    try:
        return float(psutil.Process(pid).create_time())
    except Exception:  # noqa: BLE001
        return None


def _kill_pid_tree(root: Path, pid: int) -> None:
    """Stop only the Streamlit listener process.

    Heavy jobs/job-server processes are intentionally outside UI authority.
    Never use taskkill /T here: a job server may have been spawned by the UI
    during bootstrap and must survive a dashboard recycle.
    """
    try:
        if _HAVE_PSUTIL:
            process = psutil.Process(pid)
            process.terminate()
            try:
                process.wait(timeout=8)
            except psutil.TimeoutExpired:
                process.kill()
                process.wait(timeout=4)
        else:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True, text=True, timeout=30,
            )
        _log(root, f"restart: stopped UI listener PID {pid} only; external workers preserved")
    except Exception as exc:  # noqa: BLE001
        _log(root, f"restart: stop UI listener PID {pid} failed: {exc}")

def _relaunch_streamlit(root: Path) -> bool:
    """Start a fresh detached `streamlit run app.py` (headless for the restart)."""
    venv_python = root / "venv" / "Scripts" / "python.exe"
    python_exe = str(venv_python if venv_python.exists() else Path(sys.executable))
    CREATE_NEW_PROCESS_GROUP = 0x00000200
    CREATE_NO_WINDOW = 0x08000000
    NORMAL_PRIORITY_CLASS = 0x00000020
    try:
        subprocess.Popen(
            [
                python_exe, "-m", "streamlit", "run", "app.py",
                "--server.address=127.0.0.1",
                "--server.port=8501",
                "--server.headless=true",
                "--server.fileWatcherType=none",
            ],
            cwd=str(root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            # DETACHED_PROCESS + CREATE_NO_WINDOW can raise WinError 87 /
            # OSError(EINVAL) on some Windows builds. The supervisor itself
            # remains alive, so a hidden new process group is sufficient.
            creationflags=CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW | NORMAL_PRIORITY_CLASS,
            close_fds=False,
        )
        _log(root, "restart: relaunched `streamlit run app.py` on fixed port 8501 (detached, headless)")
        return True
    except Exception as exc:  # noqa: BLE001
        _log(root, f"restart: relaunch FAILED: {exc}")
        return False


def _restart_ui(root: Path) -> bool:
    pid = _listener_pid()
    if pid:
        _kill_pid_tree(root, pid)
        time.sleep(3.0)
    ok = _relaunch_streamlit(root)
    # Give the new server up to ~60s to answer.
    if ok:
        for _ in range(12):
            time.sleep(5.0)
            if health_ok():
                _log(root, "restart: new interface is healthy again")
                return True
        _log(root, "restart: new interface did not report healthy within 60s")
    return ok


def _new_state() -> dict[str, Any]:
    return {
        "first_healthy_seen": False,
        "no_listener_count": 0,
        "health_fail_since": None,   # monotonic ts
        "cpu_at_fail_start": None,   # cpu seconds
        "baseline_pid": None,        # pid the cpu baseline belongs to
        "baseline_create_time": None,  # start time of that pid (recycle guard)
        "restart_times": [],         # monotonic ts of recent restarts
        "backoff_until": 0.0,        # monotonic ts
        "last_status": "starting",
    }


def _record_status(root: Path, state: dict[str, Any], status: str, extra: dict[str, Any] | None = None) -> None:
    state["last_status"] = status
    snapshot = {
        "status": status,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "health_url": HEALTH_URL,
        "first_healthy_seen": state["first_healthy_seen"],
        "psutil": _HAVE_PSUTIL,
        "recent_restarts": len(state["restart_times"]),
    }
    if extra:
        snapshot.update(extra)
    try:
        _atomic_write_json(_diag_dir(root) / "streamlit_supervisor.json", snapshot)
    except OSError:
        pass


def check_once(root: Path, state: dict[str, Any]) -> str:
    """Evaluate health once, act if needed, return a short status string."""
    now = time.monotonic()

    if health_ok():
        if not state["first_healthy_seen"]:
            _log(root, "supervisor armed: interface is healthy")
        state["first_healthy_seen"] = True
        state["no_listener_count"] = 0
        state["health_fail_since"] = None
        state["cpu_at_fail_start"] = None
        _record_status(root, state, "HEALTHY")
        return "HEALTHY"

    # Not healthy. Never act before we have ever seen the server up (cold start).
    if not state["first_healthy_seen"]:
        _record_status(root, state, "WAITING_FIRST_HEALTHY")
        return "WAITING_FIRST_HEALTHY"

    # Crash-loop brake.
    if now < state["backoff_until"]:
        _record_status(root, state, "BACKOFF", {"backoff_remaining_s": round(state["backoff_until"] - now)})
        return "BACKOFF"

    pid = _listener_pid()
    listening = pid is not None or _port_listening()

    # Case A: nothing is listening -> the server process is gone.
    if not listening:
        state["no_listener_count"] += 1
        if state["no_listener_count"] >= PORT_DOWN_CONFIRM:
            _log(root, "interface DOWN: no process listening on 8501 -> restarting")
            return _do_restart(root, state, now, reason="no_listener")
        _record_status(root, state, "NO_LISTENER_CONFIRMING", {"count": state["no_listener_count"]})
        return "NO_LISTENER_CONFIRMING"

    state["no_listener_count"] = 0

    # Case B: process alive but health failing. Distinguish busy from hung.
    def _arm_baseline(target_pid: Optional[int]) -> None:
        state["health_fail_since"] = now
        state["cpu_at_fail_start"] = _process_cpu_seconds(target_pid) if target_pid else None
        state["baseline_pid"] = target_pid
        state["baseline_create_time"] = (
            _process_create_time(target_pid) if target_pid else None
        )

    if state["health_fail_since"] is None:
        _arm_baseline(pid)
        _record_status(root, state, "UNHEALTHY_OBSERVING")
        return "UNHEALTHY_OBSERVING"

    # The CPU baseline may not have been capturable on the first unhealthy
    # sample (PID unresolved, or a transient psutil error). Capture it as soon
    # as that becomes possible and restart the window -- while psutil exists we
    # must never fall through to a kill that had no CPU evidence at all.
    if _HAVE_PSUTIL and state["cpu_at_fail_start"] is None and pid:
        _arm_baseline(pid)
        _record_status(root, state, "UNHEALTHY_OBSERVING")
        return "UNHEALTHY_OBSERVING"

    elapsed = now - state["health_fail_since"]
    grace = HANG_SECONDS if _HAVE_PSUTIL else HANG_SECONDS * NO_PSUTIL_HANG_FACTOR
    if elapsed < grace:
        _record_status(root, state, "UNHEALTHY_GRACE", {"elapsed_s": round(elapsed)})
        return "UNHEALTHY_GRACE"

    if _HAVE_PSUTIL:
        # Only a same-process, successfully-read, genuinely flat CPU may kill.
        if not pid:
            _log(root, "interface unresponsive but PID unresolved -> deferring (no kill without evidence)")
            _arm_baseline(None)
            _record_status(root, state, "PID_UNRESOLVED_DEFERRED")
            return "PID_UNRESOLVED_DEFERRED"
        if (
            pid != state["baseline_pid"]
            or _process_create_time(pid) != state["baseline_create_time"]
        ):
            _log(root, "interface PID changed since the CPU baseline -> re-arming (no kill)")
            _arm_baseline(pid)
            _record_status(root, state, "PID_CHANGED_DEFERRED")
            return "PID_CHANGED_DEFERRED"
        cpu_now = _process_cpu_seconds(pid)
        if cpu_now is None:
            # A failed reading is NOT evidence of a flat CPU.
            _log(root, "interface CPU unreadable -> deferring (no kill without evidence)")
            _arm_baseline(pid)
            _record_status(root, state, "CPU_UNREADABLE_DEFERRED")
            return "CPU_UNREADABLE_DEFERRED"
        delta = cpu_now - float(state["cpu_at_fail_start"])
        if delta >= CPU_FLAT_EPS:
            # Still burning CPU -> genuinely working; give it another window.
            _log(root, f"interface busy (CPU +{delta:.1f}s over {elapsed:.0f}s) -> not restarting")
            _arm_baseline(pid)
            _record_status(root, state, "BUSY_DEFERRED", {"cpu_delta_s": round(delta, 1)})
            return "BUSY_DEFERRED"
        _log(root, f"interface HUNG: health failing {elapsed:.0f}s, CPU flat (+{delta:.1f}s) -> restarting")
        return _do_restart(root, state, now, reason="hung_flat_cpu")

    # No psutil at all: we waited the doubled window with no CPU insight.
    _log(root, f"interface unresponsive {elapsed:.0f}s (no CPU insight) -> restarting")
    return _do_restart(root, state, now, reason="unresponsive_no_psutil")


def _do_restart(root: Path, state: dict[str, Any], now: float, *, reason: str) -> str:
    # Trim restart history to the window and enforce the crash-loop brake.
    state["restart_times"] = [t for t in state["restart_times"] if now - t < RESTART_WINDOW]
    if len(state["restart_times"]) >= MAX_RESTARTS:
        state["backoff_until"] = now + CRASH_LOOP_BACKOFF
        _log(root, f"crash-loop brake: {MAX_RESTARTS} restarts within {int(RESTART_WINDOW/60)} min -> backing off {int(CRASH_LOOP_BACKOFF/60)} min")
        _record_status(root, state, "CRASH_LOOP_BACKOFF", {"reason": reason})
        return "CRASH_LOOP_BACKOFF"

    state["restart_times"].append(now)
    _record_status(root, state, "RESTARTING", {"reason": reason})
    ok = _restart_ui(root)
    # Reset failure tracking; the next loop re-confirms health.
    state["health_fail_since"] = None
    state["cpu_at_fail_start"] = None
    state["no_listener_count"] = 0
    _record_status(root, state, "RESTARTED" if ok else "RESTART_FAILED", {"reason": reason})
    return "RESTARTED" if ok else "RESTART_FAILED"


def _pid_file(root: Path) -> Path:
    return _diag_dir(root) / "streamlit_supervisor.pid"


def _acquire_supervisor_lock(root: Path):
    """OS file lock singleton; released by the OS if the owner dies."""
    try:
        lock_path = _diag_dir(Path(root)) / "streamlit_supervisor.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock_path, "a+b")
    except OSError:
        return None
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            handle.close()
        except OSError:
            pass
        return None
    return handle


def _release_supervisor_lock(handle) -> None:
    if handle is None:
        return
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        try:
            handle.close()
        except OSError:
            pass


def _another_supervisor_alive(root: Path) -> bool:
    """True only when a LIVE process that really is this supervisor holds the slot.

    A stale pid file (hard kill, crash, reboot) must not disable self-healing
    forever, and a RECYCLED pid belonging to some unrelated process must not be
    mistaken for a running supervisor -- so the pid's identity is verified via
    its command line before we stand down.
    """
    pf = _pid_file(root)
    try:
        existing = int(pf.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    if existing <= 0 or existing == os.getpid():
        return False
    if not _HAVE_PSUTIL:
        # Identity cannot be verified here; treat the slot as stale and take
        # over rather than leaving the interface permanently unguarded.
        return False
    try:
        if not psutil.pid_exists(existing):
            return False
        proc = psutil.Process(existing)
        blob = " ".join(proc.cmdline() or []) + " " + (proc.name() or "")
    except Exception:  # noqa: BLE001
        return False
    return "streamlit_supervisor" in blob.lower()


def run(root: Path = ROOT, interval: float = CHECK_INTERVAL) -> None:
    lock = _acquire_supervisor_lock(root)
    if lock is None:
        _log(root, "another supervisor instance holds the lock -> exiting")
        return
    try:
        _run_locked(root, interval)
    finally:
        _release_supervisor_lock(lock)


def _run_locked(root: Path, interval: float) -> None:
    if _another_supervisor_alive(root):
        _log(root, "another supervisor instance is already running -> exiting")
        return
    try:
        _pid_file(root).parent.mkdir(parents=True, exist_ok=True)
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(_pid_file(root), str(os.getpid()), encoding="utf-8")
    except OSError:
        pass
    _log(root, f"Streamlit supervisor started (psutil={_HAVE_PSUTIL}, interval={interval}s)")
    state = _new_state()
    try:
        while True:
            try:
                check_once(root, state)
            except Exception as exc:  # noqa: BLE001 - a probe error must not kill the guard
                _log(root, f"supervisor loop error: {type(exc).__name__}: {exc}")
            time.sleep(interval)
    except KeyboardInterrupt:
        _log(root, "supervisor stopped (KeyboardInterrupt)")
    finally:
        try:
            if _pid_file(root).read_text(encoding="utf-8").strip() == str(os.getpid()):
                _pid_file(root).unlink(missing_ok=True)
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Self-healing Streamlit interface supervisor")
    parser.add_argument("--root", default=str(ROOT), help="NovelFinder project root")
    parser.add_argument("--interval", type=float, default=CHECK_INTERVAL, help="seconds between health checks")
    parser.add_argument("--once", action="store_true", help="run a single check and print the status, then exit")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.once:
        state = _new_state()
        # A single check cannot 'arm' (needs a prior healthy), so report raw health too.
        raw = "healthy" if health_ok() else "unhealthy"
        state["first_healthy_seen"] = raw == "healthy"
        status = check_once(root, state)
        print(json.dumps({"raw_health": raw, "status": status, "psutil": _HAVE_PSUTIL, "listener_pid": _listener_pid()}, ensure_ascii=False))
        return 0
    run(root=root, interval=args.interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
