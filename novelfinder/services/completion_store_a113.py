from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import contextlib
import hashlib
import json
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

VERSION = "A1.13.8-completion-store-delegation-lease-reason-compat-1"
TERMINAL = {"done", "obsolete", "cancelled"}
ACTIONABLE = {"ready", "failed", "stalled", "verify_only", "retry"}
TRIAGE_ACTIONABLE = {"review", "blocked"}
DISCOVERY_TRIAGE = {"discovered"}
COORDINATED = {"delegated"}
OPEN_STATES = ACTIONABLE | TRIAGE_ACTIONABLE | DISCOVERY_TRIAGE | COORDINATED | {"running", "wait_external"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def stable_id(*parts: Any) -> str:
    raw = "|".join(str(p or "").strip() for p in parts)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:32]


@dataclass(slots=True)
class WorkItem:
    work_id: str
    domain: str
    project_id: str
    stage: str
    state: str
    priority: float = 0.0
    source: str = ""
    summary: str = ""
    error_hash: str = ""
    error_text: str = ""
    attempts: int = 0
    external_dependency: bool = False
    estimated_cost_usd: float = 0.0
    input_fingerprint: str = ""
    metadata: dict[str, Any] | None = None


class CompletionStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextlib.contextmanager
    def _connect(self):
        """Open a transactional SQLite connection and ALWAYS close its OS handle.

        sqlite3.Connection.__exit__ commits/rolls back but does not close the
        connection. On Windows that keeps the database/WAL files locked and
        breaks TemporaryDirectory/rmtree cleanup. A1.13.2 owns the full
        connection lifecycle explicitly.
        """
        conn = sqlite3.connect(self.path, timeout=30.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=30000")
            yield conn
            conn.commit()
        except BaseException:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS work_items(
                    work_id TEXT PRIMARY KEY,
                    domain TEXT NOT NULL,
                    project_id TEXT NOT NULL DEFAULT '',
                    stage TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL,
                    priority REAL NOT NULL DEFAULT 0,
                    source TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    error_hash TEXT NOT NULL DEFAULT '',
                    error_text TEXT NOT NULL DEFAULT '',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    external_dependency INTEGER NOT NULL DEFAULT 0,
                    estimated_cost_usd REAL NOT NULL DEFAULT 0,
                    input_fingerprint TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_action_at TEXT,
                    terminal_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_work_state_priority
                    ON work_items(state, priority DESC, updated_at ASC);
                CREATE INDEX IF NOT EXISTS idx_work_project
                    ON work_items(project_id, stage);

                CREATE TABLE IF NOT EXISTS events(
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    work_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_work ON events(work_id, event_id DESC);

                CREATE TABLE IF NOT EXISTS leases(
                    work_id TEXT PRIMARY KEY,
                    lease_id TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    expires_epoch REAL NOT NULL,
                    acquired_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS file_index(
                    path TEXT PRIMARY KEY,
                    size INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    sha256 TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '',
                    last_scanned_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS provider_stats(
                    provider_id TEXT PRIMARY KEY,
                    calls INTEGER NOT NULL DEFAULT 0,
                    successes INTEGER NOT NULL DEFAULT 0,
                    failures INTEGER NOT NULL DEFAULT 0,
                    total_latency_ms REAL NOT NULL DEFAULT 0,
                    total_cost_usd REAL NOT NULL DEFAULT 0,
                    last_error_hash TEXT NOT NULL DEFAULT '',
                    last_used_at TEXT
                );

                CREATE TABLE IF NOT EXISTS spend_ledger(
                    spend_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    work_id TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    estimated_cost_usd REAL NOT NULL DEFAULT 0,
                    actual_cost_usd REAL NOT NULL DEFAULT 0,
                    paid INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    cost_status TEXT NOT NULL DEFAULT 'actual'
                );
                """
            )
            columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(spend_ledger)")}
            if "cost_status" not in columns:
                conn.execute(
                    "ALTER TABLE spend_ledger ADD COLUMN cost_status TEXT NOT NULL DEFAULT 'actual'"
                )

    def emit(self, work_id: str, event_type: str, payload: dict[str, Any] | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO events(work_id,event_type,payload_json,created_at) VALUES(?,?,?,?)",
                (work_id, event_type, _json(payload or {}), utc_now()),
            )

    def upsert(self, item: WorkItem) -> dict[str, Any]:
        now = utc_now()
        meta = dict(item.metadata or {})
        with self._connect() as conn:
            before = conn.execute("SELECT * FROM work_items WHERE work_id=?", (item.work_id,)).fetchone()
            if before is not None:
                # Observation scans must not erase plans/native-dispatch state. SQLite
                # FullCycle is scanned every cycle, while AI/native metadata is written
                # between scans. Merge the new observation over the existing metadata.
                try:
                    existing_meta = json.loads(str(before["metadata_json"] or "{}"))
                    if not isinstance(existing_meta, dict):
                        existing_meta = {}
                except Exception:
                    existing_meta = {}
                existing_meta.update(meta)
                meta = existing_meta
            effective_state = item.state
            # Only an explicitly reconciled code completion survives an
            # unchanged discovery observation. New input/errors reopen work.
            if before is not None:
                try:
                    saved = json.loads(str(before["metadata_json"] or "{}"))
                except (TypeError, ValueError):
                    saved = {}
                completion = saved.get("_code_completion") if isinstance(saved, dict) else None
                if isinstance(completion, dict):
                    same_completion = (
                        str(before["state"] or "") == "done"
                        and bool(completion.get("input_fingerprint"))
                        and completion.get("input_fingerprint") == str(item.input_fingerprint or "")
                        and completion.get("source") == str(item.source or "")
                        and completion.get("error_hash") == str(item.error_hash or "")
                    )
                    if same_completion:
                        effective_state = "done"
                        meta["_code_completion"] = completion
                    else:
                        # Retain the old transaction identity so its durable
                        # ACK cannot close a newly reopened observation.
                        meta["_code_completion"] = completion
            if before is not None and str(before["state"] or "") == "delegated":
                same_input = str(before["input_fingerprint"] or "") == str(item.input_fingerprint or "")
                try:
                    lease_until = float(meta.get("dispatch_lease_until_epoch") or 0.0)
                except Exception:
                    lease_until = 0.0
                dispatch_path = Path(str(meta.get("dispatch_path") or "")) if meta.get("dispatch_path") else None
                if same_input and lease_until > time.time() and dispatch_path is not None and dispatch_path.is_file():
                    effective_state = "delegated"
            if before is None:
                conn.execute(
                    """
                    INSERT INTO work_items(
                      work_id,domain,project_id,stage,state,priority,source,summary,error_hash,error_text,
                      attempts,external_dependency,estimated_cost_usd,input_fingerprint,metadata_json,
                      first_seen_at,last_seen_at,updated_at,terminal_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        item.work_id, item.domain, item.project_id, item.stage, effective_state,
                        float(item.priority), item.source, item.summary, item.error_hash,
                        item.error_text[:8000], int(item.attempts), int(bool(item.external_dependency)),
                        float(item.estimated_cost_usd), item.input_fingerprint, _json(meta), now, now, now,
                        now if effective_state in TERMINAL else None,
                    ),
                )
                changed = True
                old_state = None
            else:
                old_state = str(before["state"])
                preserved_attempts = max(int(before["attempts"] or 0), int(item.attempts or 0))
                conn.execute(
                    """
                    UPDATE work_items SET
                      domain=?, project_id=?, stage=?, state=?, priority=?, source=?, summary=?,
                      error_hash=?, error_text=?, attempts=?, external_dependency=?, estimated_cost_usd=?,
                      input_fingerprint=?, metadata_json=?, last_seen_at=?, updated_at=?,
                      terminal_at=CASE WHEN ? IN ('done','obsolete','cancelled') THEN COALESCE(terminal_at,?) ELSE NULL END
                    WHERE work_id=?
                    """,
                    (
                        item.domain, item.project_id, item.stage, effective_state, float(item.priority), item.source,
                        item.summary, item.error_hash, item.error_text[:8000], preserved_attempts,
                        int(bool(item.external_dependency)), float(item.estimated_cost_usd), item.input_fingerprint,
                        _json(meta), now, now, effective_state, now, item.work_id,
                    ),
                )
                event_changed = any([
                    old_state != effective_state,
                    str(before["error_hash"] or "") != item.error_hash,
                    str(before["input_fingerprint"] or "") != item.input_fingerprint,
                ])
                changed = event_changed or abs(float(before["priority"] or 0) - float(item.priority)) > 1e-9
            if before is None:
                event_changed = True
        if event_changed:
            self.emit(item.work_id, "work_upsert", {"old_state": old_state, "new_state": effective_state, "source": item.source})
        return {"created": before is None, "changed": changed, "event_emitted": event_changed, "old_state": old_state, "state": effective_state}

    def set_state(self, work_id: str, state: str, *, details: dict[str, Any] | None = None) -> None:
        now = utc_now()
        with self._connect() as conn:
            row = conn.execute("SELECT state FROM work_items WHERE work_id=?", (work_id,)).fetchone()
            if row is None:
                raise KeyError(work_id)
            conn.execute(
                """UPDATE work_items SET state=?, updated_at=?, last_action_at=?,
                   terminal_at=CASE WHEN ? IN ('done','obsolete','cancelled') THEN ? ELSE NULL END
                   WHERE work_id=?""",
                (state, now, now, state, now, work_id),
            )
        self.emit(work_id, "state_change", {"old_state": str(row["state"]), "new_state": state, **(details or {})})

    def bump_attempt(self, work_id: str, *, error_hash: str = "", error_text: str = "", reason: str = "") -> int:
        # A1.13.8 keeps backward compatibility with native launchers that used
        # reason=... while the store had migrated to error_hash/error_text.
        clean_reason = str(reason or "").strip()
        if clean_reason and not error_text:
            error_text = clean_reason
        if clean_reason and not error_hash:
            error_hash = hashlib.sha256(clean_reason.encode("utf-8", "replace")).hexdigest()
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """UPDATE work_items SET attempts=attempts+1,error_hash=?,error_text=?,updated_at=?,last_action_at=?
                   WHERE work_id=?""",
                (error_hash, error_text[:8000], now, now, work_id),
            )
            row = conn.execute("SELECT attempts FROM work_items WHERE work_id=?", (work_id,)).fetchone()
        attempts = int(row["attempts"] if row else 0)
        self.emit(work_id, "attempt", {"attempts": attempts, "error_hash": error_hash, "reason": clean_reason[:240]})
        return attempts

    def get(self, work_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM work_items WHERE work_id=?", (work_id,)).fetchone()
        return self._decode(row) if row else {}

    def list_open(self, limit: int = policy_site_value('legacy.novelfinder.services.completion_store_a113.list_open.limit.L287', 'site_c087a7cd281fcd5f0eb712dc')) -> list[dict[str, Any]]:
        placeholders = ",".join("?" for _ in OPEN_STATES)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM work_items WHERE state IN ({placeholders}) ORDER BY priority DESC, updated_at ASC LIMIT ?",
                (*sorted(OPEN_STATES), int(limit)),
            ).fetchall()
        return [self._decode(r) for r in rows]

    def iter_open_pages(self, page_size: int = 250):
        """Yield ordered pages from one SQLite read snapshot.

        Callers must close the iterator when stopping before exhaustion. A
        single SELECT avoids offset drift while discovery updates the backlog.
        """
        page_size = max(1, min(1000, int(page_size)))
        placeholders = ",".join("?" for _ in OPEN_STATES)
        with self._connect() as conn:
            cursor = conn.execute(
                f"SELECT * FROM work_items WHERE state IN ({placeholders}) "
                "ORDER BY priority DESC, updated_at ASC, work_id ASC",
                tuple(sorted(OPEN_STATES)),
            )
            try:
                while True:
                    rows = cursor.fetchmany(page_size)
                    if not rows:
                        break
                    yield [self._decode(row) for row in rows]
            finally:
                cursor.close()

    def open_count(self) -> int:
        placeholders = ",".join("?" for _ in OPEN_STATES)
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM work_items WHERE state IN ({placeholders})",
                tuple(sorted(OPEN_STATES)),
            ).fetchone()
        return int(row["n"] if row else 0)

    def reconcile_source(
        self,
        source: str,
        seen_work_ids: Iterable[str],
        *,
        reason: str = "source_no_longer_reports_item",
    ) -> int:
        """Retire open derived items that vanished from a successfully-read source.

        This is the anti-ghost invariant for A1.13.4. It only mutates the derived
        completion index. The authoritative source file/SQLite is never changed.
        """
        source = str(source or "")
        seen = {str(x) for x in seen_work_ids if str(x)}
        placeholders = ",".join("?" for _ in OPEN_STATES)
        now = utc_now()
        retired: list[tuple[str, str]] = []
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT work_id,state FROM work_items WHERE source=? AND state IN ({placeholders})",
                (source, *sorted(OPEN_STATES)),
            ).fetchall()
            for row in rows:
                work_id = str(row["work_id"] or "")
                if not work_id or work_id in seen:
                    continue
                retired.append((work_id, str(row["state"] or "")))
            if retired:
                conn.executemany(
                    "UPDATE work_items SET state='obsolete',updated_at=?,terminal_at=? WHERE work_id=?",
                    [(now, now, work_id) for work_id, _ in retired],
                )
        for work_id, old_state in retired:
            self.emit(work_id, "source_reconciled_obsolete", {
                "old_state": old_state, "new_state": "obsolete", "source": source, "reason": reason,
            })
        return len(retired)

    def patch_metadata(
        self,
        work_id: str,
        updates: dict[str, Any],
        *,
        touch_action: bool = False,
        state: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT metadata_json,state FROM work_items WHERE work_id=?",
                (work_id,),
            ).fetchone()
            if row is None:
                raise KeyError(work_id)
            try:
                metadata = json.loads(str(row["metadata_json"] or "{}"))
                if not isinstance(metadata, dict):
                    metadata = {}
            except Exception:
                metadata = {}
            metadata.update(dict(updates or {}))
            next_state = str(state or row["state"] or "discovered")
            conn.execute(
                """UPDATE work_items SET metadata_json=?,state=?,updated_at=?,
                   last_action_at=CASE WHEN ? THEN ? ELSE last_action_at END,
                   terminal_at=CASE WHEN ? IN ('done','obsolete','cancelled')
                     THEN COALESCE(terminal_at,?) ELSE NULL END
                   WHERE work_id=?""",
                (_json(metadata), next_state, now, int(bool(touch_action)), now, next_state, now, work_id),
            )
        if touch_action or state is not None:
            self.emit(work_id, "metadata_patch", {"keys": sorted(updates), "state": next_state})
        return metadata

    def refresh_delegations(self, now_epoch: float | None = None) -> dict[str, int]:
        """Release consumed/expired handoffs without re-selecting them every cycle."""
        now_value = float(now_epoch if now_epoch is not None else time.time())
        rows_to_change: list[tuple[str, str, str]] = []
        with self._connect() as conn:
            rows = conn.execute("SELECT work_id,metadata_json FROM work_items WHERE state='delegated'").fetchall()
        for row in rows:
            work_id = str(row["work_id"] or "")
            try:
                meta = json.loads(str(row["metadata_json"] or "{}"))
                if not isinstance(meta, dict):
                    meta = {}
            except Exception:
                meta = {}
            path_text = str(meta.get("dispatch_path") or "").strip()
            path = Path(path_text) if path_text else None
            try:
                lease_until = float(meta.get("dispatch_lease_until_epoch") or 0.0)
            except Exception:
                lease_until = 0.0
            if path is None or not path.is_file():
                rows_to_change.append((work_id, "verify_only", "handoff_consumed_or_removed"))
            elif lease_until > 0.0 and lease_until <= now_value:
                rows_to_change.append((work_id, "retry", "handoff_lease_expired"))
        consumed = expired = 0
        for work_id, state, reason in rows_to_change:
            self.patch_metadata(
                work_id,
                {"dispatch_status": reason.upper(), "delegation_release_reason": reason},
                touch_action=False,
                state=state,
            )
            if state == "verify_only":
                consumed += 1
            else:
                expired += 1
        return {"delegated_checked": len(rows), "delegated_consumed": consumed, "delegated_expired": expired}

    def rebuild_coordination_index(self) -> dict[str, Any]:
        """Rebuild only the derived A1.13 work index.

        Provider performance and paid-spend learning are intentionally preserved.
        Project evidence, FullCycle SQLite, caches/checkpoints and production sources
        are never touched by this operation.
        """
        with self._connect() as conn:
            before = {str(r["state"]): int(r["n"]) for r in conn.execute(
                "SELECT state,COUNT(*) AS n FROM work_items GROUP BY state"
            ).fetchall()}
            provider_rows = policy_dynamic_value('dyn_48ceaaa7823a88098063f53b', int(conn.execute("SELECT COUNT(*) AS n FROM provider_stats").fetchone()["n"]))
            spend_rows = int(conn.execute("SELECT COUNT(*) AS n FROM spend_ledger").fetchone()["n"])
            conn.execute("DELETE FROM leases")
            conn.execute("DELETE FROM events")
            conn.execute("DELETE FROM work_items")
            conn.execute("DELETE FROM file_index")
        return {
            "status": "PASS",
            "work_counts_before": before,
            "provider_stats_preserved": provider_rows,
            "spend_rows_preserved": spend_rows,
        }

    def next_actionable(self, cooldown_seconds: float = policy_site_value('legacy.novelfinder.services.completion_store_a113.next_actionable.cooldown_seconds.L441', 'site_1c21a6cd377dae01c4211878')) -> dict[str, Any]:
        """Return useful work in lanes instead of starving triage forever.

        Lane 1 keeps concrete executable/failure work first. Lane 2 lets internal
        review/blocked items receive diagnosis once lane 1 is quiet. Lane 3 only
        classifies newly discovered work when no stronger evidence is waiting.
        WAIT_EXTERNAL and RUNNING never consume a normal execution slot.
        """
        cutoff = datetime.fromtimestamp(
            time.time() - max(0.0, float(cooldown_seconds)), timezone.utc
        ).isoformat(timespec="seconds")
        lanes = (
            ("execution", ACTIONABLE),
            ("triage", TRIAGE_ACTIONABLE),
            ("discovery", DISCOVERY_TRIAGE),
        )
        with self._connect() as conn:
            for lane, states in lanes:
                placeholders = ",".join("?" for _ in states)
                row = conn.execute(
                    f"""SELECT * FROM work_items
                        WHERE state IN ({placeholders})
                          AND (last_action_at IS NULL OR last_action_at<=?)
                        ORDER BY priority DESC, updated_at ASC LIMIT 1""",
                    (*sorted(states), cutoff),
                ).fetchone()
                if row is not None:
                    decoded = self._decode(row)
                    decoded["queue_lane"] = lane
                    return decoded
        return {}

    def counts(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute("SELECT state,COUNT(*) AS n FROM work_items GROUP BY state").fetchall()
        return {str(r["state"]): int(r["n"]) for r in rows}

    def acquire_lease(self, work_id: str, owner: str, ttl_seconds: float = 600.0) -> str | None:
        now = time.time()
        lease_id = uuid.uuid4().hex
        with self._connect() as conn:
            conn.execute("DELETE FROM leases WHERE expires_epoch<?", (now,))
            current = conn.execute("SELECT * FROM leases WHERE work_id=?", (work_id,)).fetchone()
            if current is not None:
                return None
            conn.execute(
                "INSERT INTO leases(work_id,lease_id,owner,expires_epoch,acquired_at) VALUES(?,?,?,?,?)",
                (work_id, lease_id, owner, now + max(30.0, float(ttl_seconds)), utc_now()),
            )
        return lease_id

    def release_lease(self, work_id: str, lease_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM leases WHERE work_id=? AND lease_id=?", (work_id, lease_id))

    @contextlib.contextmanager
    def lease(self, work_id: str, owner: str, ttl_seconds: float = 600.0):
        lease_id = self.acquire_lease(work_id, owner, ttl_seconds)
        if not lease_id:
            yield None
            return
        try:
            yield lease_id
        finally:
            self.release_lease(work_id, lease_id)

    def file_changed(self, path: Path) -> tuple[bool, str]:
        try:
            st = path.stat()
        except OSError:
            return False, ""
        key = str(path)
        with self._connect() as conn:
            row = conn.execute("SELECT size,mtime_ns,sha256 FROM file_index WHERE path=?", (key,)).fetchone()
        if row and int(row["size"]) == int(st.st_size) and int(row["mtime_ns"]) == int(st.st_mtime_ns):
            return False, str(row["sha256"] or "")
        digest = ""
        try:
            h = hashlib.sha256()
            with path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            digest = h.hexdigest()
        except OSError:
            pass
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO file_index(path,size,mtime_ns,sha256,status,last_scanned_at) VALUES(?,?,?,?,?,?)
                   ON CONFLICT(path) DO UPDATE SET size=excluded.size,mtime_ns=excluded.mtime_ns,
                   sha256=excluded.sha256,last_scanned_at=excluded.last_scanned_at""",
                (key, int(st.st_size), int(st.st_mtime_ns), digest, "", utc_now()),
            )
        return True, digest

    def provider_result(self, provider_id: str, *, success: bool, latency_ms: float, cost_usd: float, error_hash: str = "") -> None:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO provider_stats(provider_id,calls,successes,failures,total_latency_ms,total_cost_usd,last_error_hash,last_used_at)
                VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(provider_id) DO UPDATE SET
                  calls=calls+1,
                  successes=successes+excluded.successes,
                  failures=failures+excluded.failures,
                  total_latency_ms=total_latency_ms+excluded.total_latency_ms,
                  total_cost_usd=total_cost_usd+excluded.total_cost_usd,
                  last_error_hash=excluded.last_error_hash,
                  last_used_at=excluded.last_used_at
                """,
                (provider_id, 1, int(bool(success)), int(not success), float(latency_ms), float(cost_usd), error_hash, now),
            )

    def provider_stats(self) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM provider_stats").fetchall()
        return {str(r["provider_id"]): dict(r) for r in rows}

    def record_spend(self, work_id: str, provider_id: str, *, estimated: float, actual: float,
                     paid: bool, cost_status: str = "actual") -> None:
        status = cost_status if cost_status in {"actual", "unknown_estimated"} else "actual"
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO spend_ledger(work_id,provider_id,estimated_cost_usd,actual_cost_usd,paid,created_at,cost_status) VALUES(?,?,?,?,?,?,?)",
                (work_id, provider_id, float(estimated), float(actual), int(bool(paid)), utc_now(), status),
            )

    def spend_since(self, seconds: float) -> float:
        cutoff = datetime.fromtimestamp(time.time() - max(0.0, seconds), timezone.utc).isoformat(timespec="seconds")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN actual_cost_usd>0 THEN actual_cost_usd ELSE estimated_cost_usd END),0) AS total FROM spend_ledger WHERE paid=1 AND created_at>=?",
                (cutoff,),
            ).fetchone()
        return float(row["total"] if row else 0.0)

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        try:
            data["metadata"] = json.loads(str(data.pop("metadata_json") or "{}"))
        except Exception:
            data["metadata"] = {}
        data["external_dependency"] = bool(data.get("external_dependency"))
        return data
