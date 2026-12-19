from __future__ import annotations

import atexit
import json
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any


VERSION = "A1.2-persistent-client"

_LOCK = threading.RLock()
_PROCESS: subprocess.Popen[str] | None = None
_RUNTIME_ROOT: Path | None = None
_MODEL_LOAD_COUNT = 0
_SESSION_REUSES = 0
_REQUEST_COUNT = 0
_UNRESOLVED_SAFE_REQUEST = False
_IDLE_TIMER = None
_IDLE_DEADLINE = None
_IDLE_PROCESS = None
_IDLE_UNCERTAIN_PROCESS = None
_IDLE_GENERATION = 0
_IDLE_SECONDS = 300.0



def _cancel_idle_locked() -> None:
    """Cancel any pending idle reclaim. Caller must hold ``_LOCK``."""
    global _IDLE_TIMER, _IDLE_DEADLINE, _IDLE_PROCESS, _IDLE_GENERATION
    _IDLE_GENERATION += 1
    if _IDLE_TIMER is not None:
        try:
            _IDLE_TIMER.cancel()
        except Exception:
            pass
        _IDLE_TIMER = None
    _IDLE_DEADLINE = None
    _IDLE_PROCESS = None


def _mark_idle_uncertain_locked(process) -> None:
    """A worker with an uncertain request outcome is never idle-reclaimed."""
    global _IDLE_UNCERTAIN_PROCESS
    if process is not None:
        _IDLE_UNCERTAIN_PROCESS = process
    _cancel_idle_locked()


def _arm_idle_locked(process) -> None:
    """Arm or extend the single idle timer for a confirmed-idle worker."""
    global _IDLE_TIMER, _IDLE_DEADLINE, _IDLE_PROCESS
    if process is None or process is not _PROCESS:
        return
    if _IDLE_UNCERTAIN_PROCESS is process or _UNRESOLVED_SAFE_REQUEST:
        _cancel_idle_locked()
        return
    _IDLE_DEADLINE = time.monotonic() + _IDLE_SECONDS
    if _IDLE_TIMER is not None and _IDLE_PROCESS is process:
        return
    if _IDLE_TIMER is not None:
        _cancel_idle_locked()
        _IDLE_DEADLINE = time.monotonic() + _IDLE_SECONDS
    _IDLE_PROCESS = process
    generation = _IDLE_GENERATION
    timer = None

    def _expire() -> None:
        global _PROCESS, _RUNTIME_ROOT, _IDLE_TIMER, _IDLE_DEADLINE
        global _IDLE_PROCESS, _UNRESOLVED_SAFE_REQUEST
        with _LOCK:
            if generation != _IDLE_GENERATION or _IDLE_TIMER is not timer:
                return
            if _IDLE_PROCESS is not process or _PROCESS is not process:
                _IDLE_TIMER = None
                _IDLE_DEADLINE = None
                _IDLE_PROCESS = None
                return
            if _IDLE_UNCERTAIN_PROCESS is process or _UNRESOLVED_SAFE_REQUEST:
                _IDLE_TIMER = None
                _IDLE_DEADLINE = None
                _IDLE_PROCESS = None
                return
            remaining = (_IDLE_DEADLINE or 0.0) - time.monotonic()
            if remaining > 0:
                # Reuse extended the deadline (or a request was active when
                # this timer fired): wait out the remainder with one timer.
                _IDLE_TIMER = None
                _arm_idle_reschedule_locked(process, generation, remaining)
                return
            _IDLE_TIMER = None
            _IDLE_DEADLINE = None
            _IDLE_PROCESS = None
            # Confirmed idle: ask the worker to exit by EOF only. Never
            # force-kill here; an unconfirmed exit blocks replacement.
            try:
                if process.stdin is not None:
                    process.stdin.close()
                process.wait(timeout=5)
            except BaseException:
                _UNRESOLVED_SAFE_REQUEST = True
                return
            try:
                if process.stdout is not None:
                    process.stdout.close()
            except Exception:
                pass
            if _PROCESS is process:
                _PROCESS = None
                _RUNTIME_ROOT = None

    try:
        timer = threading.Timer(_IDLE_SECONDS, _expire)
        timer.daemon = True
        _IDLE_TIMER = timer
        timer.start()
    except Exception:
        _IDLE_TIMER = None


