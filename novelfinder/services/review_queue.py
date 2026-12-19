"""Local human-in-the-loop review queue (e.g. adult-content approvals).

Real SQLite-backed storage; no network, no AI. Items are added by whatever
flow needs a human decision before proceeding and are read back here so the
UI can render pending items and record the user's approve/reject decision.
"""
from __future__ import annotations

import functools
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional



def _serialized(fn):
    """Serialize access to the shared SQLite connection across threads."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)
    return wrapper

class ReviewQueueStore:
    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.database_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS review_queue ("
            "item_id TEXT PRIMARY KEY, status TEXT, payload_json TEXT, "
            "decision_note TEXT, created_at REAL, decided_at REAL)"
        )
        self._conn.commit()

    @_serialized
    def add(self, item: dict[str, Any], status: str = "pending") -> str:
        item_id = str(item.get("item_id") or uuid.uuid4().hex)
        payload = dict(item)
        payload["item_id"] = item_id
        self._conn.execute(
            "INSERT INTO review_queue (item_id, status, payload_json, decision_note, created_at, decided_at) "
            "VALUES (?,?,?,?,?,NULL) "
            "ON CONFLICT(item_id) DO UPDATE SET status=excluded.status, payload_json=excluded.payload_json",
            (item_id, status, json.dumps(payload, default=str), "", time.time()),
        )
        self._conn.commit()
        return item_id

    @_serialized
    def enqueue(
        self,
        *,
        category: str,
        reference: str,
        title: str,
        summary: str,
        reason: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        item = {
            "category": category,
            "reference": reference,
            "title": title,
            "summary": summary,
            "reason": reason,
            "payload": dict(payload or {}),
        }
        item_id = self.add(item)
        return self.get(item_id) or {**item, "item_id": item_id, "status": "pending"}

    @_serialized
    def list(self, status: str = "pending", limit: int = 50) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT payload_json FROM review_queue WHERE status=? ORDER BY created_at ASC LIMIT ?",
            (status, limit),
        ).fetchall()
        items = []
        for row in rows:
            try:
                items.append(json.loads(row["payload_json"] or "{}"))
            except Exception:
                continue
        return items

    @_serialized
    def get(self, item_id: str) -> Optional[dict[str, Any]]:
        row = self._conn.execute(
            "SELECT item_id, status, payload_json, decision_note, created_at, decided_at "
            "FROM review_queue WHERE item_id=?",
            (item_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            item = json.loads(row["payload_json"] or "{}")
        except Exception:
            return None
        if not isinstance(item, dict):
            return None
        item.update(
            {
                "item_id": row["item_id"],
                "status": row["status"],
                "decision_note": row["decision_note"] or "",
                "created_at": row["created_at"],
                "decided_at": row["decided_at"],
            }
        )
        return item

    @_serialized
    def status(self, item_id: str) -> Optional[str]:
        """The item's current decision state ("pending", "approved",
        "rejected", ...), or None when no such item exists."""
        row = self._conn.execute("SELECT status FROM review_queue WHERE item_id=?", (item_id,)).fetchone()
        return str(row["status"]) if row is not None else None

    @_serialized
    def decide(self, item_id: str, decision: str, note: str = "") -> None:
        self._conn.execute(
            "UPDATE review_queue SET status=?, decision_note=?, decided_at=? WHERE item_id=?",
            (decision, note, time.time(), item_id),
        )
        self._conn.commit()
