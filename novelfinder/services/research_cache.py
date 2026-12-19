from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any


_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _path_lock(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


def cache_key(*parts: object) -> str:
    raw = "\x1f".join(str(part or "") for part in parts)
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()


def cache_path(root: Path, namespace: str, *parts: object) -> Path:
    digest = cache_key(namespace, *parts)
    return root / namespace / digest[:2] / f"{digest}.json"


def read_json_cache(
    path: Path,
    *,
    ttl_seconds: float | None,
) -> Any | None:
    if not path.is_file():
        return None
    try:
        if ttl_seconds is not None and ttl_seconds > 0:
            age = time.time() - path.stat().st_mtime
            if age > ttl_seconds:
                return None
        with _path_lock(path):
            return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def write_json_cache(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _path_lock(path):
        suffix = f".{os.getpid()}.{threading.get_ident()}.tmp"
        temporary = path.with_name(path.name + suffix)
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, path)
