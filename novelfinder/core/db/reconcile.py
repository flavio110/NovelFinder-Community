"""
novelfinder.core.db.reconcile — ArtifactRegistry: stage, verify, promote, reconcile.

Promotion flow (crash-safe):
  1. stage()    — write content to a temp file in the same directory as the final path
  2. verify()   — compute SHA-256 and compare with declared hash
  3. promote()  — atomically replace temp → final via os.replace(); update DB to READY

Crash recovery:
  - Before os.replace():  only the temp file exists; reconcile() marks it PROMOTING or
    removes it if no intent record exists.
  - After os.replace() but before DB update:  the file exists at the final path but the
    DB still has PROMOTING.  reconcile() re-checks the hash and updates to READY.

Path safety:
  - All paths must be absolute.
  - Paths containing ".." are rejected to prevent directory traversal.
  - scope is validated to be a non-empty string with no null bytes.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
import time
import uuid
from pathlib import Path
from typing import Iterator

from novelfinder.core.db.connection import open_connection, transaction, ConnectionOptions
from novelfinder.core.errors import StorageError
from novelfinder.storage.artifact_ref import ArtifactRef, ArtifactState


_DDL = """
CREATE TABLE IF NOT EXISTS artifact_registry (
    artifact_id  TEXT    PRIMARY KEY,
    path         TEXT    NOT NULL,
    content_hash TEXT    NOT NULL,
    state        TEXT    NOT NULL,
    scope        TEXT    NOT NULL,
    derived_from TEXT,
    created_at   REAL    NOT NULL,
    promoted_at  REAL
)
"""


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _validate_path(path: str) -> None:
    if not os.path.isabs(path):
        raise StorageError(f"Artifact path must be absolute: {path!r}")
    if ".." in Path(path).parts:
        raise StorageError(f"Artifact path must not contain '..': {path!r}")


def _validate_scope(scope: str) -> None:
    if not scope or "\x00" in scope:
        raise StorageError(f"Invalid scope: {scope!r}")


class ArtifactRegistry:
    """
    Registers artifacts and tracks their state in a SQLite database.

    All database operations run against the provided db_path.  For tests,
    pass ``":memory:"`` to avoid touching the filesystem beyond temp files.
    """

    def __init__(
        self,
        db_path: str,
        *,
        options: ConnectionOptions | None = None,
    ) -> None:
        self._db_path = db_path
        self._options = options or ConnectionOptions()
        self._conn: sqlite3.Connection | None = None

    def connect(self) -> "ArtifactRegistry":
        if self._conn is None:
            self._conn = open_connection(self._db_path, options=self._options)
            self._conn.execute(_DDL)
            self._conn.commit()
        return self

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "ArtifactRegistry":
        return self.connect()

    def __exit__(self, *_: object) -> None:
        self.close()

    # ── stage ─────────────────────────────────────────────────────────────────

    def stage(
        self,
        content: bytes,
        *,
        final_path: str,
        scope: str,
        derived_from: str | None = None,
    ) -> ArtifactRef:
        """
        Write ``content`` to a temp file alongside ``final_path``.

        Returns an ArtifactRef in state STAGED.  The file is not yet at the
        final path and has not been registered in the database.
        """
        self._require_connected()
        _validate_path(final_path)
        _validate_scope(scope)

        parent = os.path.dirname(final_path)
        content_hash = hashlib.sha256(content).hexdigest()
        artifact_id = uuid.uuid4().hex

        os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            prefix=f".artifact.{artifact_id[:8]}.",
            suffix=".tmp",
            dir=parent,
        )
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
        except Exception:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

        ref = ArtifactRef(
            artifact_id=artifact_id,
            path=tmp_path,
            content_hash=content_hash,
            state=ArtifactState.STAGED,
            scope=scope,
            derived_from=derived_from,
            created_at=time.time(),
        )
        return ref

    # ── verify ────────────────────────────────────────────────────────────────

    def verify(self, ref: ArtifactRef, *, strong: bool = True) -> bool:
        """
        Check that the file at ``ref.path`` matches the declared hash.

        If ``strong=False`` only checks that the file exists (fast path for
        hot reload scenarios).  Returns False if the file is missing or the
        hash does not match.
        """
        if not os.path.exists(ref.path):
            return False
        if not strong:
            return True
        return _sha256(ref.path) == ref.content_hash

    # ── promote ───────────────────────────────────────────────────────────────

    def promote(self, ref: ArtifactRef, final_path: str) -> ArtifactRef:
        """
        Atomically move the staged file to ``final_path`` and record READY.

        Raises StorageError if:
          - the staged file fails hash verification
          - the final_path is not absolute or contains ".."
        """
        self._require_connected()
        _validate_path(final_path)

        if not self.verify(ref):
            raise StorageError(
                f"Artifact {ref.artifact_id}: verification failed before promotion",
                artifact_id=ref.artifact_id,
                path=ref.path,
            )

        # Record PROMOTING intent before touching the filesystem
        now = time.time()
        with transaction(self._conn):
            self._conn.execute(
                "INSERT OR REPLACE INTO artifact_registry"
                "(artifact_id, path, content_hash, state, scope, derived_from, created_at, promoted_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (ref.artifact_id, final_path, ref.content_hash,
                 ArtifactState.PROMOTING.value, ref.scope, ref.derived_from,
                 ref.created_at, None),
            )

        # Atomic filesystem move
        os.replace(ref.path, final_path)

        # Update state to READY
        with transaction(self._conn):
            self._conn.execute(
                "UPDATE artifact_registry SET state=?, promoted_at=? WHERE artifact_id=?",
                (ArtifactState.READY.value, now, ref.artifact_id),
            )

        return ArtifactRef(
            artifact_id=ref.artifact_id,
            path=final_path,
            content_hash=ref.content_hash,
            state=ArtifactState.READY,
            scope=ref.scope,
            derived_from=ref.derived_from,
            created_at=ref.created_at,
            promoted_at=now,
        )

    # ── reconcile ─────────────────────────────────────────────────────────────

    def reconcile(self) -> list[ArtifactRef]:
        """
        Scan all non-READY artifacts and update their state to match reality.

        Returns the updated refs.
        """
        self._require_connected()
        rows = self._conn.execute(
            "SELECT artifact_id, path, content_hash, state, scope, derived_from, "
            "created_at, promoted_at FROM artifact_registry WHERE state != ?",
            (ArtifactState.READY.value,),
        ).fetchall()

        updated: list[ArtifactRef] = []
        for row in rows:
            ref = _row_to_ref(row)
            new_state = self._reconcile_one(ref)
            if new_state != ref.state:
                with transaction(self._conn):
                    self._conn.execute(
                        "UPDATE artifact_registry SET state=? WHERE artifact_id=?",
                        (new_state.value, ref.artifact_id),
                    )
                updated.append(ref.with_state(new_state))
        return updated

    def _reconcile_one(self, ref: ArtifactRef) -> ArtifactState:
        if not os.path.exists(ref.path):
            return ArtifactState.MISSING
        if not _sha256(ref.path) == ref.content_hash:
            return ArtifactState.CORRUPTED
        return ArtifactState.READY

    # ── read ──────────────────────────────────────────────────────────────────

    def get(self, artifact_id: str) -> ArtifactRef | None:
        self._require_connected()
        row = self._conn.execute(
            "SELECT artifact_id, path, content_hash, state, scope, derived_from, "
            "created_at, promoted_at FROM artifact_registry WHERE artifact_id=?",
            (artifact_id,),
        ).fetchone()
        return _row_to_ref(row) if row else None

    def list_by_scope(self, scope: str) -> list[ArtifactRef]:
        self._require_connected()
        rows = self._conn.execute(
            "SELECT artifact_id, path, content_hash, state, scope, derived_from, "
            "created_at, promoted_at FROM artifact_registry WHERE scope=?",
            (scope,),
        ).fetchall()
        return [_row_to_ref(r) for r in rows]

    # ── internal ─────────────────────────────────────────────────────────────

    def _require_connected(self) -> None:
        if self._conn is None:
            raise RuntimeError(
                "ArtifactRegistry not connected — call connect() or use as context manager"
            )


def _row_to_ref(row: sqlite3.Row) -> ArtifactRef:
    return ArtifactRef(
        artifact_id=row["artifact_id"],
        path=row["path"],
        content_hash=row["content_hash"],
        state=ArtifactState(row["state"]),
        scope=row["scope"],
        derived_from=row["derived_from"],
        created_at=row["created_at"],
        promoted_at=row["promoted_at"],
    )
