"""Cross-process render destination ownership, including surviving FFmpeg children.

A tiny persistent owner file plus an OS byte-range lock makes destination
exclusion atomic. Kernel releases the byte lock if its Python worker dies;
the metadata survives, allowing a new worker to detect a still-running child.
Never delete the owner file: deleting an advisory-lock inode permits split-brain.
"""
from __future__ import annotations

import json
import os
import socket
import time
import uuid
from pathlib import Path
from typing import Any

import psutil


class RenderOwnerBusy(RuntimeError):
    """A renderer may still own or write this destination."""


def _alive(pid: Any, started: Any) -> bool:
    try:
        pid_int = int(pid)
        if pid_int <= 0:
            return False
        process = psutil.Process(pid_int)
        if started is None:
            return bool(process.is_running())
        if abs(float(process.create_time()) - float(started)) > 1.0:
            return False  # PID recycled, not our process.
        return bool(process.is_running() and process.status() != psutil.STATUS_ZOMBIE)
    except psutil.NoSuchProcess:
        return False
    except (psutil.AccessDenied, ValueError, TypeError, OverflowError):
        return True  # Unknown means busy, never a signal to overwrite.


def _stage_process_alive(stage: str) -> bool:
    """Cover a worker killed between spawning FFmpeg and persisting its PID."""
    if not stage:
        return False
    expected = os.path.normcase(os.path.abspath(stage))
    try:
        for item in psutil.process_iter(["name", "cmdline"]):
            try:
                name = str(item.info.get("name") or "").casefold()
                if not (name == "ffmpeg" or name == "ffmpeg.exe"):
                    continue
                args = item.info.get("cmdline") or []
                if any(os.path.normcase(os.path.abspath(str(arg))) == expected for arg in args):
                    return True
            except (psutil.AccessDenied, psutil.ZombieProcess):
                # Process might be the child. Cannot safely prove it is not.
                return True
    except (psutil.AccessDenied, OSError):
        return True
    return False


def _try_lock(stream) -> None:
    stream.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, BlockingIOError) as exc:
        raise RenderOwnerBusy("RENDER_DESTINATION_ALREADY_OWNED") from exc


def _unlock(stream) -> None:
    stream.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class RenderDestinationOwner:
    """Fail closed if a previous FFmpeg child remains alive.

    An owner must wrap *both* recovery adoption and new mux so no other
    worker can race the old output, including the final atomic rename.
    """
    def __init__(self, destination: Path, stage: Path) -> None:
        self.destination = Path(destination).resolve()
        self.stage = Path(stage).resolve()
        self.path = self.destination.with_name("." + self.destination.name + ".render-owner.json")
        self.mutex_path = self.path.with_name(self.path.name + ".mutex")
        self._stream = None
        self._mutex_stream = None
        self._record: dict[str, Any] = {}

    @staticmethod
    def _write(stream, record: dict[str, Any]) -> None:
        blob = json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")
        stream.seek(0)
        stream.write(blob)
        stream.truncate()
        stream.flush()
        os.fsync(stream.fileno())

    def _read(self) -> dict[str, Any]:
        self._stream.seek(0)
        data = self._stream.read(16_385)
        if not data:
            return {}
        if len(data) > 16_384:
            raise RenderOwnerBusy("RENDER_OWNER_METADATA_TOO_LARGE")
        try:
            record = json.loads(data)
            if not isinstance(record, dict):
                raise ValueError("not a dictionary")
            return record
        except (ValueError, UnicodeError) as exc:
            raise RenderOwnerBusy("RENDER_OWNER_METADATA_UNREADABLE") from exc

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink() or self.mutex_path.is_symlink():
            raise RenderOwnerBusy("RENDER_OWNER_PATH_IS_SYMLINK")
        try:
            mutex = self.mutex_path.open("x+b")
        except FileExistsError:
            mutex = self.mutex_path.open("r+b")
        self._mutex_stream = mutex
        stream = None
        try:
            _try_lock(mutex)
            try:
                stream = self.path.open("x+b")
            except FileExistsError:
                stream = self.path.open("r+b")
            self._stream = stream
            previous = self._read()
            if previous.get("status") == "running":
                if previous.get("host") != socket.gethostname():
                    raise RenderOwnerBusy("RENDER_REMOTE_OWNER_UNCERTAIN")
                if (_alive(previous.get("owner_pid"), previous.get("owner_created"))
                    or _alive(previous.get("child_pid"), previous.get("child_created"))
                    or _stage_process_alive(str(previous.get("stage") or ""))):
                    raise RenderOwnerBusy("RENDER_PREVIOUS_PROCESS_STILL_ACTIVE")
            elif previous and previous.get("status") != "released":
                raise RenderOwnerBusy("RENDER_OWNER_UNKNOWN_STATE")
            parent = psutil.Process(os.getpid())
            self._record = {
                "protocol": "novelfinder_render_owner_v1",
                "host": socket.gethostname(),
                "destination": str(self.destination),
                "stage": str(self.stage),
                "owner_pid": os.getpid(),
                "owner_created": parent.create_time(),
                "child_pid": 0,
                "child_created": None,
                "status": "running",
                "lease_id": uuid.uuid4().hex,
                "acquired_at": time.time(),
            }
            self._write(stream, self._record)
            return self
        except BaseException:
            if stream is not None:
                stream.close()
            self._stream = None
            try:
                _unlock(mutex)
            except OSError:
                pass
            mutex.close()
            self._mutex_stream = None
            raise

    def register_child(self, process) -> None:
        if self._stream is None or self._record.get("status") != "running":
            raise RenderOwnerBusy("RENDER_OWNER_NOT_HELD")
        self._record["child_pid"] = int(process.pid)
        self._record["child_created"] = psutil.Process(int(process.pid)).create_time()
        self._record["child_seen_at"] = time.time()
        self._write(self._stream, self._record)

    def child_alive(self) -> bool:
        return (
            _alive(self._record.get("child_pid"), self._record.get("child_created"))
            or _stage_process_alive(str(self._record.get("stage") or ""))
        )

    def __exit__(self, exception_type, exception, trace) -> None:
        if self._stream is None:
            return
        try:
            if not self.child_alive():
                self._record["status"] = "released"
                self._record["released_at"] = time.time()
                self._write(self._stream, self._record)
            # Otherwise leave the owner marked running for crash recovery.
        finally:
            self._stream.close()
            self._stream = None
            _unlock(self._mutex_stream)
            self._mutex_stream.close()
            self._mutex_stream = None
