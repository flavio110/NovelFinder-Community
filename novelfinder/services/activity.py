"""Runtime activity/progress tracking, persisted to SQLite so a rerun (or a
second browser tab) can see what a long-running stage is currently doing."""
from __future__ import annotations

import functools
import json
import socket
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

ACTIVITY_STORE_REVISION = 3
# Writers from two processes (UI + durable job server) wait up to 5 s for the lock.
ACTIVITY_BUSY_TIMEOUT_MS = 5000



def _serialized(fn):
    """Serialize access to the shared SQLite connection across threads."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)
    return wrapper

class ActivityStore:
    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.database_path), timeout=ACTIVITY_BUSY_TIMEOUT_MS / 1000.0, check_same_thread=False)
        # WAL: the UI store and durable_job_server._sync_runtime_activity (separate
        # connection every ~2 s) write the same file. The rollback journal made a
        # reader block the mirror past its 2 s timeout ("database is locked").
        # WAL persists in the file, so the server side also runs in WAL afterwards.
        try:
            self._conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            pass  # network shares may refuse WAL; keep the rollback journal
        self._conn.execute(f"PRAGMA busy_timeout={int(ACTIVITY_BUSY_TIMEOUT_MS)}")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS activity ("
            "key TEXT PRIMARY KEY, kind TEXT, state TEXT, stage TEXT, message TEXT, "
            "current REAL, total REAL, worker_count INTEGER, metadata TEXT, updated_at REAL)"
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS heartbeat ("
            "run_id TEXT PRIMARY KEY, version TEXT, stage TEXT, process_id INTEGER, updated_at REAL)"
        )
        self._conn.commit()

    @_serialized
    def app_heartbeat(self, run_id: str, version: str = "", stage: str = "", process_id: int = 0) -> None:
        self._conn.execute(
            "INSERT INTO heartbeat (run_id, version, stage, process_id, updated_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(run_id) DO UPDATE SET version=excluded.version, stage=excluded.stage, "
            "process_id=excluded.process_id, updated_at=excluded.updated_at",
            (run_id, version, stage, process_id, time.time()),
        )
        self._conn.commit()

    @_serialized
    def update(
        self,
        key: str,
        *,
        kind: str = "",
        state: str = "",
        stage: str = "",
        message: str = "",
        current: float = 0.0,
        total: float = 0.0,
        worker_count: int = 0,
        metadata: Optional[dict] = None,
        blocker: str = "",
    ) -> None:
        meta = dict(metadata or {})
        if blocker:
            meta["blocker"] = blocker
        self._conn.execute(
            "INSERT INTO activity (key, kind, state, stage, message, current, total, worker_count, metadata, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET kind=excluded.kind, state=excluded.state, stage=excluded.stage, "
            "message=excluded.message, current=excluded.current, total=excluded.total, "
            "worker_count=excluded.worker_count, metadata=excluded.metadata, updated_at=excluded.updated_at",
            (key, kind, state, stage, message, current, total, worker_count, json.dumps(meta), time.time()),
        )
        self._conn.commit()

    @_serialized
    def expire_stale_heavy(self, max_age_seconds: float = 600.0) -> int:
        cutoff = time.time() - max(30.0, float(max_age_seconds))
        cur = self._conn.execute(
            """
            UPDATE activity
            SET state='stale', worker_count=0,
                message=CASE
                    WHEN message='' THEN 'Registro historico sem produtor ativo.'
                    ELSE message || ' - registro historico; produtor original nao atualiza mais.'
                END,
                updated_at=?
            WHERE kind IN ('research_analysis','translation','dubbing','conclusion_retry')
              AND lower(COALESCE(state,'')) IN ('running','waiting','slow','blocked')
              AND updated_at < ?
            """,
            (time.time(), cutoff),
        )
        self._conn.commit()
        return int(cur.rowcount or 0)

    @_serialized
    def snapshot(self, *, include_entries: bool = True) -> dict[str, Any]:
        """Return the current task. Only history views need every previous record."""
        if include_entries:
            cursor = self._conn.execute("SELECT * FROM activity ORDER BY updated_at DESC")
        else:
            # Preserve the same Python selection rules for live tasks. Only the
            # newest durable and ordinary terminal rows can ever win a fallback.
            cursor = self._conn.execute("""
                SELECT * FROM activity
                WHERE lower(state) IN ('running','waiting','slow','blocked')
                   OR rowid = (
                       SELECT rowid FROM activity
                       WHERE key GLOB 'durable:*'
                       AND lower(state) IN ('completed','complete','failed','cancelled','paused')
                       ORDER BY updated_at DESC LIMIT 1
                   )
                   OR rowid = (
                       SELECT rowid FROM activity
                       WHERE lower(state) IN ('completed','complete','failed','cancelled')
                       ORDER BY updated_at DESC LIMIT 1
                   )
                ORDER BY updated_at DESC
            """)
        columns = [item[0] for item in cursor.description]
        entries = []
        now = time.time()
        for row in cursor:
            entry = dict(zip(columns, row))
            try:
                parsed = json.loads(entry["metadata"] or "{}")
                entry["metadata"] = parsed if isinstance(parsed, dict) else {}
            except Exception:
                entry["metadata"] = {}
            entries.append(entry)

        hb = self._conn.execute("SELECT run_id,version,stage,process_id,updated_at FROM heartbeat ORDER BY updated_at DESC LIMIT 1").fetchone()
        heartbeat = {
            "run_id": hb[0], "version": hb[1], "stage": hb[2],
            "process_id": hb[3], "updated_at": hb[4],
        } if hb else {}
        app_age = now - float(heartbeat.get("updated_at") or 0.0) if heartbeat else 1.0e9
        app_alive = bool(heartbeat and app_age < 45.0)
        if not app_alive:
            try:
                with socket.create_connection(("127.0.0.1", 8501), timeout=0.15):
                    app_alive = True
            except OSError:
                pass

        live_states = {"running", "waiting", "slow", "blocked"}
        terminal_states = {"completed", "complete", "failed", "cancelled"}
        # Legacy UI writes describe prerequisites, never a worker or a queued job.
        # Keep them in entries for history. Real blockers and durable waits remain visible.
        def passive_preflight(entry: dict[str, Any]) -> bool:
            return (
                entry.get("kind") == "dubbing"
                and (entry.get("stage"), entry.get("state")) in {
                    ("self_healing_ready", "waiting"), ("dubbing_preflight", "blocked")
                }
                and not entry.get("worker_count")
                and not str(entry.get("key") or "").startswith("durable:")
            )

        live = [e for e in entries if str(e.get("state") or "").casefold() in live_states
                and not passive_preflight(e)]
        chosen = next((e for e in live if e.get("worker_count")
                       and str(e.get("key") or "").startswith("durable:")
                       and e.get("state") in {"running", "slow"}), None)
        if not chosen:
            # A local callback can echo a durable wait with a synthetic worker.
            chosen = next((e for e in live if str(e.get("key") or "").startswith("durable:")
                           and e.get("state") == "waiting" and isinstance(e.get("metadata"), dict)
                           and e["metadata"].get("job_state") == "waiting_resource"), None)
        if not chosen and live:
            chosen = live[0]
        if not chosen:
            durable_states = terminal_states | {"paused"}
            chosen = next((e for e in entries if str(e.get("key") or "").startswith("durable:")
                           and str(e.get("state") or "").casefold() in durable_states), None)
        if not chosen:
            chosen = next((e for e in entries
                           if str(e.get("state") or "").casefold() in terminal_states), None)
        if not include_entries:
            entries = []
        if not chosen:
            return {
                "entries": entries, "at": now, "display_state": "idle",
                "state": "idle", "stage": str(heartbeat.get("stage") or "ui"),
                "message": "NovelFinder aberto e aguardando uma tarefa.",
                "progress": 0.0, "progress_age_seconds": 0.0,
                "worker_count": 0, "app_alive": app_alive,
                "app_stage": str(heartbeat.get("stage") or "ui"), "metadata": {},
            }

        state = str(chosen.get("state") or "").casefold()
        display_state = {
            "completed": "complete", "complete": "complete", "running": "running",
            "waiting": "waiting", "slow": "slow", "blocked": "blocked",
            "failed": "failed", "cancelled": "cancelled", "paused": "paused",
        }.get(state, "idle")
        current = float(chosen.get("current") or 0.0)
        total = float(chosen.get("total") or 0.0)
        progress = max(0.0, min(1.0, current / total)) if total > 0 else 0.0
        updated_at = float(chosen.get("updated_at") or now)
        metadata = dict(chosen.get("metadata") or {})
        return {
            "entries": entries, "at": now, "display_state": display_state, "state": state,
            "stage": str(chosen.get("stage") or chosen.get("kind") or heartbeat.get("stage") or "ui"),
            "message": str(chosen.get("message") or ""), "progress": progress,
            "progress_age_seconds": max(0.0, now - updated_at),
            "worker_count": int(chosen.get("worker_count") or 0), "app_alive": app_alive,
            "app_stage": str(heartbeat.get("stage") or "ui"), "metadata": metadata,
            "blocker": str(metadata.get("blocker") or ""), "error": str(metadata.get("error") or ""),
            "selected_key": str(chosen.get("key") or ""),
        }



def mount_live_activity_fragment(st, render, *, interval_seconds: float = 3.0):
    """Mount render() in its own Streamlit fragment/container.

    The fragment owns its layout destination: it never writes into a
    legacy st.empty() slot created by synchronous callsites, so fragment
    reruns cannot blank or duplicate the panel.
    """
    fragment = getattr(st, "fragment", None)
    if fragment is None:
        render()
        return render

    @fragment(run_every=float(interval_seconds))
    def _live_activity_fragment():
        render()

    _live_activity_fragment()
    return _live_activity_fragment


class ActivityTracker:
    def __init__(self, store: ActivityStore, stage_name: str, worker_count: int = 1) -> None:
        self.store = store
        self.stage_name = stage_name
        self.worker_count = worker_count
        self.key = f"{stage_name}-{int(time.time() * 1000)}"

    def start(self, message: str, stage: str = "") -> None:
        self.store.update(self.key, kind=self.stage_name, state="running", stage=stage or self.stage_name,
                           message=message, current=0.0, total=1.0, worker_count=self.worker_count)

    def progress(self, message: str, value: float, stage: str = "", state: str = "running") -> None:
        self.store.update(self.key, kind=self.stage_name, state=state, stage=stage or self.stage_name,
                           message=message, current=float(value), total=1.0, worker_count=self.worker_count)

    def complete(self, message: str) -> None:
        self.store.update(self.key, kind=self.stage_name, state="completed", stage=self.stage_name,
                           message=message, current=1.0, total=1.0, worker_count=0)

    def fail(self, exc: BaseException, message: str) -> None:
        self.store.update(self.key, kind=self.stage_name, state="failed", stage=self.stage_name,
                           message=f"{message} ({exc})", current=0.0, total=1.0, worker_count=0)
