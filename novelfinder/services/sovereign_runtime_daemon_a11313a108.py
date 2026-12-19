from __future__ import annotations

import json
import msvcrt
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_DIR = ROOT / "data" / "work_control" / "sovereign_runtime"
LOCK_PATH = RUNTIME_DIR / "daemon.lock"
PID_PATH = RUNTIME_DIR / "daemon.pid"


def _acquire_singleton():
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    handle = open(LOCK_PATH, "a+b")
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"0")
        handle.flush()
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def main() -> int:
    lock = _acquire_singleton()
    if lock is None:
        return 0
    from novelfinder.services.safe_io import atomic_write_text
    atomic_write_text(PID_PATH, json.dumps({"pid": os.getpid()}), encoding="utf-8")
    try:
        from .sovereign_runtime_controller_a11313a108 import SovereignController
        controller = SovereignController(ROOT)
        controller.run_forever()
        return 0
    finally:
        try:
            PID_PATH.unlink(missing_ok=True)
        except Exception:
            pass
        try:
            lock.seek(0); msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
        lock.close()


if __name__ == "__main__":
    raise SystemExit(main())
