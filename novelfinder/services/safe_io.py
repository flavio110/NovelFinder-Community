"""Atomic file writes: write to a sibling temp file, then rename over the
target. A crash or concurrent reader never observes a partially-written
file — the rename is atomic on the same filesystem."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any


def atomic_write_bytes(path: Path, data: bytes, *, attempts: int = 1, delay_seconds: float = 0.1) -> None:
    """Write `data` to a sibling temp file (flushed and fsynced) and rename it
    over `path`. `attempts` bounds how many times that final rename is tried
    while Windows reports the target as held by another process
    (PermissionError: antivirus, indexer, an open viewer), pausing a little
    longer each time; the content is written once. Any failure (including
    running out of attempts) leaves the previous file untouched, removes the
    temp file and re-raises."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        atomic_replace_file(Path(tmp_name), path, attempts=attempts, delay_seconds=delay_seconds)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: Any, indent: int = 2, *, attempts: int = 1, delay_seconds: float = 0.1) -> None:
    atomic_write_bytes(path, json.dumps(data, indent=indent, ensure_ascii=False, default=str).encode("utf-8"),
                       attempts=attempts, delay_seconds=delay_seconds)


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8", *, attempts: int = 1, delay_seconds: float = 0.1) -> None:
    atomic_write_bytes(path, str(text).encode(encoding), attempts=attempts, delay_seconds=delay_seconds)


def atomic_replace_file(source: Path, destination: Path, *, attempts: int = 5, delay_seconds: float = 0.2) -> Path:
    """Move a finished temporary file over `destination` (same directory, so the
    rename is atomic). On Windows os.replace raises PermissionError while another
    process (antivirus, thumbnailer, a player) briefly holds the target, so that
    error is retried with a growing pause before giving up."""
    source, destination = Path(source), Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    total = max(1, int(attempts))
    for attempt in range(1, total + 1):
        try:
            os.replace(source, destination)
            return destination
        except PermissionError:
            if attempt == total:
                raise
            time.sleep(delay_seconds * attempt)
    return destination


def file_sha256(path: Path) -> str:
    """SHA-256 of a file read in bounded chunks (never the whole file).

    Errors (missing file, mid-stream read failure) propagate to the caller;
    the handle is always closed.
    """
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()
