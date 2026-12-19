"""
novelfinder.ingestion.provenance — source provenance recording.

Captures the origin, content hash, and byte count of a finished ingest so that
downstream stages can verify they are reading exactly what was downloaded.

Usage::

    from novelfinder.ingestion.provenance import record_provenance, SourceProvenance

    prov = record_provenance(path, origin="https://example.com/video.mp4")
    assert prov.content_hash  # SHA-256 hex
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class SourceProvenance:
    """Immutable record of a file's origin and content fingerprint."""

    origin: str
    content_hash: str    # SHA-256 hex of the complete file
    byte_count: int
    recorded_at: float   # UTC epoch seconds
    etag: Optional[str] = None  # HTTP ETag when available


def compute_file_hash(path: Path) -> str:
    """Return the SHA-256 hex digest of a file's contents."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def record_provenance(
    path: Path,
    *,
    origin: str,
    etag: Optional[str] = None,
    _now: Optional[float] = None,
) -> SourceProvenance:
    """
    Hash a completed file and return its provenance record.

    Parameters
    ----------
    path:
        Absolute path to the finished (promoted) file.
    origin:
        Human-readable source: a URL for network downloads,
        or ``local:<absolute-path>`` for local imports.
    etag:
        HTTP ETag header value, when available.
    _now:
        Override current time (for testing).
    """
    if _now is None:
        _now = time.time()
    path = Path(path)
    return SourceProvenance(
        origin=origin,
        content_hash=compute_file_hash(path),
        byte_count=path.stat().st_size,
        recorded_at=_now,
        etag=etag,
    )
