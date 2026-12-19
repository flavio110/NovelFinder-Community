"""One globally bounded read-only health process, independent of task execution.

The Windows launcher and its real Python child enter the same kill-on-close
Job Object before the launcher is resumed. No process-name killing is used.
"""
from __future__ import annotations
from contextlib import contextmanager
import copy
import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

PROCESS_TIMEOUT_SECONDS = 8.0
CLEANUP_SECONDS = 1.0
INCONCLUSIVE_RETRY_SECONDS = 5.0
MAX_OUTPUT_BYTES = 512 * 1024
_lock = threading.Lock()
_states: dict[tuple[str, bool], dict[str, Any]] = {}
_active: dict[str, Any] | None = None


def _inconclusive(reason: str, *, passive: bool = False, timed_out: bool = False) -> dict[str, Any]:
    return {"eligible": False, "checked": False, "passive": passive,
            "timed_out": timed_out, "reasons": [reason],
            "error": "Verificacao de saude inconclusiva; nenhum trabalho foi iniciado.",
            "storage_path": ""}


class _WindowsJob:
    """Own only the suspended diagnostic launcher and all descendants it creates."""
    def __init__(self) -> None:
        from ctypes import wintypes as w
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.assigned = False
        class Basic(ctypes.Structure):
            _fields_ = [("user", ctypes.c_longlong), ("job_user", ctypes.c_longlong),
                        ("flags", w.DWORD), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
                        ("active", w.DWORD), ("affinity", ctypes.c_size_t),
                        ("priority", w.DWORD), ("scheduling", w.DWORD)]
        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", ctypes.c_ulonglong * 6),
                        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                        ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]
        class ThreadEntry(ctypes.Structure):
            _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("tid", w.DWORD),
                        ("pid", w.DWORD), ("base", w.LONG), ("delta", w.LONG), ("flags", w.DWORD)]
        self.ThreadEntry = ThreadEntry
        signatures = {
            "CreateJobObjectW": ([ctypes.c_void_p, w.LPCWSTR], w.HANDLE),
            "SetInformationJobObject": ([w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD], w.BOOL),
            "AssignProcessToJobObject": ([w.HANDLE, w.HANDLE], w.BOOL),
            "TerminateJobObject": ([w.HANDLE, w.UINT], w.BOOL),
            "QueryInformationJobObject": ([w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p], w.BOOL),
            "CreateToolhelp32Snapshot": ([w.DWORD, w.DWORD], w.HANDLE),
            "Thread32First": ([w.HANDLE, ctypes.POINTER(ThreadEntry)], w.BOOL),
            "Thread32Next": ([w.HANDLE, ctypes.POINTER(ThreadEntry)], w.BOOL),
            "OpenThread": ([w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
            "ResumeThread": ([w.HANDLE], w.DWORD),
            "CloseHandle": ([w.HANDLE], w.BOOL),
        }
        for name, (args, result) in signatures.items():
            function = getattr(self.k, name); function.argtypes = args; function.restype = result
        self.handle = self.k.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = Extended(); limits.basic.flags = 0x2000  # KILL_ON_JOB_CLOSE; no breakaway.
        if not self.k.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.WinError(ctypes.get_last_error()); self.close(); raise error

    def attach_and_resume(self, process: subprocess.Popen) -> None:
        if not self.k.AssignProcessToJobObject(self.handle, int(process._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.assigned = True
        snapshot = self.k.CreateToolhelp32Snapshot(0x4, 0)
        if snapshot == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        resumed = False
        try:
            entry = self.ThreadEntry(); entry.size = ctypes.sizeof(entry)
            available = self.k.Thread32First(snapshot, ctypes.byref(entry))
            while available:
                if entry.pid == process.pid:
                    thread = self.k.OpenThread(0x2, False, entry.tid)
                    if not thread:
                        raise ctypes.WinError(ctypes.get_last_error())
                    try:
                        if self.k.ResumeThread(thread) == 0xFFFFFFFF:
                            raise ctypes.WinError(ctypes.get_last_error())
                        resumed = True
                    finally:
                        self.k.CloseHandle(thread)
                    break
                available = self.k.Thread32Next(snapshot, ctypes.byref(entry))
        finally:
            self.k.CloseHandle(snapshot)
        if not resumed:
            raise RuntimeError("DIAGNOSTIC_PRIMARY_THREAD_NOT_FOUND")

    def process_ids(self) -> list[int]:
        if not self.handle:
            return []
        buffer = ctypes.create_string_buffer(8 + 256 * ctypes.sizeof(ctypes.c_size_t))
        if not self.k.QueryInformationJobObject(self.handle, 3, buffer, len(buffer), None):
            raise ctypes.WinError(ctypes.get_last_error())
        count = min(256, ctypes.c_uint32.from_buffer(buffer, 4).value)
        return list((ctypes.c_size_t * count).from_buffer(buffer, 8))

    def terminate(self) -> None:
        if self.handle and not self.k.TerminateJobObject(self.handle, 1):
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self, timeout: float = CLEANUP_SECONDS) -> None:
        if self.handle:
            self.cleanup_confirmed = True
            if self.assigned:
                try:
                    if not self.k.TerminateJobObject(self.handle, 1):
                        raise ctypes.WinError(ctypes.get_last_error())
                    deadline = time.monotonic() + max(0.0, float(timeout))
                    while self.process_ids() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.cleanup_confirmed = not self.process_ids()
                except OSError:
                    self.cleanup_confirmed = False
            self.k.CloseHandle(self.handle); self.handle = None


@contextmanager
def _process_slot(root: Path, *, wait_until: float | None = None):
    """One health probe at a time; keep its coordination lock outside project data."""
    identity = str(root.absolute()).casefold().encode("utf-8", "surrogatepass")
    root_key = hashlib.sha256(identity).hexdigest()[:24]
    path = Path(tempfile.gettempdir()) / "NovelFinder" / "worker_health" / root_key / "probe.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    acquired = False
    try:
        if handle.seek(0, os.SEEK_END) == 0:
            handle.write(b"0"); handle.flush()
        while True:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if wait_until is None or time.monotonic() >= wait_until:
                    break
                time.sleep(min(0.05, max(0.0, wait_until - time.monotonic())))
        yield acquired
    finally:
        if acquired:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


_CHILD_CODE = r"""
import contextlib,json,os,sys
from pathlib import Path
sys.dont_write_bytecode=True
sys.path.insert(0,sys.argv[1])
def readonly(event,args):
    if event == 'open':
        path,mode,flags=args
        writing=(isinstance(mode,str) and any(c in mode for c in 'wax+')) or (isinstance(flags,int) and bool(flags & (os.O_WRONLY|os.O_RDWR|os.O_APPEND|os.O_CREAT|os.O_TRUNC)))
        if writing: raise PermissionError('HEALTH_PROBE_READ_ONLY')
    if event in {'subprocess.Popen','os.system','os.exec','os.posix_spawn'} or event.startswith('os.spawn'):
        raise PermissionError('HEALTH_PROBE_NO_COMMAND_EXECUTION')
    if event == 'import' and str(args[0]).split('.')[0] in {'torch','tensorflow','transformers'}:
        raise ImportError('HEALTH_PROBE_NO_MODEL_IMPORT')
sys.addaudithook(readonly)
try:
    with contextlib.redirect_stdout(sys.stderr):
        from novelfinder.services.distributed_worker_adapter_a351 import DistributedWorkerAdapter
        adapter=DistributedWorkerAdapter(Path(sys.argv[2]))
        if sys.argv[3] == 'passive': result=adapter._passive_status_probe()
        elif sys.argv[3] == 'active': result=adapter._status_probe()
        else: raise ValueError('UNKNOWN_HEALTH_MODE')
except Exception as exc:
    result={'eligible':False,'checked':False,'reasons':['CHECK_FAILED:'+type(exc).__name__],'error':'Sonda de saude inconclusiva.'}
print(json.dumps(result,ensure_ascii=False),flush=True)
"""


def _child_command(root: Path, passive: bool) -> list[str]:
    module_root = Path(__file__).absolute().parents[2]
    # The standalone uv Python can run the server but lacks optional SSH
    # dependencies. Prefer this installation's venv for the isolated probe.
    project_python = (
        root / "venv" / "Scripts" / "python.exe"
        if os.name == "nt"
        else root / "venv" / "bin" / "python"
    )
    executable = str(project_python) if project_python.is_file() else sys.executable
    return [executable, "-B", "-X", "utf8", "-c", _CHILD_CODE,
            str(module_root), str(root), "passive" if passive else "active"]


def _stop_owned(process: subprocess.Popen, job: _WindowsJob | None) -> None:
    if job is not None and job.assigned:
        job.terminate()
    elif os.name == "nt":
        # This branch is only for a launcher still suspended before job attachment.
        process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class _BoundedProbeOutput:
    """Drain both pipes concurrently, retaining at most MAX_OUTPUT_BYTES each."""

    def __init__(self, process: subprocess.Popen) -> None:
        self.process = process
        self.limit = MAX_OUTPUT_BYTES
        self.buffers = [bytearray(), bytearray()]
        self.failed = threading.Event()
        self.done = [threading.Event(), threading.Event()]
        self.threads: list[threading.Thread] = []

    def _read(self, index: int, stream: Any) -> None:
        try:
            with stream:
                read = getattr(stream, "read1", stream.read)
                while not self.failed.is_set():
                    chunk = read(8192)
                    if not chunk:
                        break
                    buffer = self.buffers[index]
                    if len(buffer) + len(chunk) > self.limit:
                        self.failed.set()
                        break
                    buffer.extend(chunk)
        except Exception:
            self.failed.set()
        finally:
            self.done[index].set()

    def collect(self, deadline: float) -> tuple[bytes, bytes]:
        for index, stream in enumerate((self.process.stdout, self.process.stderr)):
            thread = threading.Thread(target=self._read, args=(index, stream),
                                      name="nf-worker-health-pipe", daemon=True)
            thread.start()
            self.threads.append(thread)
        while True:
            if self.failed.is_set():
                raise ValueError("HEALTH_OUTPUT_LIMIT_OR_READ_FAILURE")
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                raise subprocess.TimeoutExpired(self.process.args, 0)
            if all(event.is_set() for event in self.done):
                self.process.wait(timeout=remaining)
                if self.failed.is_set():
                    raise ValueError("HEALTH_OUTPUT_LIMIT_OR_READ_FAILURE")
                return bytes(self.buffers[0]), bytes(self.buffers[1])
            self.failed.wait(min(0.01, remaining))

    def join(self, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        for thread in self.threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        return not any(thread.is_alive() for thread in self.threads)


def _run_probe(box: dict[str, Any], root: Path, passive: bool) -> None:
    global _active
    process = None; job = None; capture = None
    def cleanup_remaining() -> float:
        return max(0.0, box["deadline"] + CLEANUP_SECONDS - time.monotonic())
    try:
        with _process_slot(root, wait_until=box["deadline"]) as acquired:
            if not acquired:
                result = _inconclusive("CHECK_IN_PROGRESS: outra sonda de saude esta em andamento", passive=passive)
            else:
                options: dict[str, Any] = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
                                           "stdin": subprocess.DEVNULL, "close_fds": True}
                if os.name == "nt":
                    job = _WindowsJob()
                    options["creationflags"] = subprocess.CREATE_NO_WINDOW | 0x4  # CREATE_SUSPENDED.
                else:
                    options["start_new_session"] = True
                process = subprocess.Popen(_child_command(root, passive), **options)
                box["process"] = process; box["job"] = job
                if job is not None:
                    job.attach_and_resume(process)
                try:
                    capture = _BoundedProbeOutput(process)
                    out, err = capture.collect(box["deadline"])
                    result = json.loads(out.decode("utf-8-sig"))
                    if process.returncode or not isinstance(result, dict) or type(result.get("eligible")) is not bool or type(result.get("checked")) is not bool:
                        raise ValueError("HEALTH_RESULT_INVALID")
                except subprocess.TimeoutExpired:
                    box["terminated_tree_pids"] = job.process_ids() if job else [process.pid]
                    _stop_owned(process, job)
                    process.wait(timeout=min(CLEANUP_SECONDS, cleanup_remaining()))
                    result = _inconclusive("CHECK_TIMEOUT: prazo global da sonda de saude excedido", passive=passive, timed_out=True)
                finally:
                    if job is not None:
                        job.close(timeout=min(CLEANUP_SECONDS, cleanup_remaining()))
                    elif process.poll() is None:
                        _stop_owned(process, None)
                        process.wait(timeout=cleanup_remaining())
    except Exception as exc:
        if process is not None:
            try:
                _stop_owned(process, job)
                process.wait(timeout=min(CLEANUP_SECONDS, cleanup_remaining()))
            except Exception:
                pass
        result = _inconclusive("CHECK_FAILED:" + type(exc).__name__, passive=passive)
    finally:
        if job is not None:
            job.close(timeout=min(CLEANUP_SECONDS, cleanup_remaining()))
        readers_done = capture is None or capture.join(min(CLEANUP_SECONDS, cleanup_remaining()))
        if not readers_done or (job is not None and not getattr(job, "cleanup_confirmed", True)):
            result = _inconclusive("CHECK_CLEANUP_PENDING: termino da sonda nao confirmado", passive=passive)
        box["result"] = result
        box["finished"] = time.monotonic()
        with _lock:
            if _active is box:
                _active = None
        box["event"].set()


def _fresh(box: dict[str, Any], now: float, result_ttl: float) -> bool:
    result = box.get("result")
    if not isinstance(result, dict) or "finished" not in box:
        return False
    if result.get("checked") is False:
        reasons = result.get("reasons") or []
        if reasons and str(reasons[0]).startswith("CHECK_IN_PROGRESS"):
            return False
        return now - box["finished"] < INCONCLUSIVE_RETRY_SECONDS
    age = now - box["started"]
    if age >= result_ttl:
        return False
    if result.get("eligible"):
        remaining = result.get("heartbeat_valid_for_seconds")
        if isinstance(remaining, bool) or not isinstance(remaining, (int, float)) or not math.isfinite(remaining) or age > remaining:
            return False
    return True


def _observation(box: dict[str, Any], now: float, cached: bool) -> dict[str, Any]:
    result = copy.deepcopy(box["result"])
    result.update(health_probe_seconds=round(max(0.0, box["finished"] - box["started"]), 4),
                  health_probe_result_age_seconds=round(max(0.0, now - box["finished"]), 4),
                  health_probe_cached=cached, health_probe_shared=box.get("callers", 1) > 1)
    return result


def isolated_worker_status(root: Path | str, *, passive: bool = False,
                           timeout: float = PROCESS_TIMEOUT_SECONDS,
                           wait_timeout: float | None = None,
                           result_ttl: float = 0.0) -> dict[str, Any]:
    """Reuse an in-flight same-scope probe; wait boundedly across scopes.

    A caller may wait for another scope's probe to release the shared process
    slot, but it must then run its own probe instead of borrowing foreign proof.
    """
    global _active
    root_path = Path(root).absolute()
    key = (str(root_path).casefold(), bool(passive))
    wait_budget = None if wait_timeout is None else max(0.0, float(wait_timeout))
    wait_deadline = None if wait_budget is None else time.monotonic() + wait_budget

    while True:
        other: dict[str, Any] | None = None
        with _lock:
            now = time.monotonic()
            box = _states.get(key)
            if isinstance(box, dict) and _fresh(box, now, max(0.0, float(result_ttl))):
                return _observation(box, now, cached=True)
            if _active is not None:
                if _active.get("key") != key:
                    if wait_deadline is None:
                        return _inconclusive(
                            "CHECK_IN_PROGRESS: outra sonda de saude esta em andamento",
                            passive=passive,
                        )
                    other = _active
                else:
                    box = _active
                    box["callers"] += 1
            else:
                seconds = min(PROCESS_TIMEOUT_SECONDS, max(0.05, float(timeout)))
                box = {"key": key, "started": now, "deadline": now + seconds,
                       "event": threading.Event(), "callers": 1}
                _states[key] = box; _active = box
                thread = threading.Thread(target=_run_probe, args=(box, root_path, passive),
                                          name="nf-worker-health-process", daemon=True)
                box["thread"] = thread; thread.start()

        if other is not None:
            now = time.monotonic()
            if wait_deadline is None:
                return _inconclusive(
                    "CHECK_IN_PROGRESS: outra sonda de saude esta em andamento",
                    passive=passive,
                )
            active_deadline = float(other.get("deadline") or now)
            wait_until = min(wait_deadline, active_deadline + CLEANUP_SECONDS)
            remaining = max(0.0, wait_until - now)
            if remaining <= 0.0 or not other["event"].wait(remaining):
                return _inconclusive(
                    "CHECK_TIMEOUT: outra sonda de saude ainda esta em andamento",
                    passive=passive, timed_out=True,
                )
            if time.monotonic() >= wait_deadline:
                return _inconclusive(
                    "CHECK_TIMEOUT: prazo da espera por outra sonda foi excedido",
                    passive=passive, timed_out=True,
                )
            continue

        now = time.monotonic()
        remaining = max(0.0, box["deadline"] + CLEANUP_SECONDS - now)
        if wait_deadline is not None:
            remaining = min(remaining, max(0.0, wait_deadline - now))
        if box["event"].wait(remaining):
            return _observation(box, time.monotonic(), cached=False)
        return _inconclusive(
            "CHECK_TIMEOUT: sonda de saude ainda em andamento",
            passive=passive, timed_out=True,
        )
