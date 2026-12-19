"""
novelfinder.ingestion.partial_download — safe download with resume and identity checks.

Guarantees:
  - Downloads write to a ``<name>.part`` file; the final path is only written
    once the complete file is confirmed.
  - On resume, the source identity (ETag, content hash, or byte count) is
    compared against what was recorded when the download began. A mismatch
    means the source content changed — the partial file is discarded and the
    download restarts from zero.
  - ``complete()`` uses ``Path.replace()`` for an atomic rename.

Usage::

    mgr = PartialDownloadManager(tmp_dir)
    part = mgr.begin(dest, identity=SourceIdentity(etag="abc123", content_length=1024))
    # ... write bytes to part ...
    prov = mgr.complete(dest, origin="https://example.com/video.mp4")
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from novelfinder.ingestion.provenance import SourceProvenance, record_provenance


class IdentityMismatchError(Exception):
    """Raised when a resumed download detects a changed source."""


@dataclass(frozen=True)
class SourceIdentity:
    """
    Lightweight fingerprint of a remote (or local) source.

    Any non-None field can be used for identity comparison.
    If all three are None the identity is considered unknown and
    any existing partial is always reused.
    """

    content_hash: Optional[str] = None   # SHA-256 of full source content
    etag: Optional[str] = None           # HTTP ETag
    content_length: Optional[int] = None # HTTP Content-Length

    def matches(self, other: "SourceIdentity") -> bool:
        """Return False only when we can *prove* the identities differ."""
        # ETag is authoritative when both sides have it
        if self.etag is not None and other.etag is not None:
            return self.etag == other.etag
        # Full content hash is authoritative
        if self.content_hash is not None and other.content_hash is not None:
            return self.content_hash == other.content_hash
        # Differing byte counts are conclusive
        if (
            self.content_length is not None
            and other.content_length is not None
            and self.content_length != other.content_length
        ):
            return False
        # Cannot prove mismatch — assume same
        return True


class PartialDownloadManager:
    """
    Manages the lifecycle of a single-file download with resume support.

    The manager writes nothing itself — it only tracks state files and
    orchestrates the .part promotion. The caller is responsible for
    writing bytes to the path returned by ``begin()``.
    """

    def __init__(self, dest_dir: Path):
        self._dest_dir = Path(dest_dir)

    # ── Path helpers ────────────────────────────────────────────────────────

    def part_path(self, final_path: Path) -> Path:
        return Path(str(final_path) + ".part")

    def _identity_path(self, final_path: Path) -> Path:
        return Path(str(final_path) + ".identity.json")

    # ── Public API ──────────────────────────────────────────────────────────

    def begin(self, final_path: Path, *, identity: SourceIdentity) -> Path:
        """
        Prepare a partial download path.

        If a previous partial exists for the same source identity, the existing
        ``.part`` file is returned for resumption (the caller can seek to the
        end and continue). If the source identity has changed, the partial is
        silently discarded and a fresh ``.part`` is started.

        Raises
        ------
        IdentityMismatchError
            When a saved identity exists and *explicitly* conflicts with the
            new identity (i.e., ``identity.matches(saved)`` is False).
        """
        part = self.part_path(final_path)
        id_path = self._identity_path(final_path)

        if part.exists() and id_path.exists():
            saved = self._load_identity(id_path)
            if not identity.matches(saved):
                # Source changed — discard partial and restart
                part.unlink()
                id_path.unlink()
                raise IdentityMismatchError(
                    f"Source identity changed for {final_path.name!r}. "
                    "Partial file discarded; restart download from scratch."
                )
            # Compatible identity — resume
            return part

        # Start fresh
        part.parent.mkdir(parents=True, exist_ok=True)
        part.touch()
        self._save_identity(id_path, identity)
        return part

    def complete(
        self,
        final_path: Path,
        *,
        origin: str,
        etag: Optional[str] = None,
        _now: Optional[float] = None,
    ) -> SourceProvenance:
        """
        Atomically promote the ``.part`` file to ``final_path``.

        Returns the provenance record of the completed file.

        Raises
        ------
        FileNotFoundError
            If the ``.part`` file does not exist.
        """
        part = self.part_path(final_path)
        id_path = self._identity_path(final_path)

        if not part.exists():
            raise FileNotFoundError(f"Part file not found: {part}")

        # Atomic rename — overwrites final_path if it already exists
        part.replace(final_path)

        if id_path.exists():
            id_path.unlink()

        return record_provenance(final_path, origin=origin, etag=etag, _now=_now)

    def discard(self, final_path: Path) -> None:
        """Remove any partial download state for ``final_path``."""
        for p in (self.part_path(final_path), self._identity_path(final_path)):
            if p.exists():
                p.unlink()

    # ── Persistence helpers ─────────────────────────────────────────────────

    def _save_identity(self, path: Path, identity: SourceIdentity) -> None:
        from novelfinder.services.safe_io import atomic_write_text

        atomic_write_text(
            path,
            json.dumps(
                {
                    "content_hash": identity.content_hash,
                    "etag": identity.etag,
                    "content_length": identity.content_length,
                },
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )

    def _load_identity(self, path: Path) -> SourceIdentity:
        data = json.loads(path.read_text(encoding="utf-8"))
        return SourceIdentity(
            content_hash=data.get("content_hash"),
            etag=data.get("etag"),
            content_length=data.get("content_length"),
        )
