from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import hashlib
from contextlib import contextmanager
import json
import math
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Mapping

VERSION = "A1.13.13A.10.7.1-universal-convergence-kernel-sqlite-lifecycle"


class WorkState(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_RESOURCE = "WAITING_RESOURCE"
    WAITING_BACKEND = "WAITING_BACKEND"
    RECOVERING = "RECOVERING"
    FAILED = "FAILED"
    DEAD_LETTER = "DEAD_LETTER"
    COMMITTED = "COMMITTED"
    CANCELED = "CANCELED"


TERMINAL = {WorkState.COMMITTED.value, WorkState.CANCELED.value, WorkState.DEAD_LETTER.value}


@dataclass(frozen=True)
class RecoveryDecision:
    action: str
    reason: str
    confidence: float
    recheck_after_seconds: float = 5.0


@dataclass(frozen=True)
class ProgressVector:
    completed_units: int = 0
    produced_units: int = 0
    output_bytes: int = 0
    checkpoint_seq: int = 0
    heartbeat_seq: int = 0
    cpu_seconds: float = 0.0
    gpu_busy_proxy: float = 0.0
    queue_remaining: int = 0
    error_count: int = 0

    def delta(self, other: "ProgressVector") -> "ProgressVector":
        return ProgressVector(
            completed_units=self.completed_units - other.completed_units,
            produced_units=self.produced_units - other.produced_units,
            output_bytes=self.output_bytes - other.output_bytes,
            checkpoint_seq=self.checkpoint_seq - other.checkpoint_seq,
            heartbeat_seq=self.heartbeat_seq - other.heartbeat_seq,
            cpu_seconds=self.cpu_seconds - other.cpu_seconds,
            gpu_busy_proxy=self.gpu_busy_proxy - other.gpu_busy_proxy,
            queue_remaining=self.queue_remaining - other.queue_remaining,
            error_count=self.error_count - other.error_count,
        )

    def causal_progress_score(self) -> float:
        return (
            max(0, self.completed_units) * 8.0
            + max(0, self.produced_units) * 4.0
            + max(0, self.checkpoint_seq) * 6.0
            + max(0, self.heartbeat_seq) * 0.35
            + max(0, self.output_bytes) / 1048576.0
            + max(0.0, self.cpu_seconds) * 0.1
            + max(0.0, self.gpu_busy_proxy) * 0.1
            + max(0, -self.queue_remaining) * 2.0
        )


class ConvergenceKernel:
    """Transactional work ledger, fencing and recovery memory."""

    def __init__(self, root: str | Path = derive_project_root()) -> None:
        self.root = Path(root)
        self.state_dir = self.root / "data" / "work_control" / "convergence_kernel"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.state_dir / "convergence.db"
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=20.0)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=FULL")
        con.execute("PRAGMA foreign_keys=ON")
        return con

    @contextmanager
    def _connection(self):
        """Transactional SQLite connection with deterministic handle release.

        sqlite3.Connection.__exit__ commits/rolls back but does not close the
        native handle. On Windows that keeps convergence.db/-wal/-shm locked
        and prevents rollback/self-test temporary directories from being
        removed. This wrapper makes close() part of the invariant.
        """
        con = self._connect()
        try:
            with con:
                yield con
        finally:
            con.close()

    def _init_db(self) -> None:
        schema = """
        CREATE TABLE IF NOT EXISTS work_units(
          operation_id TEXT PRIMARY KEY,
          run_id TEXT NOT NULL,
          stage TEXT NOT NULL,
          unit_key TEXT NOT NULL,
          desired_state TEXT NOT NULL,
          observed_state TEXT NOT NULL,
          owner TEXT,
          lease_epoch INTEGER NOT NULL DEFAULT 0,
          lease_expires_mono REAL,
          config_hash TEXT,
          input_fingerprint TEXT,
          artifact_path TEXT,
          artifact_hash TEXT,
          quality_ok INTEGER NOT NULL DEFAULT 0,
          progress_json TEXT NOT NULL DEFAULT '{}',
          next_action TEXT,
          reason TEXT,
          recheck_at_mono REAL,
          retry_count INTEGER NOT NULL DEFAULT 0,
          failure_fingerprint TEXT,
          created_wall REAL NOT NULL,
          updated_wall REAL NOT NULL,
          updated_mono REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS events(
          seq INTEGER PRIMARY KEY AUTOINCREMENT,
          wall REAL NOT NULL,
          mono REAL NOT NULL,
          operation_id TEXT NOT NULL,
          kind TEXT NOT NULL,
          payload_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_events_operation ON events(operation_id, seq);
        CREATE TABLE IF NOT EXISTS backend_stats(
          backend TEXT NOT NULL,
          context_key TEXT NOT NULL,
          alpha REAL NOT NULL DEFAULT 1.0,
          beta REAL NOT NULL DEFAULT 1.0,
          latency_ewma REAL,
          cost_ewma REAL,
          quality_ewma REAL,
          failures_same_fp INTEGER NOT NULL DEFAULT 0,
          circuit_open_until_mono REAL,
          last_failure_fp TEXT,
          PRIMARY KEY(backend, context_key)
        );
        CREATE TABLE IF NOT EXISTS recovery_stats(
          failure_fp TEXT NOT NULL,
          action TEXT NOT NULL,
          success_alpha REAL NOT NULL DEFAULT 1.0,
          success_beta REAL NOT NULL DEFAULT 1.0,
          latency_ewma REAL,
          PRIMARY KEY(failure_fp, action)
        );
        CREATE TABLE IF NOT EXISTS commits(
          operation_id TEXT PRIMARY KEY,
          lease_epoch INTEGER NOT NULL,
          artifact_hash TEXT,
          committed_wall REAL NOT NULL
        );
        """
        with self._connection() as con:
            con.executescript(schema)

    @staticmethod
    def operation_id(*parts: Any) -> str:
        payload = json.dumps(parts, ensure_ascii=True, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    @staticmethod
    def failure_fingerprint(exc: BaseException) -> str:
        text = f"{type(exc).__name__}:{exc}"
        return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:24]

    def emit(self, operation_id: str, kind: str, payload: Mapping[str, Any] | None = None) -> None:
        with self._connection() as con:
            con.execute(
                "INSERT INTO events(wall,mono,operation_id,kind,payload_json) VALUES(?,?,?,?,?)",
                (time.time(), time.monotonic(), operation_id, kind, json.dumps(dict(payload or {}), ensure_ascii=True, default=str)),
            )

    def ensure_work(self, *, operation_id: str, run_id: str, stage: str, unit_key: str,
                    desired_state: str = WorkState.RUNNING.value, config_hash: str = "",
                    input_fingerprint: str = "", next_action: str = "ACQUIRE_LEASE") -> None:
        now_w, now_m = time.time(), time.monotonic()
        sql = """INSERT INTO work_units(operation_id,run_id,stage,unit_key,desired_state,observed_state,
            config_hash,input_fingerprint,next_action,reason,recheck_at_mono,created_wall,updated_wall,updated_mono)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(operation_id) DO NOTHING"""
        with self._connection() as con:
            con.execute(sql, (operation_id, run_id, stage, unit_key, desired_state, WorkState.PENDING.value,
                              config_hash, input_fingerprint, next_action, "created", now_m, now_w, now_w, now_m))
        self.emit(operation_id, "ENSURE", {"stage": stage, "unit_key": unit_key})

    def acquire_lease(self, operation_id: str, owner: str, ttl_seconds: float = 30.0) -> int:
        now_m, now_w = time.monotonic(), time.time()
        with self._lock, self._connection() as con:
            row = con.execute(
                "SELECT lease_epoch, owner, lease_expires_mono, updated_wall "
                "FROM work_units WHERE operation_id=?",
                (operation_id,),
            ).fetchone()
            if not row:
                raise KeyError(operation_id)
            expires_mono = float(row["lease_expires_mono"] or 0.0)
            updated_wall = float(row["updated_wall"] or 0.0)
            wall_age = max(0.0, now_w - updated_wall)
            # monotonic() restarts after a host reboot.  A persisted expiry
            # from the previous boot can then look arbitrarily far ahead and
            # falsely block recovery forever.  Wall-clock age must also have
            # exceeded the lease TTL before this state is reassigned.
            reboot_stale = bool(
                expires_mono > now_m + max(120.0, float(ttl_seconds) * 4.0)
                and wall_age >= float(ttl_seconds)
            )
            if row["owner"] and expires_mono > now_m and row["owner"] != owner and not reboot_stale:
                raise RuntimeError(f"LEASE_BUSY:{row['owner']}")
            epoch = int(row["lease_epoch"] or 0) + 1
            con.execute("""UPDATE work_units SET owner=?,lease_epoch=?,lease_expires_mono=?,observed_state=?,
                next_action=?,reason=?,recheck_at_mono=?,updated_wall=?,updated_mono=? WHERE operation_id=?""",
                (owner, epoch, now_m + ttl_seconds, WorkState.RUNNING.value, "CONTINUE", "lease_acquired",
                 now_m + min(ttl_seconds / 2.0, 10.0), now_w, now_m, operation_id))
        self.emit(operation_id, "LEASE_ACQUIRED", {"owner": owner, "epoch": epoch, "ttl": ttl_seconds})
        return epoch

    def heartbeat(self, operation_id: str, owner: str, epoch: int, progress: ProgressVector | None = None,
                  ttl_seconds: float = 30.0, next_action: str = "CONTINUE") -> None:
        now_m, now_w = time.monotonic(), time.time()
        with self._connection() as con:
            row = con.execute("SELECT owner,lease_epoch FROM work_units WHERE operation_id=?", (operation_id,)).fetchone()
            if not row or row["owner"] != owner or int(row["lease_epoch"]) != int(epoch):
                raise RuntimeError("STALE_FENCING_TOKEN")
            con.execute("""UPDATE work_units SET lease_expires_mono=?,progress_json=?,next_action=?,reason=?,
                recheck_at_mono=?,updated_wall=?,updated_mono=? WHERE operation_id=?""",
                (now_m + ttl_seconds, json.dumps(asdict(progress or ProgressVector()), ensure_ascii=True), next_action,
                 "heartbeat", now_m + min(ttl_seconds / 2.0, 10.0), now_w, now_m, operation_id))
        self.emit(operation_id, "HEARTBEAT", {"owner": owner, "epoch": epoch, "progress": asdict(progress or ProgressVector())})

    def _transition(self, operation_id: str, state: str, next_action: str, reason: str,
                    recheck_seconds: float, bump_retry: bool = False, failure_fp: str | None = None) -> None:
        if state not in TERMINAL and not next_action:
            raise ValueError("NON_TERMINAL_REQUIRES_NEXT_ACTION")
        now_m, now_w = time.monotonic(), time.time()
        with self._connection() as con:
            con.execute("""UPDATE work_units SET observed_state=?,next_action=?,reason=?,recheck_at_mono=?,
                retry_count=retry_count+?,failure_fingerprint=COALESCE(?,failure_fingerprint),updated_wall=?,updated_mono=?
                WHERE operation_id=?""", (state, next_action, reason, now_m + max(0.0, recheck_seconds),
                1 if bump_retry else 0, failure_fp, now_w, now_m, operation_id))
        self.emit(operation_id, "STATE", {"state": state, "next_action": next_action, "reason": reason})

    def mark_waiting_resource(self, operation_id: str, reason: str, recheck_seconds: float = 3.0) -> None:
        self._transition(operation_id, WorkState.WAITING_RESOURCE.value, "RECHECK_RESOURCE", reason, recheck_seconds)

    def mark_recovering(self, operation_id: str, action: str, reason: str, recheck_seconds: float = 2.0) -> None:
        self._transition(operation_id, WorkState.RECOVERING.value, action, reason, recheck_seconds, bump_retry=True)

    def mark_failed(self, operation_id: str, exc: BaseException, *, dead_letter_after: int = 5) -> str:
        fp = self.failure_fingerprint(exc)
        with self._connection() as con:
            row = con.execute("SELECT retry_count FROM work_units WHERE operation_id=?", (operation_id,)).fetchone()
            retries = int(row["retry_count"] or 0) if row else 0
        state = WorkState.DEAD_LETTER.value if retries >= dead_letter_after else WorkState.FAILED.value
        next_action = "MANUAL_OR_SPECIALIZED_RECOVERY" if state == WorkState.DEAD_LETTER.value else "PLAN_RECOVERY"
        self._transition(operation_id, state, next_action, f"{type(exc).__name__}:{exc}", 1.0, failure_fp=fp)
        return fp

    def commit(self, operation_id: str, owner: str, epoch: int, artifact_path: str | Path | None = None,
               artifact_hash: str = "", quality_ok: bool = True) -> bool:
        now_w, now_m = time.time(), time.monotonic()
        if not quality_ok:
            raise RuntimeError("QUALITY_GATE_FAILED")
        p = Path(artifact_path) if artifact_path else None
        if p is not None and not p.exists():
            raise FileNotFoundError(str(p))
        with self._lock, self._connection() as con:
            row = con.execute("SELECT owner,lease_epoch FROM work_units WHERE operation_id=?", (operation_id,)).fetchone()
            if not row or row["owner"] != owner or int(row["lease_epoch"]) != int(epoch):
                raise RuntimeError("STALE_FENCING_TOKEN")
            if con.execute("SELECT 1 FROM commits WHERE operation_id=?", (operation_id,)).fetchone():
                return False
            con.execute("INSERT INTO commits(operation_id,lease_epoch,artifact_hash,committed_wall) VALUES(?,?,?,?)",
                        (operation_id, epoch, artifact_hash, now_w))
            con.execute("""UPDATE work_units SET observed_state=?,artifact_path=?,artifact_hash=?,quality_ok=1,
                next_action=NULL,reason=?,recheck_at_mono=NULL,updated_wall=?,updated_mono=? WHERE operation_id=?""",
                (WorkState.COMMITTED.value, str(p) if p else None, artifact_hash, "committed", now_w, now_m, operation_id))
        self.emit(operation_id, "COMMITTED", {"epoch": epoch, "artifact": str(p) if p else None})
        return True

    def classify_stall(self, previous: ProgressVector, current: ProgressVector, elapsed_seconds: float,
                       expected_p95: float, *, resource_wait: bool = False, dependency_wait: bool = False) -> RecoveryDecision:
        if resource_wait:
            return RecoveryDecision("RECHECK_RESOURCE", "valid_resource_wait", 0.99, min(10.0, max(1.0, expected_p95 / 10.0)))
        if dependency_wait:
            return RecoveryDecision("RECHECK_DEPENDENCY", "valid_dependency_wait", 0.99, 5.0)
        d = current.delta(previous)
        progress = d.causal_progress_score()
        time_ratio = elapsed_seconds / max(1.0, expected_p95)
        evidence = max(0.0, time_ratio - 1.0) + (1.0 if progress <= 1e-9 else -1.5)
        confidence = 1.0 / (1.0 + math.exp(-2.0 * evidence))
        if confidence >= 0.90 and progress <= 1e-9:
            return RecoveryDecision("REASSIGN_OR_REROUTE", "causal_progress_zero", confidence, 1.0)
        if progress > 0:
            return RecoveryDecision("CONTINUE", "causal_progress_observed", max(0.5, 1.0 - confidence), 5.0)
        return RecoveryDecision("OBSERVE", "insufficient_stall_evidence", confidence, 3.0)

    def update_backend(self, backend: str, context_key: str, *, success: bool, latency: float | None = None,
                       cost: float | None = None, quality: float | None = None, failure_fp: str = "") -> None:
        with self._connection() as con:
            row = con.execute("SELECT * FROM backend_stats WHERE backend=? AND context_key=?", (backend, context_key)).fetchone()
            if row is None:
                con.execute("INSERT INTO backend_stats(backend,context_key) VALUES(?,?)", (backend, context_key))
                row = con.execute("SELECT * FROM backend_stats WHERE backend=? AND context_key=?", (backend, context_key)).fetchone()
            a, b = float(row["alpha"]), float(row["beta"])
            a += 1.0 if success else 0.0
            b += 0.0 if success else 1.0
            def ew(old, new, k=0.2):
                if new is None:
                    return old
                return float(new) if old is None else (1 - k) * float(old) + k * float(new)
            same = int(row["failures_same_fp"] or 0)
            last_fp = row["last_failure_fp"] or ""
            if not success and failure_fp:
                same = same + 1 if last_fp == failure_fp else 1
            elif success:
                same, failure_fp = 0, ""
            circuit = row["circuit_open_until_mono"]
            if same >= 4:
                circuit = time.monotonic() + min(300.0, 15.0 * (2 ** min(4, same - 4)))
            con.execute("""UPDATE backend_stats SET alpha=?,beta=?,latency_ewma=?,cost_ewma=?,quality_ewma=?,
                failures_same_fp=?,circuit_open_until_mono=?,last_failure_fp=? WHERE backend=? AND context_key=?""",
                (a, b, ew(row["latency_ewma"], latency), ew(row["cost_ewma"], cost), ew(row["quality_ewma"], quality),
                 same, circuit, failure_fp or last_fp, backend, context_key))

    def backend_utility(self, backend: str, context_key: str, *, w_time=1.0, w_cost=1.0, w_fail=3.0, w_quality=2.0) -> float:
        with self._connection() as con:
            row = con.execute("SELECT * FROM backend_stats WHERE backend=? AND context_key=?", (backend, context_key)).fetchone()
        if row is None:
            return 0.0
        if row["circuit_open_until_mono"] and float(row["circuit_open_until_mono"]) > time.monotonic():
            return float("-inf")
        p_success = float(row["alpha"]) / max(1e-9, float(row["alpha"]) + float(row["beta"]))
        latency = float(row["latency_ewma"] or 0.0)
        cost = float(row["cost_ewma"] or 0.0)
        quality = float(row["quality_ewma"] or 1.0)
        return -(w_time * math.log1p(latency) + w_cost * cost + w_fail * (1 - p_success) + w_quality * (1 - quality))

    def record_recovery(self, failure_fp: str, action: str, success: bool, latency: float | None = None) -> None:
        with self._connection() as con:
            row = con.execute("SELECT * FROM recovery_stats WHERE failure_fp=? AND action=?", (failure_fp, action)).fetchone()
            if row is None:
                con.execute("INSERT INTO recovery_stats(failure_fp,action) VALUES(?,?)", (failure_fp, action))
                row = con.execute("SELECT * FROM recovery_stats WHERE failure_fp=? AND action=?", (failure_fp, action)).fetchone()
            a = float(row["success_alpha"]) + (1.0 if success else 0.0)
            b = float(row["success_beta"]) + (0.0 if success else 1.0)
            old = row["latency_ewma"]
            lat = old if latency is None else (float(latency) if old is None else 0.8 * float(old) + 0.2 * float(latency))
            con.execute("UPDATE recovery_stats SET success_alpha=?,success_beta=?,latency_ewma=? WHERE failure_fp=? AND action=?",
                        (a, b, lat, failure_fp, action))

    def best_recovery_action(self, failure_fp: str, allowed: Iterable[str]) -> str | None:
        allowed = policy_dynamic_value('dyn_f4ea206086bdff213ba501e5', list(allowed))
        rows = []
        with self._connection() as con:
            for action in allowed:
                row = con.execute("SELECT * FROM recovery_stats WHERE failure_fp=? AND action=?", (failure_fp, action)).fetchone()
                if row:
                    p = float(row["success_alpha"]) / (float(row["success_alpha"]) + float(row["success_beta"]))
                    penalty = math.log1p(float(row["latency_ewma"] or 0.0)) * 0.05
                    rows.append((p - penalty, action))
        return max(rows)[1] if rows else (allowed[0] if allowed else None)

    def due_nonterminal(self, limit: int = 50) -> list[dict[str, Any]]:
        now = time.monotonic()
        marks = ",".join("?" for _ in TERMINAL)
        sql = f"SELECT * FROM work_units WHERE observed_state NOT IN ({marks}) AND (recheck_at_mono IS NULL OR recheck_at_mono<=?) ORDER BY updated_mono ASC LIMIT ?"
        with self._connection() as con:
            rows = con.execute(sql, (*TERMINAL, now, limit)).fetchall()
        return [dict(r) for r in rows]

    def invariant_violations(self) -> list[str]:
        out: list[str] = []
        with self._connection() as con:
            rows = con.execute("SELECT * FROM work_units").fetchall()
            for r in rows:
                state = r["observed_state"]
                if state not in TERMINAL and not r["next_action"]:
                    out.append(f"NO_NEXT_ACTION:{r['operation_id']}")
                if state == WorkState.RUNNING.value and (not r["owner"] or not r["lease_expires_mono"]):
                    out.append(f"RUNNING_WITHOUT_LEASE:{r['operation_id']}")
                if state == WorkState.COMMITTED.value and not int(r["quality_ok"] or 0):
                    out.append(f"COMMITTED_WITHOUT_QUALITY:{r['operation_id']}")
        return out


_DEFAULT: ConvergenceKernel | None = None
_DEFAULT_LOCK = threading.Lock()


def get_kernel(root: str | Path = derive_project_root()) -> ConvergenceKernel:
    global _DEFAULT
    if _DEFAULT is None:
        with _DEFAULT_LOCK:
            if _DEFAULT is None:
                _DEFAULT = ConvergenceKernel(root)
    return _DEFAULT


def normalize_proposal(value: Any) -> dict[str, Any]:
    if value is None:
        return {"edits": []}
    if isinstance(value, Mapping):
        out = dict(value)
        edits = out.get("edits")
        if edits is None:
            out["edits"] = []
        elif not isinstance(edits, list):
            out["edits"] = [edits]
        return out
    if isinstance(value, list):
        return {"edits": value}
    raise TypeError(f"PROPOSAL_SCHEMA_MISMATCH:{type(value).__name__}")
