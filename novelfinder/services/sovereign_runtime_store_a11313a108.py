from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import json
import os
import sqlite3
import time
from typing import Iterator, Any

from .sovereign_runtime_models_a11313a108 import WorkUnit, WorkState

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 ts REAL NOT NULL,
 event_type TEXT NOT NULL,
 entity_id TEXT NOT NULL,
 controller_epoch INTEGER NOT NULL DEFAULT 0,
 payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS work(
 work_id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL,
 goal_id TEXT NOT NULL,
 stage TEXT NOT NULL,
 operation TEXT NOT NULL,
 input_fingerprint TEXT NOT NULL,
 observed_state TEXT NOT NULL,
 desired_state TEXT NOT NULL,
 committed_state TEXT NOT NULL,
 owner TEXT NOT NULL,
 lease_epoch INTEGER NOT NULL,
 controller_epoch INTEGER NOT NULL,
 next_action TEXT NOT NULL,
 reason TEXT NOT NULL,
 total_units INTEGER NOT NULL,
 accounted_units INTEGER NOT NULL,
 priority REAL NOT NULL,
 metadata TEXT NOT NULL,
 updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS controller(
 singleton INTEGER PRIMARY KEY CHECK(singleton=1),
 owner TEXT NOT NULL,
 epoch INTEGER NOT NULL,
 heartbeat REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 created_at REAL NOT NULL,
 kind TEXT NOT NULL,
 dedupe_key TEXT NOT NULL UNIQUE,
 payload TEXT NOT NULL,
 delivered_at REAL
);
CREATE TABLE IF NOT EXISTS recovery_learning(
 failure_fingerprint TEXT NOT NULL,
 action TEXT NOT NULL,
 successes INTEGER NOT NULL DEFAULT 0,
 failures INTEGER NOT NULL DEFAULT 0,
 ewma_seconds REAL,
 updated_at REAL NOT NULL,
 PRIMARY KEY(failure_fingerprint, action)
);
CREATE TABLE IF NOT EXISTS incidents(
 incident_id TEXT PRIMARY KEY,
 fingerprint TEXT NOT NULL,
 work_id TEXT NOT NULL,
 status TEXT NOT NULL,
 first_seen REAL NOT NULL,
 last_seen REAL NOT NULL,
 resolved_at REAL,
 resolved_by TEXT,
 superseded_by TEXT,
 payload TEXT NOT NULL
);
"""


class SovereignStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.dir = self.root / "data" / "work_control" / "sovereign_runtime"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.dir / "sovereign_runtime.sqlite"
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def _initialize(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(SCHEMA)
            conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('version','A1.13.13A.10.8')")
        finally:
            conn.close()

    def event(self, event_type: str, entity_id: str, payload: dict[str, Any], controller_epoch: int = 0, conn: sqlite3.Connection | None = None) -> None:
        own = conn is None
        c = conn or self._connect()
        try:
            c.execute("INSERT INTO events(ts,event_type,entity_id,controller_epoch,payload) VALUES(?,?,?,?,?)",
                      (time.time(), event_type, entity_id, int(controller_epoch), json.dumps(payload, ensure_ascii=True, sort_keys=True, default=str)))
        finally:
            if own:
                c.close()

    def acquire_controller(self, owner: str, stale_after: float = 30.0) -> int | None:
        now = time.time()
        with self.tx() as conn:
            row = conn.execute("SELECT owner,epoch,heartbeat FROM controller WHERE singleton=1").fetchone()
            if row and row["owner"] != owner and now - float(row["heartbeat"]) < stale_after:
                return None
            epoch = (int(row["epoch"]) + 1) if row else 1
            conn.execute("INSERT OR REPLACE INTO controller(singleton,owner,epoch,heartbeat) VALUES(1,?,?,?)", (owner, epoch, now))
            self.event("CONTROLLER_ACQUIRED", owner, {"epoch": epoch}, epoch, conn)
            return epoch

    def heartbeat_controller(self, owner: str, epoch: int) -> bool:
        with self.tx() as conn:
            cur = conn.execute("UPDATE controller SET heartbeat=? WHERE singleton=1 AND owner=? AND epoch=?",
                               (time.time(), owner, int(epoch)))
            return cur.rowcount == 1

    def controller_valid(self, owner: str, epoch: int) -> bool:
        conn = self._connect()
        try:
            row = conn.execute("SELECT 1 FROM controller WHERE singleton=1 AND owner=? AND epoch=?", (owner, int(epoch))).fetchone()
            return bool(row)
        finally:
            conn.close()

    def upsert_work(self, work: WorkUnit) -> None:
        work.validate()
        with self.tx() as conn:
            old = conn.execute("SELECT observed_state,owner,lease_epoch,controller_epoch FROM work WHERE work_id=?", (work.work_id,)).fetchone()
            if old:
                # Reconciliation must not demote an actively owned/running unit.
                old_state = WorkState(old["observed_state"])
                if old_state == WorkState.RUNNING and work.observed_state in {WorkState.PENDING, WorkState.QUEUED, WorkState.REQUIRED}:
                    work.observed_state = old_state
                    work.owner = old["owner"]
                    work.lease_epoch = int(old["lease_epoch"])
                    work.controller_epoch = int(old["controller_epoch"])
                    work.next_action = "observe_progress"
            conn.execute("""
                INSERT INTO work(work_id,project_id,goal_id,stage,operation,input_fingerprint,observed_state,desired_state,committed_state,owner,lease_epoch,controller_epoch,next_action,reason,total_units,accounted_units,priority,metadata,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(work_id) DO UPDATE SET
                  project_id=excluded.project_id, goal_id=excluded.goal_id, stage=excluded.stage, operation=excluded.operation,
                  input_fingerprint=excluded.input_fingerprint, observed_state=excluded.observed_state, desired_state=excluded.desired_state,
                  committed_state=excluded.committed_state, owner=excluded.owner, lease_epoch=excluded.lease_epoch,
                  controller_epoch=excluded.controller_epoch, next_action=excluded.next_action, reason=excluded.reason,
                  total_units=excluded.total_units, accounted_units=excluded.accounted_units, priority=excluded.priority,
                  metadata=excluded.metadata, updated_at=excluded.updated_at
            """, (
                work.work_id, work.project_id, work.goal_id, work.stage, work.operation, work.input_fingerprint,
                work.observed_state.value, work.desired_state, work.committed_state, work.owner, work.lease_epoch,
                work.controller_epoch, work.next_action, work.reason, work.total_units, work.accounted_units,
                work.priority, json.dumps(work.metadata, ensure_ascii=True, sort_keys=True, default=str), time.time()
            ))
            self.event("WORK_UPSERT", work.work_id, {"state": work.observed_state.value, "next_action": work.next_action}, work.controller_epoch, conn)

    def claim_work(self, work_id: str, owner: str, controller_epoch: int) -> int | None:
        with self.tx() as conn:
            if not conn.execute("SELECT 1 FROM controller WHERE singleton=1 AND epoch=?", (int(controller_epoch),)).fetchone():
                return None
            row = conn.execute("SELECT observed_state,lease_epoch FROM work WHERE work_id=?", (work_id,)).fetchone()
            if not row or WorkState(row["observed_state"]) not in {WorkState.PENDING, WorkState.QUEUED, WorkState.RECOVERING, WorkState.WAITING_RESOURCE}:
                return None
            lease_epoch = int(row["lease_epoch"]) + 1
            conn.execute("UPDATE work SET observed_state=?, owner=?, lease_epoch=?, controller_epoch=?, next_action=?, updated_at=? WHERE work_id=?",
                         (WorkState.RUNNING.value, owner, lease_epoch, controller_epoch, "observe_progress", time.time(), work_id))
            self.event("WORK_CLAIMED", work_id, {"owner": owner, "lease_epoch": lease_epoch}, controller_epoch, conn)
            return lease_epoch

    def commit_work(self, work_id: str, owner: str, lease_epoch: int, controller_epoch: int, artifact: dict[str, Any]) -> bool:
        with self.tx() as conn:
            row = conn.execute("SELECT observed_state,owner,lease_epoch,controller_epoch FROM work WHERE work_id=?", (work_id,)).fetchone()
            if not row:
                return False
            if row["owner"] != owner or int(row["lease_epoch"]) != int(lease_epoch) or int(row["controller_epoch"]) != int(controller_epoch):
                self.event("STALE_FENCING_REJECTED", work_id, {"owner": owner, "lease_epoch": lease_epoch}, controller_epoch, conn)
                return False
            if WorkState(row["observed_state"]) == WorkState.COMMITTED:
                return True
            conn.execute("UPDATE work SET observed_state=?, committed_state='artifact_validated', next_action='', updated_at=? WHERE work_id=?",
                         (WorkState.COMMITTED.value, time.time(), work_id))
            self.event("WORK_COMMITTED", work_id, artifact, controller_epoch, conn)
            return True

    def transition(self, work_id: str, *, state: WorkState, next_action: str, reason: str = "", controller_epoch: int = 0) -> None:
        if state in {WorkState.COMMITTED, WorkState.TERMINAL_FAILED, WorkState.CANCELED}:
            next_action = ""
        elif not next_action:
            raise ValueError("nonterminal transition requires next_action")
        with self.tx() as conn:
            conn.execute("UPDATE work SET observed_state=?,next_action=?,reason=?,updated_at=? WHERE work_id=?",
                         (state.value, next_action, reason, time.time(), work_id))
            self.event("WORK_TRANSITION", work_id, {"state": state.value, "next_action": next_action, "reason": reason}, controller_epoch, conn)

    def enqueue_outbox(self, kind: str, dedupe_key: str, payload: dict[str, Any], conn: sqlite3.Connection | None = None) -> bool:
        own = conn is None
        c = conn or self._connect()
        try:
            cur = c.execute("INSERT OR IGNORE INTO outbox(created_at,kind,dedupe_key,payload) VALUES(?,?,?,?)",
                            (time.time(), kind, dedupe_key, json.dumps(payload, ensure_ascii=True, sort_keys=True, default=str)))
            return cur.rowcount == 1
        finally:
            if own:
                c.close()

    def pending_outbox(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM outbox WHERE delivered_at IS NULL ORDER BY id").fetchall()]
        finally:
            conn.close()

    def mark_outbox_delivered(self, item_id: int) -> None:
        with self.tx() as conn:
            conn.execute("UPDATE outbox SET delivered_at=? WHERE id=?", (time.time(), int(item_id)))

    def list_work(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM work ORDER BY priority DESC, updated_at ASC").fetchall()]
        finally:
            conn.close()

    def close_probe(self) -> None:
        # Opens and closes a real connection, then checkpoints WAL to exercise Windows handle lifecycle.
        conn = self._connect()
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
