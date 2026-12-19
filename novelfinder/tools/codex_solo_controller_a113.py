from __future__ import annotations

"""Command-line controller for the installed Codex Solo safety runtime."""
from novelfinder.core.config import derive_project_root

import argparse
import json
import os
from pathlib import Path
import signal
import time
from typing import Any

from novelfinder.services.completion_bigpack_runtime_a113 import CodexSoloRuntime
from novelfinder.services.completion_supervisor_a113 import Supervisor


VERSION = "A1.13.12.10.13A-codex-solo-controller-1"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _runtime(root: Path) -> CodexSoloRuntime:
    return CodexSoloRuntime(root, Supervisor(root))


def run_loop(root: Path, interval: float) -> int:
    lock = root / "data" / "work_control" / "a11313a_codex_solo.pid"
    lock.parent.mkdir(parents=True, exist_ok=True)
    if lock.exists():
        try:
            previous = int(lock.read_text(encoding="utf-8").strip())
        except Exception:
            previous = 0
        if _pid_alive(previous):
            print(f"CODEX_SOLO_ALREADY_RUNNING_PID={previous}")
            return 0
        try:
            lock.unlink()
        except OSError:
            print("CODEX_SOLO_LOCK_BUSY")
            return 2
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        print("CODEX_SOLO_LOCK_BUSY")
        return 2
    stopped = {"value": False}

    def stop(*_: Any) -> None:
        stopped["value"] = True

    for event in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
        if event is not None:
            try:
                signal.signal(event, stop)
            except Exception:
                pass
    runtime = _runtime(root)
    print(f"CODEX_SOLO=STARTED PID={os.getpid()} INTERVAL={max(30.0, interval)}")
    try:
        while not stopped["value"]:
            try:
                value = runtime.cycle(scan_first=True)
                print(json.dumps({"status": value.get("status"), "selected": value.get("selected", {}).get("work_id"), "at": value.get("at")}, ensure_ascii=False), flush=True)
            except Exception as exc:
                print(f"CODEX_SOLO_CYCLE_ERROR={type(exc).__name__}:{exc}", flush=True)
            deadline = time.time() + max(30.0, interval)
            while not stopped["value"] and time.time() < deadline:
                time.sleep(min(1.0, deadline - time.time()))
    finally:
        try:
            if lock.exists() and lock.read_text(encoding="utf-8").strip() == str(os.getpid()):
                lock.unlink()
        except Exception:
            pass
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NovelFinder Codex Solo controller (fail-closed)")
    parser.add_argument("--root", default=str(derive_project_root()))
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--loop", type=float, metavar="SECONDS")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--process-snapshot", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.loop is not None:
        return run_loop(root, args.loop)
    runtime = _runtime(root)
    if args.status or args.process_snapshot:
        out = runtime.status(scan_processes=args.process_snapshot)
    else:
        out = runtime.cycle(scan_first=True)
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
