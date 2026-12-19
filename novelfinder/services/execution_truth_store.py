from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterator
import hashlib
import json
import os
import sqlite3
import threading
import time

from novelfinder.services.execution_semantics import WorkIR


SCHEMA_VERSION = 1


class StaleFencingToken(RuntimeError):
    pass


class TruthStore:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.dir = self.root / "data" / "work_control" / "execution_truth"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.dir / "truth.db"
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS controller(
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    epoch INTEGER NOT NULL,
                    owner TEXT NOT NULL,
                    heartbeat REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS work(
                    work_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    desired_state TEXT NOT NULL,
                    observed_state TEXT NOT NULL,
                    committed_state TEXT NOT NULL,
                    next_action TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    lease_epoch INTEGER NOT NULL,
                    controller_epoch INTEGER NOT NULL,
                    logical_seq INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_work_run_stage ON work(run_id, stage);
                CREATE INDEX IF NOT EXISTS idx_work_state ON work(observed_state, updated_at);
                CREATE TABLE IF NOT EXISTS events(
                    event_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    at REAL NOT NULL,
                    work_id TEXT,
                    event_type TEXT NOT NULL,
                    controller_epoch INTEGER NOT NULL,
                    work_epoch INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS outbox(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedupe_key TEXT UNIQUE NOT NULL,
                    kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    delivered_at REAL
                );
                CREATE TABLE IF NOT EXISTS failure_stats(
                    fingerprint TEXT PRIMARY KEY,
                    family TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    count INTEGER NOT NULL,
                    first_at REAL NOT NULL,
                    last_at REAL NOT NULL,
                    circuit_open_until REAL NOT NULL DEFAULT 0
                );
                """
            )
            conn.execute(
                "INSERT INTO meta(key,value) VALUES('schema_version',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(SCHEMA_VERSION),),
            )

    def acquire_controller(self, owner: str, *, stale_after_seconds: float = 45.0) -> int | None:
        now = time.time()
        stale_after = max(5.0, float(stale_after_seconds))
        with self._lock, self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT epoch,owner,heartbeat FROM controller WHERE singleton=1").fetchone()
            if row and str(row[1]) != str(owner) and (now - float(row[2])) <= stale_after:
                conn.execute("COMMIT")
                return None
            epoch = int(row[0]) + 1 if row else 1
            conn.execute(
                "INSERT INTO controller(singleton,epoch,owner,heartbeat) VALUES(1,?,?,?) "
                "ON CONFLICT(singleton) DO UPDATE SET epoch=excluded.epoch, owner=excluded.owner, heartbeat=excluded.heartbeat",
                (epoch, owner, now),
            )
            conn.execute("COMMIT")
            return epoch

    def heartbeat_controller(self, owner: str, epoch: int) -> bool:
        with self.connection() as conn:
            cur = conn.execute(
                "UPDATE controller SET heartbeat=? WHERE singleton=1 AND owner=? AND epoch=?",
                (time.time(), owner, int(epoch)),
            )
            return cur.rowcount == 1

    def upsert_work(self, work: WorkIR, event_type: str = "work_upsert") -> None:
        work.validate()
        now = time.time()
        work.updated_at = now
        payload = json.dumps(asdict(work), ensure_ascii=False, sort_keys=True)
        with self._lock, self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT logical_seq FROM work WHERE work_id=?", (work.work_id,)).fetchone()
            next_seq = max(int(work.logical_seq), int(existing[0]) + 1 if existing else 1)
            work.logical_seq = next_seq
            payload = json.dumps(asdict(work), ensure_ascii=False, sort_keys=True)
            conn.execute(
                """
                INSERT INTO work(work_id,run_id,stage,desired_state,observed_state,committed_state,next_action,owner,
                                 lease_epoch,controller_epoch,logical_seq,payload_json,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(work_id) DO UPDATE SET
                    run_id=excluded.run_id, stage=excluded.stage, desired_state=excluded.desired_state,
                    observed_state=excluded.observed_state, committed_state=excluded.committed_state,
                    next_action=excluded.next_action, owner=excluded.owner, lease_epoch=excluded.lease_epoch,
                    controller_epoch=excluded.controller_epoch, logical_seq=excluded.logical_seq,
                    payload_json=excluded.payload_json, updated_at=excluded.updated_at
                """,
                (
                    work.work_id, work.run_id, work.stage, work.desired_state, work.observed_state,
                    work.committed_state, work.next_action, work.owner, int(work.lease_epoch),
                    int(work.controller_epoch), int(work.logical_seq), payload, now,
                ),
            )
            conn.execute(
                "INSERT INTO events(at,work_id,event_type,controller_epoch,work_epoch,payload_json) VALUES(?,?,?,?,?,?)",
                (now, work.work_id, event_type, int(work.controller_epoch), int(work.lease_epoch), payload),
            )
            conn.execute("COMMIT")

    def get_work(self, work_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute("SELECT payload_json FROM work WHERE work_id=?", (work_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list_nonterminal(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM work WHERE observed_state NOT IN ('completed','canceled') ORDER BY updated_at"
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def claim(self, work_id: str, owner: str, controller_epoch: int) -> int:
        with self._lock, self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT lease_epoch,payload_json FROM work WHERE work_id=?", (work_id,)).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                raise KeyError(work_id)
            lease = int(row[0]) + 1
            payload = json.loads(row[1])
            payload.update({"owner": owner, "lease_epoch": lease, "controller_epoch": int(controller_epoch), "observed_state": "running", "next_action": "execute"})
            now = time.time()
            conn.execute(
                "UPDATE work SET owner=?,lease_epoch=?,controller_epoch=?,observed_state='running',next_action='execute',payload_json=?,updated_at=? WHERE work_id=?",
                (owner, lease, int(controller_epoch), json.dumps(payload, ensure_ascii=False, sort_keys=True), now, work_id),
            )
            conn.execute(
                "INSERT INTO events(at,work_id,event_type,controller_epoch,work_epoch,payload_json) VALUES(?,?,?,?,?,?)",
                (now, work_id, "claim", int(controller_epoch), lease, json.dumps(payload, ensure_ascii=False, sort_keys=True)),
            )
            conn.execute("COMMIT")
            return lease

    def commit(self, work_id: str, *, owner: str, lease_epoch: int, controller_epoch: int, committed_state: str) -> None:
        with self._lock, self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT owner,lease_epoch,controller_epoch,payload_json,committed_state FROM work WHERE work_id=?",
                (work_id,),
            ).fetchone()
            if not row:
                conn.execute("ROLLBACK")
                raise KeyError(work_id)
            if row[4] == committed_state:
                conn.execute("COMMIT")
                return
            if row[0] != owner or int(row[1]) != int(lease_epoch) or int(row[2]) != int(controller_epoch):
                conn.execute("ROLLBACK")
                raise StaleFencingToken(work_id)
            payload = json.loads(row[3])
            payload.update({"observed_state": "completed", "committed_state": committed_state, "next_action": "none"})
            now = time.time()
            conn.execute(
                "UPDATE work SET observed_state='completed',committed_state=?,next_action='none',payload_json=?,updated_at=? WHERE work_id=?",
                (committed_state, json.dumps(payload, ensure_ascii=False, sort_keys=True), now, work_id),
            )
            conn.execute(
                "INSERT INTO events(at,work_id,event_type,controller_epoch,work_epoch,payload_json) VALUES(?,?,?,?,?,?)",
                (now, work_id, "commit", int(controller_epoch), int(lease_epoch), json.dumps(payload, ensure_ascii=False, sort_keys=True)),
            )
            conn.execute("COMMIT")

    def enqueue_outbox(self, kind: str, payload: dict[str, Any], dedupe_key: str) -> bool:
        with self.connection() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO outbox(dedupe_key,kind,payload_json,created_at) VALUES(?,?,?,?)",
                (dedupe_key, kind, json.dumps(payload, ensure_ascii=False, sort_keys=True), time.time()),
            )
            return cur.rowcount == 1

    def pending_outbox(self, kind: str | None = None) -> list[dict[str, Any]]:
        with self.connection() as conn:
            if kind:
                rows = conn.execute("SELECT * FROM outbox WHERE delivered_at IS NULL AND kind=? ORDER BY id", (kind,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM outbox WHERE delivered_at IS NULL ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    def mark_outbox_delivered(self, row_id: int) -> None:
        with self.connection() as conn:
            conn.execute("UPDATE outbox SET delivered_at=? WHERE id=?", (time.time(), int(row_id)))

    @staticmethod
    def stable_id(*parts: str) -> str:
        return hashlib.sha256("\x1f".join(map(str, parts)).encode("utf-8", "replace")).hexdigest()[:32]

    def close(self) -> None:
        # Connections are short-lived and deterministically closed. This method is intentionally a no-op.
        return None