def _arm_idle_reschedule_locked(process, generation, remaining) -> None:
    """Replace an early-fired timer, preserving deadline and generation."""
    global _IDLE_TIMER
    # Reuse the arming path but keep the already-extended deadline: create
    # the replacement directly so the deadline is not pushed out again.
    timer = None

    def _expire() -> None:
        global _PROCESS, _RUNTIME_ROOT, _IDLE_TIMER, _IDLE_DEADLINE
        global _IDLE_PROCESS, _UNRESOLVED_SAFE_REQUEST
        with _LOCK:
            if generation != _IDLE_GENERATION or _IDLE_TIMER is not timer:
                return
            if _IDLE_PROCESS is not process or _PROCESS is not process:
                _IDLE_TIMER = None
                _IDLE_DEADLINE = None
                _IDLE_PROCESS = None
                return
            if _IDLE_UNCERTAIN_PROCESS is process or _UNRESOLVED_SAFE_REQUEST:
                _IDLE_TIMER = None
                _IDLE_DEADLINE = None
                _IDLE_PROCESS = None
                return
            left = (_IDLE_DEADLINE or 0.0) - time.monotonic()
            if left > 0:
                _IDLE_TIMER = None
                _arm_idle_reschedule_locked(process, generation, left)
                return
            _IDLE_TIMER = None
            _IDLE_DEADLINE = None
            _IDLE_PROCESS = None
            try:
                if process.stdin is not None:
                    process.stdin.close()
                process.wait(timeout=5)
            except BaseException:
                _UNRESOLVED_SAFE_REQUEST = True
                return
            try:
                if process.stdout is not None:
                    process.stdout.close()
            except Exception:
                pass
            if _PROCESS is process:
                _PROCESS = None
                _RUNTIME_ROOT = None

    try:
        timer = threading.Timer(remaining, _expire)
        timer.daemon = True
        _IDLE_TIMER = timer
        timer.start()
    except Exception:
        _IDLE_TIMER = None


def _worker_path(runtime_root: Path) -> Path:
    return (
        runtime_root
        / "novelfinder/services/chatterbox_persistent_worker.py"
    )


def _python_path(runtime_root: Path) -> Path:
    return (
        runtime_root
        / ".venv_chatterbox_rev13/Scripts/python.exe"
    )


