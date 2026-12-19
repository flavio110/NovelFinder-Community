"""
novelfinder.queue.work_queue — SQLite-backed work queue with lease management.

Design invariants:
  - claim() is atomic: only one worker gets each job even under concurrent access
  - Lease tokens are HMAC-SHA256 over job_id+worker_id+claimed_at; a wrong token
    is rejected by complete() and fail() — preventing cross-worker interference
  - recover_stalled() re-queues any RUNNING job whose lease_expires_at has passed
  - Jobs retry up to max_retries before being permanently FAILED
  - All mutations run inside explicit transactions; reads use WAL mode
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Iterator, List, Optional

from novelfinder.queue.job_state import JobState, JobRecord


class LeaseError(Exception):
    """Raised when a lease token is invalid, expired, or belongs to another worker."""


class WorkQueue:
    """
    Persistent work queue backed by a SQLite database.

    Each instance holds one connection; not safe to share across threads without
    external locking.  Create one instance per worker/thread.
    """

    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS work_queue (
        job_id          TEXT PRIMARY KEY,
        kind            TEXT NOT NULL,
        payload         TEXT NOT NULL,
        state           TEXT NOT NULL DEFAULT 'PENDING',
        created_at      REAL NOT NULL,
        claimed_at      REAL,
        completed_at    REAL,
        failed_at       REAL,
        lease_expires_at REAL,
        worker_id       TEXT,
        lease_token     TEXT,
        retry_count     INTEGER NOT NULL DEFAULT 0,
        max_retries     INTEGER NOT NULL DEFAULT 3,
        error           TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_wq_state_created ON work_queue (state, created_at);
    CREATE INDEX IF NOT EXISTS idx_wq_lease ON work_queue (state, lease_expires_at);
    """

    def __init__(self, db_path: str, *, secret: bytes | None = None) -> None:
        self._db_path = db_path
        self._secret = secret if secret is not None else os.urandom(32)
        self._conn: sqlite3.Connection | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def open(self) -> "WorkQueue":
        if self._conn is not None:
            return self
        conn = sqlite3.connect(self._db_path, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.executescript(self._SCHEMA)
        conn.row_factory = sqlite3.Row
        self._conn = conn
        return self

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "WorkQueue":
        return self.open()

    def __exit__(self, *_) -> None:
        self.close()

    @property
    def _c(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("WorkQueue not open — call open() or use as context manager")
        return self._conn

    # ── internal helpers ──────────────────────────────────────────────────────

    def _make_token(self, job_id: str, worker_id: str, claimed_at: float) -> str:
        msg = f"{job_id}:{worker_id}:{claimed_at}".encode()
        return hmac.new(self._secret, msg, hashlib.sha256).hexdigest()

    def _verify_token(self, job_id: str, worker_id: str, claimed_at: float, token: str) -> bool:
        expected = self._make_token(job_id, worker_id, claimed_at)
        return hmac.compare_digest(expected, token)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self._c.execute("BEGIN IMMEDIATE")
        try:
            yield self._c
            self._c.execute("COMMIT")
        except Exception:
            self._c.execute("ROLLBACK")
            raise

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> JobRecord:
        return JobRecord(
            job_id=row["job_id"],
            kind=row["kind"],
            payload=json.loads(row["payload"]),
            state=JobState(row["state"]),
            created_at=row["created_at"],
            claimed_at=row["claimed_at"],
            completed_at=row["completed_at"],
            failed_at=row["failed_at"],
            lease_expires_at=row["lease_expires_at"],
            worker_id=row["worker_id"],
            retry_count=row["retry_count"],
            max_retries=row["max_retries"],
            error=row["error"],
        )

    # ── public API ────────────────────────────────────────────────────────────

    def enqueue(
        self,
        kind: str,
        payload: dict,
        *,
        max_retries: int = 3,
        job_id: str | None = None,
        _now: float | None = None,
    ) -> str:
        """Insert a new PENDING job and return its job_id."""
        jid = job_id or uuid.uuid4().hex
        now = _now if _now is not None else time.time()
        with self._tx():
            self._c.execute(
                """
                INSERT INTO work_queue (job_id, kind, payload, state, created_at, max_retries)
                VALUES (?, ?, ?, 'PENDING', ?, ?)
                """,
                (jid, kind, json.dumps(payload), now, max_retries),
            )
        return jid

    def claim(
        self,
        worker_id: str,
        *,
        kinds: list[str] | None = None,
        lease_duration_s: float = 300.0,
        _now: float | None = None,
    ) -> Optional[JobRecord]:
        """
        Atomically claim one PENDING job for ``worker_id``.

        Returns the claimed JobRecord (state=RUNNING) or None if the queue is empty.
        The returned record's lease expires at ``claimed_at + lease_duration_s``.
        """
        now = _now if _now is not None else time.time()
        lease_exp = now + lease_duration_s

        with self._tx():
            if kinds:
                placeholders = ",".join("?" for _ in kinds)
                row = self._c.execute(
                    f"""
                    SELECT job_id, worker_id, claimed_at
                    FROM work_queue
                    WHERE state='PENDING' AND kind IN ({placeholders})
                    ORDER BY created_at
                    LIMIT 1
                    """,
                    kinds,
                ).fetchone()
            else:
                row = self._c.execute(
                    """
                    SELECT job_id, worker_id, claimed_at
                    FROM work_queue
                    WHERE state='PENDING'
                    ORDER BY created_at
                    LIMIT 1
                    """
                ).fetchone()

            if row is None:
                return None

            jid = row["job_id"]
            token = self._make_token(jid, worker_id, now)

            updated = self._c.execute(
                """
                UPDATE work_queue
                SET state='RUNNING', worker_id=?, claimed_at=?, lease_expires_at=?,
                    lease_token=?
                WHERE job_id=? AND state='PENDING'
                """,
                (worker_id, now, lease_exp, token, jid),
            ).rowcount

            if updated == 0:
                return None  # race: another worker got it first

            full = self._c.execute(
                "SELECT * FROM work_queue WHERE job_id=?", (jid,)
            ).fetchone()
            return self._row_to_record(full)

    def complete(
        self,
        job_id: str,
        lease_token: str,
        *,
        _now: float | None = None,
    ) -> None:
        """Mark a RUNNING job as DONE. Raises LeaseError on invalid token."""
        now = _now if _now is not None else time.time()
        with self._tx():
            row = self._c.execute(
                "SELECT * FROM work_queue WHERE job_id=? AND state='RUNNING'",
                (job_id,),
            ).fetchone()
            if row is None:
                raise LeaseError(f"Job {job_id!r} not found or not RUNNING")
            if not self._verify_token(job_id, row["worker_id"], row["claimed_at"], lease_token):
                raise LeaseError(f"Lease token mismatch for job {job_id!r}")
            self._c.execute(
                "UPDATE work_queue SET state='DONE', completed_at=?, lease_token=NULL WHERE job_id=?",
                (now, job_id),
            )

    def fail(
        self,
        job_id: str,
        lease_token: str,
        error: str = "",
        *,
        permanent: bool = False,
        _now: float | None = None,
    ) -> JobState:
        """
        Mark a RUNNING job as failed.

        If retries remain and ``permanent`` is False, resets to PENDING.
        Otherwise marks FAILED.  Returns the resulting state.
        Raises LeaseError on invalid token.
        """
        now = _now if _now is not None else time.time()
        with self._tx():
            row = self._c.execute(
                "SELECT * FROM work_queue WHERE job_id=? AND state='RUNNING'",
                (job_id,),
            ).fetchone()
            if row is None:
                raise LeaseError(f"Job {job_id!r} not found or not RUNNING")
            if not self._verify_token(job_id, row["worker_id"], row["claimed_at"], lease_token):
                raise LeaseError(f"Lease token mismatch for job {job_id!r}")

            retry_count = row["retry_count"] + 1
            max_retries = row["max_retries"]

            if permanent or retry_count >= max_retries:
                self._c.execute(
                    """
                    UPDATE work_queue
                    SET state='FAILED', failed_at=?, retry_count=?, error=?,
                        lease_token=NULL, worker_id=NULL, lease_expires_at=NULL
                    WHERE job_id=?
                    """,
                    (now, retry_count, error, job_id),
                )
                return JobState.FAILED
            else:
                self._c.execute(
                    """
                    UPDATE work_queue
                    SET state='PENDING', retry_count=?, error=?,
                        lease_token=NULL, worker_id=NULL,
                        claimed_at=NULL, lease_expires_at=NULL
                    WHERE job_id=?
                    """,
                    (retry_count, error, job_id),
                )
                return JobState.PENDING

    def heartbeat(
        self,
        job_id: str,
        lease_token: str,
        *,
        extend_s: float = 300.0,
        _now: float | None = None,
    ) -> float:
        """Extend the lease expiry by ``extend_s`` seconds. Returns new expiry."""
        now = _now if _now is not None else time.time()
        with self._tx():
            row = self._c.execute(
                "SELECT * FROM work_queue WHERE job_id=? AND state='RUNNING'",
                (job_id,),
            ).fetchone()
            if row is None:
                raise LeaseError(f"Job {job_id!r} not found or not RUNNING")
            if not self._verify_token(job_id, row["worker_id"], row["claimed_at"], lease_token):
                raise LeaseError(f"Lease token mismatch for job {job_id!r}")
            new_exp = now + extend_s
            self._c.execute(
                "UPDATE work_queue SET lease_expires_at=? WHERE job_id=?",
                (new_exp, job_id),
            )
            return new_exp

    def recover_stalled(self, *, _now: float | None = None) -> int:
        """
        Detect RUNNING jobs with expired leases and reset them to PENDING.

        Returns the number of jobs recovered.
        """
        now = _now if _now is not None else time.time()
        with self._tx():
            result = self._c.execute(
                """
                UPDATE work_queue
                SET state='PENDING',
                    worker_id=NULL, lease_token=NULL,
                    claimed_at=NULL, lease_expires_at=NULL
                WHERE state='RUNNING' AND lease_expires_at IS NOT NULL
                  AND lease_expires_at < ?
                """,
                (now,),
            )
            return result.rowcount

    def get(self, job_id: str) -> Optional[JobRecord]:
        """Fetch one job by ID, or None if not found."""
        row = self._c.execute(
            "SELECT * FROM work_queue WHERE job_id=?", (job_id,)
        ).fetchone()
        return self._row_to_record(row) if row else None

    def list_by_state(self, state: JobState) -> List[JobRecord]:
        rows = self._c.execute(
            "SELECT * FROM work_queue WHERE state=? ORDER BY created_at",
            (state.value,),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def stats(self) -> dict:
        """Return counts by state."""
        rows = self._c.execute(
            "SELECT state, COUNT(*) AS n FROM work_queue GROUP BY state"
        ).fetchall()
        return {r["state"]: r["n"] for r in rows}
