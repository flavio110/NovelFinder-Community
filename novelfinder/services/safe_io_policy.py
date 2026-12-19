from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Any, Iterator
from uuid import uuid4

from novelfinder.services.safe_io import atomic_write_bytes, atomic_write_json, atomic_write_text

FOUNDATION_IO_VERSION = "1.1-foundation-1"
_MKDIR_CACHE: set[str] = set()


@contextmanager
def sqlite_connection(path: Path | str, *, timeout: float = policy_site_value('legacy.novelfinder.services.safe_io_policy.sqlite_connection.timeout.L18', 'site_00f1180cbbbb0e9b8c72207a')) -> Iterator[sqlite3.Connection]:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(target, timeout=max(1.0, float(timeout)))
    connection.row_factory = sqlite3.Row
    try:
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute("PRAGMA busy_timeout=30000")
        except sqlite3.DatabaseError:
            pass
        yield connection
        connection.commit()
    except Exception:
        try:
            connection.rollback()
        finally:
            connection.close()
        raise
    else:
        connection.close()


def validated_json_write(
    path: Path | str,
    payload: Any,
    *,
    indent: int | None = 2,
) -> Path:
    target = Path(path)
    dump_options: dict[str, Any] = {
        "ensure_ascii": False,
        "indent": indent,
        "default": str,
    }
    if indent is None:
        # Compact encoding uses CPython's C encoder. This matters for large,
        # frequently updated checkpoints while diagnostics profiling is active.
        dump_options["separators"] = (",", ":")
    serialized = json.dumps(payload, **dump_options) + "\n"
    json.loads(serialized)
    atomic_write_text(target, serialized, attempts=8, delay_seconds=0.12)
    # Re-read after replace so callers never accept a malformed persisted file.
    json.loads(target.read_text(encoding="utf-8"))
    return target


def atomic_publish_file(source: Path | str, target: Path | str, *, attempts: int = 12) -> Path:
    src = Path(source)
    dst = Path(target)
    if not src.is_file():
        raise FileNotFoundError(src)
    _apf_pd = str(dst.parent)
    if _apf_pd not in _MKDIR_CACHE:
        dst.parent.mkdir(parents=True, exist_ok=True)
        _MKDIR_CACHE.add(_apf_pd)
    temporary = dst.with_name(f".{dst.name}.{os.getpid()}.{uuid4().hex}.publish.tmp")
    temporary.write_bytes(src.read_bytes())
    last: Exception | None = None
    try:
        for attempt in range(max(1, int(attempts))):
            try:
                os.replace(temporary, dst)
                return dst
            except PermissionError as exc:
                last = exc
                time.sleep(min(0.05 * (attempt + 1), 0.75))
        raise PermissionError(f"arquivo bloqueado apos {attempts} tentativas: {dst}; {last}")
    finally:
        temporary.unlink(missing_ok=True)