def _log_path(runtime_root: Path) -> Path:
    path = (
        runtime_root
        / "data/logs/chatterbox_persistent_worker.log"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _alive() -> bool:
    return (
        _PROCESS is not None
        and _PROCESS.poll() is None
    )


def _start(runtime_root: Path) -> subprocess.Popen[str]:
    global _PROCESS
    global _RUNTIME_ROOT
    global _MODEL_LOAD_COUNT

    worker = _worker_path(runtime_root)
    python = _python_path(runtime_root)

    if not worker.is_file():
        raise FileNotFoundError(
            f"Persistent worker missing: {worker}"
        )

    if not python.is_file():
        raise FileNotFoundError(
            f"Chatterbox Python missing: {python}"
        )

    log_handle = _log_path(runtime_root).open(
        "a",
        encoding="utf-8",
        buffering=1,
    )

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

    process = subprocess.Popen(
        [
            str(python),
            str(worker),
            "--runtime-root",
            str(runtime_root),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=log_handle,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        cwd=str(runtime_root),
        env=env,
        creationflags=(
            subprocess.CREATE_NO_WINDOW
            if os.name == "nt"
            else 0
        ),
    )

    _cancel_idle_locked()
    globals().__setitem__('_IDLE_UNCERTAIN_PROCESS', None)
    _PROCESS = process
    _RUNTIME_ROOT = runtime_root
    _MODEL_LOAD_COUNT += 1

    return process


def _ensure_process(
    runtime_root: Path,
) -> subprocess.Popen[str]:
    global _SESSION_REUSES
    global _UNRESOLVED_SAFE_REQUEST
    if _UNRESOLVED_SAFE_REQUEST:
        if _alive():
            raise RuntimeError('CHATTERBOX_REQUEST_UNCERTAIN_NO_RESTART')
        _UNRESOLVED_SAFE_REQUEST = False

    runtime_root = runtime_root.resolve()

    if _alive():
        if (
            _RUNTIME_ROOT is not None
            and _RUNTIME_ROOT != runtime_root
        ):
            raise RuntimeError(
                "Persistent Chatterbox already bound "
                "to another runtime root"
            )

        _SESSION_REUSES += 1
        return _PROCESS  # type: ignore[return-value]

    return _start(runtime_root)


def _read_response(
    process: subprocess.Popen[str],
    request_id: str,
    timeout: float,
) -> dict[str, Any]:

    if process.stdout is None:
        raise RuntimeError(
            "Persistent worker stdout unavailable"
        )

    result: dict[str, Any] = {}
    error: list[BaseException] = []

    def reader() -> None:
        try:
            while True:
                line = process.stdout.readline()

                if line == "":
                    raise RuntimeError(
                        "Persistent Chatterbox exited "
                        "before replying"
                    )

                payload = json.loads(line)

                if payload.get("id") == request_id:
                    result.update(payload)
                    return

        except BaseException as exc:
            error.append(exc)

    thread = threading.Thread(
        target=reader,
        daemon=True,
        name="nf-chatterbox-response",
    )
    thread.start()
    thread.join(timeout)

    if thread.is_alive():
        raise TimeoutError(
            "Persistent Chatterbox request timed out"
        )

    if error:
        raise error[0]

    if not result:
        raise RuntimeError(
            "Persistent Chatterbox returned no response"
        )

    return result


def _request(
    runtime_root: Path,
    operation: str,
    *,
    rows: list[dict[str, Any]] | None = None,
    timeout: float = 900.0,
) -> dict[str, Any]:

    global _REQUEST_COUNT

    process = _ensure_process(runtime_root)

    if process.stdin is None:
        raise RuntimeError(
            "Persistent worker stdin unavailable"
        )

    request_id = uuid.uuid4().hex

    payload: dict[str, Any] = {
        "id": request_id,
        "op": operation,
    }

    if rows is not None:
        payload["rows"] = rows

    process.stdin.write(
        json.dumps(
            payload,
            ensure_ascii=False,
        )
        + "\n"
    )
    process.stdin.flush()

    _REQUEST_COUNT += 1

    return _read_response(
        process,
        request_id,
        timeout,
    )


def synthesize_persistent_batch(
    rows: list[dict[str, Any]],
    *,
    runtime_root: str | Path,
    timeout: float = 900.0,
    restart_on_failure: bool = True,
) -> dict[str, Any]:
    global _UNRESOLVED_SAFE_REQUEST

    if not isinstance(rows, list):
        raise TypeError("rows must be a list")

    if not 1 <= len(rows) <= 32:
        raise ValueError(
            "Persistent Chatterbox batch "
            "must contain 1 to 32 utterances"
        )

    root = Path(runtime_root).resolve()

    with _LOCK:
        first_error: BaseException | None = None

        for attempt in range(2):
            try:
                response = _request(
                    root,
                    "batch",
                    rows=rows,
                    timeout=timeout,
                )

                if not response.get("ok"):
                    raise RuntimeError(
                        "Persistent Chatterbox batch failed: "
                        + str(response.get("error") or response)
                    )

                if response.get("ok") is True and response.get("event") == "batch_completed":
                    _arm_idle_locked(_PROCESS)
                else:
                    # A non-terminal reply leaves the worker state uncertain:
                    # it must never be idle-reclaimed.
                    _mark_idle_uncertain_locked(_PROCESS)
                return response

            except BaseException as exc:
                first_error = exc
                if not restart_on_failure:
                    _UNRESOLVED_SAFE_REQUEST = _alive()
                    _mark_idle_uncertain_locked(_PROCESS)
                    raise RuntimeError('CHATTERBOX_SAFE_REQUEST_FAILED_NO_RESTART') from exc

                if attempt == 0:
                    _terminate_process()
                    continue

                raise RuntimeError(
                    "Persistent Chatterbox failed "
                    "after one clean restart"
                ) from first_error

    raise RuntimeError(
        "Persistent Chatterbox unreachable"
    )


def ping(
    runtime_root: str | Path,
    timeout: float = 900.0,
) -> dict[str, Any]:

    root = Path(runtime_root).resolve()

    with _LOCK:
        try:
            return _request(
                root,
                "ping",
                timeout=timeout,
            )
        except BaseException:
            _mark_idle_uncertain_locked(_PROCESS)
            raise


def stats() -> dict[str, Any]:
    return {
        "version": VERSION,
        "alive": _alive(),
        "pid": (
            _PROCESS.pid
            if _alive() and _PROCESS is not None
            else None
        ),
        "model_load_count": _MODEL_LOAD_COUNT,
        "session_reuses": _SESSION_REUSES,
        "request_count": _REQUEST_COUNT,
        "runtime_root": (
            str(_RUNTIME_ROOT)
            if _RUNTIME_ROOT is not None
            else None
        ),
    }


def _kill_process_tree(process: subprocess.Popen[str] | None) -> None:
    """Kill the worker AND its descendants (only this client's own process).

    On Windows the chatterbox venv ``python.exe`` is a launcher shim that
    spawns the real interpreter as a CHILD. ``subprocess.terminate()``
    (TerminateProcess) signals only the shim, orphaning the heavy child that
    holds the ~6 GB TTS model -- the source of the persistent-worker leak,
    where every failed-batch restart left another ~6 GB worker resident until
    the machine thrashed. ``taskkill /T`` kills the whole tree so a restart
    never accumulates orphaned workers.
    """
    if process is None or process.poll() is not None:
        return
    pid = process.pid
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except BaseException:
            try:
                process.kill()
            except BaseException:
                pass
    else:
        try:
            process.kill()
        except BaseException:
            pass
    try:
        process.wait(timeout=5)
    except BaseException:
        pass


def _terminate_process() -> None:
    global _PROCESS
    global _RUNTIME_ROOT

    # Never stop a live worker whose safe request has an uncertain outcome.
    if _UNRESOLVED_SAFE_REQUEST and _alive():
        return
    process = _PROCESS
    _cancel_idle_locked()
    globals().__setitem__('_IDLE_UNCERTAIN_PROCESS', None)

    _PROCESS = None
    _RUNTIME_ROOT = None

    if process is None:
        return

    if process.poll() is not None:
        return

    try:
        if process.stdin is not None:
            request_id = uuid.uuid4().hex

            process.stdin.write(
                json.dumps(
                    {
                        "id": request_id,
                        "op": "shutdown",
                    }
                )
                + "\n"
            )
            process.stdin.flush()

        process.wait(timeout=10)

    except BaseException:
        # Graceful shutdown did not complete. Kill the FULL process tree, not
        # just the launcher shim -- otherwise the heavy worker child is
        # orphaned and leaks ~6 GB, accumulating across restarts.
        _kill_process_tree(process)

    # Final guarantee: if the shim exited but a descendant survived (or the
    # graceful path timed out silently), make sure nothing is left resident.
    if process.poll() is None:
        _kill_process_tree(process)


def shutdown() -> None:
    with _LOCK:
        _terminate_process()


atexit.register(shutdown)