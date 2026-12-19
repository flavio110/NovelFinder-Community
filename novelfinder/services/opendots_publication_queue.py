"""Durable admission queue for the OpenDots publication bridge.

This queue does not grant upload authorization. Every claimed job must pass
the official publication preflight again immediately before a real upload.
Uncertain outcomes are never retried without external reconciliation.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Any


class QueueConflict(RuntimeError):
    pass


class PublicationQueue:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        self.db.execute("PRAGMA busy_timeout=10000")
        self.db.execute("""CREATE TABLE IF NOT EXISTS requests (
            id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL UNIQUE,
            payload TEXT NOT NULL, status TEXT NOT NULL,
            updated REAL NOT NULL, result TEXT NOT NULL DEFAULT '')""")

    def close(self):
        self.db.close()

    def submit(self, request_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not request_id or not isinstance(payload, dict):
            raise ValueError("REQUEST_INVALID")
        packed = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                            separators=(",", ":"), allow_nan=False)
        fingerprint = hashlib.sha256(packed.encode("utf-8")).hexdigest()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            existing = self.db.execute(
                "SELECT fingerprint,status FROM requests WHERE id=?", (request_id,)
            ).fetchone()
            if existing:
                if existing[0] != fingerprint:
                    raise QueueConflict("REQUEST_ID_REUSED_WITH_DIFFERENT_CONTENT")
                result = {"id": request_id, "status": existing[1], "duplicate": True}
            else:
                same = self.db.execute(
                    "SELECT id,status FROM requests WHERE fingerprint=?", (fingerprint,)
                ).fetchone()
                if same:
                    result = {"id": same[0], "status": same[1], "duplicate": True}
                else:
                    self.db.execute(
                        "INSERT INTO requests (id,fingerprint,payload,status,updated) VALUES (?,?,?,?,?)",
                        (request_id, fingerprint, packed, "pending", time.time())
                    )
                    result = {"id": request_id, "status": "pending", "duplicate": False}
            self.db.execute("COMMIT")
            return result
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def claim(self, request_id: str) -> dict[str, Any] | None:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute(
                "SELECT payload,status FROM requests WHERE id=?", (request_id,)
            ).fetchone()
            if not row or row[1] != "pending":
                self.db.execute("COMMIT")
                return None
            self.db.execute(
                "UPDATE requests SET status='in_flight',updated=? WHERE id=?",
                (time.time(), request_id)
            )
            self.db.execute("COMMIT")
            return json.loads(row[0])
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def settle(self, request_id: str, status: str, result: dict | None = None):
        if status not in {"completed", "blocked", "uncertain"}:
            raise ValueError("INVALID_TERMINAL_STATE")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute(
                "SELECT status FROM requests WHERE id=?", (request_id,)
            ).fetchone()
            if not row or row[0] != "in_flight":
                raise QueueConflict("REQUEST_NOT_IN_FLIGHT")
            self.db.execute(
                "UPDATE requests SET status=?,result=?,updated=? WHERE id=?",
                (status, json.dumps(result or {}, ensure_ascii=False), time.time(), request_id)
            )
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def status(self, request_id: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT status,result FROM requests WHERE id=?", (request_id,)
        ).fetchone()
        return {"status": row[0], "result": json.loads(row[1] or "{}")} if row else None

    def interrupted(self) -> list[str]:
        # A crashed in-flight attempt might already exist on YouTube.
        return [row[0] for row in self.db.execute(
            "SELECT id FROM requests WHERE status='in_flight' ORDER BY updated"
        )]

def enqueue_opendots_event(queue: PublicationQueue, event: dict[str, Any]) -> dict[str, Any]:
    """Receive a local OpenDots event; it never authorizes or triggers upload."""
    if not isinstance(event, dict):
        raise ValueError("EVENT_INVALID")
    if event.get("type") != "input.publication_requested":
        raise ValueError("EVENT_TYPE_NOT_ALLOWED")
    if event.get("source") != "local" or event.get("target_id") != "project":
        raise ValueError("EVENT_ORIGIN_NOT_ALLOWED")
    request_id = event.get("id")
    payload = event.get("payload")
    if not isinstance(request_id, str) or not isinstance(payload, dict):
        raise ValueError("EVENT_CONTENT_INVALID")
    if any(k in payload for k in ("credentials", "token", "secret", "machine_accepted", "automatic_quality_accepted", "automatic_dubbing_authorized", "rights_confirmed", "rights_evidence", "oauth", "account", "public_confirmation", "live", "execute")):
        raise ValueError("EVENT_CONTAINS_SECRETS")
    return queue.submit(request_id, payload)
