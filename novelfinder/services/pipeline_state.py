"""Per-video pipeline stage tracking, persisted to SQLite so a rerun sees
where each stage (visual_scene_analysis/translation/dubbing/...) left off.

Same real, tested pattern as ActivityStore/ReviewQueueStore: one small table,
plain dict payloads serialized as JSON, no schema enforced on stage names or
details since callers already vary widely in what they record.
"""
from __future__ import annotations

import functools
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any



def _serialized(fn):
    """Serialize access to the shared SQLite connection across threads."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)
    return wrapper

class PipelineStateStore:
    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.database_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS pipeline_stages ("
            "stage TEXT PRIMARY KEY, status TEXT, details_json TEXT, error TEXT, "
            "started_at REAL, updated_at REAL)"
        )
        self._conn.commit()

    @_serialized
    def start(self, stage: str, details: dict[str, Any] | None = None) -> None:
        now = time.time()
        self._conn.execute(
            "INSERT INTO pipeline_stages (stage, status, details_json, error, started_at, updated_at) "
            "VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(stage) DO UPDATE SET status=excluded.status, details_json=excluded.details_json, "
            "error='', started_at=excluded.started_at, updated_at=excluded.updated_at",
            (stage, "running", json.dumps(details or {}, default=str), "", now, now),
        )
        self._conn.commit()

    @_serialized
    def complete(self, stage: str, details: dict[str, Any] | None = None) -> None:
        now = time.time()
        if isinstance(details, dict) and str(details.get("status", "")).casefold() == "paused":
            with self._conn:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT details_json FROM pipeline_stages WHERE stage=?", (stage,)
                ).fetchone()
                try:
                    previous = json.loads(row["details_json"] or "{}") if row else {}
                except (ValueError, TypeError):
                    previous = {}
                merged = {**(previous if isinstance(previous, dict) else {}), **details}
                self._conn.execute(
                    "INSERT INTO pipeline_stages (stage,status,details_json,error,started_at,updated_at) "
                    "VALUES (?,?,?,?,?,?) ON CONFLICT(stage) DO UPDATE SET status=excluded.status, "
                    "details_json=excluded.details_json,updated_at=excluded.updated_at",
                    (stage, "blocked", json.dumps(merged, default=str), "", now, now),
                )
            return
        self._conn.execute(
            "INSERT INTO pipeline_stages (stage, status, details_json, error, started_at, updated_at) "
            "VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(stage) DO UPDATE SET status=excluded.status, details_json=excluded.details_json, "
            "error='', updated_at=excluded.updated_at",
            (stage, "complete", json.dumps(details or {}, default=str), "", now, now),
        )
        self._conn.commit()

    @_serialized
    def fail(
        self,
        stage: str,
        error: BaseException | str,
        details: dict[str, Any] | None = None,
    ) -> None:
        now = time.time()
        row = self._conn.execute(
            "SELECT details_json FROM pipeline_stages WHERE stage=?", (stage,)
        ).fetchone()
        try:
            stored_details = json.loads(row["details_json"] or "{}") if row else {}
        except (TypeError, ValueError):
            stored_details = {}
        if not isinstance(stored_details, dict):
            stored_details = {}
        stored_details.update(details or {})
        self._conn.execute(
            "INSERT INTO pipeline_stages (stage, status, details_json, error, started_at, updated_at) "
            "VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(stage) DO UPDATE SET status=excluded.status, details_json=excluded.details_json, "
            "error=excluded.error, "
            "updated_at=excluded.updated_at",
            (stage, "failed", json.dumps(stored_details, default=str), str(error), now, now),
        )
        self._conn.commit()

    @_serialized
    def recover_stale_running(self, stale_after_seconds: float) -> list[str]:
        now = time.time()
        threshold = max(0.0, float(stale_after_seconds))
        cutoff = now - threshold
        rows = self._conn.execute(
            "SELECT stage, details_json FROM pipeline_stages "
            "WHERE status='running' AND updated_at<=? ORDER BY updated_at, stage",
            (cutoff,),
        ).fetchall()
        recovered: list[str] = []
        for row in rows:
            try:
                details = json.loads(row["details_json"] or "{}")
            except (TypeError, ValueError):
                details = {}
            if not isinstance(details, dict):
                details = {}
            details["stale_recovered_at"] = now
            details["stale_after_seconds"] = threshold
            cursor = self._conn.execute(
                "UPDATE pipeline_stages SET status='failed', details_json=?, error=?, updated_at=? "
                "WHERE stage=? AND status='running' AND updated_at<=?",
                (
                    json.dumps(details, default=str),
                    f"running stage stale after {threshold:g} seconds",
                    now,
                    row["stage"],
                    cutoff,
                ),
            )
            if cursor.rowcount:
                recovered.append(str(row["stage"]))
        self._conn.commit()
        return recovered

    @_serialized
    def summary(self) -> dict[str, Any]:
        rows = self._conn.execute("SELECT * FROM pipeline_stages ORDER BY started_at ASC").fetchall()
        stages: dict[str, Any] = {}
        for row in rows:
            try:
                details = json.loads(row["details_json"] or "{}")
            except Exception:
                details = {}
            stages[row["stage"]] = {
                "status": row["status"],
                "details": details,
                "error": row["error"] or "",
                "started_at": row["started_at"],
                "updated_at": row["updated_at"],
            }
        return {"stages": stages, "generated_at": time.time()}
