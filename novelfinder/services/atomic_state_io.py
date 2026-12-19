from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import contextlib
import json
import os
import random
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

VERSION = "A1.9.2"

_ROOT = derive_project_root()
_LOCK_ROOT = _ROOT / "data" / "state_intelligence" / "locks"
_THREAD_GUARD = threading.RLock()
_THREAD_LOCKS: dict[str, threading.RLock] = {}
_MKDIR_CACHE: set[str] = set()


class AtomicStateBusy(RuntimeError):
    pass


def _thread_lock(key: str) -> threading.RLock:
    with _THREAD_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = lock
        return lock


def _safe_lock_name(name: str) -> str:
    import hashlib
    digest = hashlib.sha256(str(name).encode("utf-8", errors="replace")).hexdigest()[:24]
    return "nf_" + digest + ".lock"


@contextlib.contextmanager
def named_file_lock(
    name: str,
    *,
    timeout: float = policy_site_value('legacy.novelfinder.services.atomic_state_io.named_file_lock.timeout.L44', 'site_229655d5c652598fbfabd25b'),
    fail_soft: bool = False,
) -> Iterator[bool]:
    """Cross-session/process mutex for short state transitions on Windows."""
    key = str(name)
    local = _thread_lock(key)
    acquired_local = local.acquire(timeout=max(0.05, timeout))
    if not acquired_local:
        if fail_soft:
            yield False
            return
        raise AtomicStateBusy("thread_lock_timeout:" + key)

    handle = None
    locked = False
    try:
        _lr = str(_LOCK_ROOT)
        if _lr not in _MKDIR_CACHE:
            _LOCK_ROOT.mkdir(parents=True, exist_ok=True)
            _MKDIR_CACHE.add(_lr)
        lock_path = _LOCK_ROOT / _safe_lock_name(key)
        handle = open(lock_path, "a+b")
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        deadline = time.monotonic() + max(0.05, timeout)
        delay = 0.01

        try:
            import msvcrt
        except Exception:
            # Non-Windows fallback: process-local serialization still prevents
            # competing Streamlit threads in the same runtime.
            yield True
            return

        while True:
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    if fail_soft:
                        yield False
                        return
                    raise AtomicStateBusy("process_lock_timeout:" + key)
                time.sleep(delay + random.random() * min(0.015, delay))
                delay = min(0.20, delay * 1.7)

        yield True
    finally:
        if handle is not None:
            if locked:
                try:
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except Exception:
                    pass
            try:
                handle.close()
            except Exception:
                pass
        local.release()


def _unique_tmp(path: Path) -> Path:
    return path.with_name(
        "." + path.name
        + ".tmp."
        + str(os.getpid())
        + "."
        + str(threading.get_ident())
        + "."
        + uuid.uuid4().hex
    )


def _write_fsync(path: Path, payload: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(str(path), flags, 0o600)
    try:
        with os.fdopen(fd, "wb", closefd=False) as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _replace_with_retry(tmp: Path, target: Path, timeout: float) -> None:
    deadline = time.monotonic() + max(0.10, timeout)
    delay = 0.015
    last: BaseException | None = None
    while True:
        try:
            os.replace(str(tmp), str(target))
            return
        except (PermissionError, OSError) as exc:
            last = exc
            winerror = getattr(exc, "winerror", None)
            # Retry sharing/lock violations. Other OS errors are allowed one
            # short retry window too because antivirus/indexers can be transient.
            if time.monotonic() >= deadline:
                raise AtomicStateBusy(
                    f"replace_timeout target={target} winerror={winerror} error={exc}"
                ) from last
            time.sleep(delay + random.random() * min(0.020, delay))
            delay = min(0.35, delay * 1.8)


def atomic_json_write(
    path: str | Path,
    data: Any,
    *,
    timeout: float = policy_site_value('legacy.novelfinder.services.atomic_state_io.atomic_json_write.timeout.L162', 'site_29e82287a109608910d829ac'),
    fail_soft: bool = False,
    indent: int = 2,
) -> Path:
    """
    Durable JSON writer:
    - per-path thread mutex
    - cross-process Windows byte lock
    - unique temp file per writer
    - fsync before publish
    - JSON re-parse before publish
    - os.replace retry with exponential jitter
    - optional conflict sidecar instead of crashing UI
    """
    target = Path(path)
    _tp = str(target.parent)
    if _tp not in _MKDIR_CACHE:
        target.parent.mkdir(parents=True, exist_ok=True)
        _MKDIR_CACHE.add(_tp)
    encoded = (
        json.dumps(data, ensure_ascii=False, indent=indent) + "\n"
    ).encode("utf-8")
    # Validate serialization before touching destination.
    json.loads(encoded.decode("utf-8"))

    key = "atomic_json:" + str(target.resolve()).casefold()
    try:
        with named_file_lock(key, timeout=timeout, fail_soft=fail_soft) as acquired:
            if not acquired:
                raise AtomicStateBusy("writer_lock_deferred:" + str(target))

            tmp = _unique_tmp(target)
            try:
                _write_fsync(tmp, encoded)
                # Validate physical bytes, not only the in-memory object.
                json.loads(tmp.read_text(encoding="utf-8"))
                _replace_with_retry(tmp, target, timeout=max(1.0, timeout * 0.75))
                return target
            finally:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
    except AtomicStateBusy:
        if not fail_soft:
            raise

    # Diagnostic/state reports must never take down the whole Streamlit app.
    # Preserve the evidence in a unique collision sidecar.
    sidecar = target.with_name(
        target.stem
        + ".concurrent."
        + str(os.getpid())
        + "."
        + uuid.uuid4().hex[:12]
        + target.suffix
    )
    _write_fsync(sidecar, encoded)
    json.loads(sidecar.read_text(encoding="utf-8"))
    return sidecar


def concurrency_selftest(workers: int = policy_site_value('legacy.novelfinder.services.atomic_state_io.concurrency_selftest.workers.L222', 'site_3df4927084fbaffdeca96ae2'), writes_per_worker: int = policy_site_value('legacy.novelfinder.services.atomic_state_io.concurrency_selftest.writes_per_worker.L222', 'site_e0d7a203fe700f04023307e6')) -> dict[str, Any]:
    from concurrent.futures import ThreadPoolExecutor

    import tempfile
    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="nf_a192_atomic_") as td:
        target = Path(td) / "state.json"

        def writer(worker: int) -> None:
            for seq in range(writes_per_worker):
                try:
                    atomic_json_write(
                        target,
                        {"worker": worker, "seq": seq, "version": VERSION},
                        timeout=4.0,
                        fail_soft=False,
                    )
                except Exception as exc:
                    errors.append(f"{type(exc).__name__}:{exc}")

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(writer, range(workers)))

        final = json.loads(target.read_text(encoding="utf-8"))
        leftovers = list(Path(td).glob("*.tmp.*")) + list(Path(td).glob(".*.tmp.*"))
        return {
            "version": VERSION,
            "workers": workers,
            "writes": workers * writes_per_worker,
            "errors": errors,
            "final_valid_json": isinstance(final, dict),
            "temp_leftovers": len(leftovers),
            "pass": not errors and isinstance(final, dict) and not leftovers,
        }


if __name__ == "__main__":
    result = concurrency_selftest()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result.get("pass") else 20)
