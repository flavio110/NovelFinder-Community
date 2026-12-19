from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import json
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import time
from typing import Any


OBSERVABILITY_VERSION = "1.0.0-hf2.2"


class ObservabilityStore:
    """Durable, local and low-cost event ledger.

    It stores compact state changes only. It never records credentials, media,
    model prompts or full translated text.
    """

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS runtime_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at REAL NOT NULL,
                    component TEXT NOT NULL,
                    event TEXT NOT NULL,
                    status TEXT NOT NULL,
                    duration_seconds REAL,
                    details_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_runtime_events_component_time "
                "ON runtime_events(component, created_at DESC)"
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA busy_timeout=15000")
        return connection

    @contextmanager
    def _connection(self):
        """Commit and close SQLite deterministically, including on Windows."""

        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _safe_details(details: dict[str, Any] | None) -> str:
        redacted: dict[str, Any] = {}
        for key, value in (details or {}).items():
            lowered = str(key).casefold()
            if any(marker in lowered for marker in ("token", "secret", "password", "cookie", "api_key")):
                redacted[str(key)] = "[REDACTED]"
            else:
                redacted[str(key)] = value
        try:
            return json.dumps(redacted, ensure_ascii=False, default=str)[:16000]
        except (TypeError, ValueError):
            return "{}"

    def record(
        self,
        component: str,
        event: str,
        *,
        status: str = "ok",
        duration_seconds: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> int:
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO runtime_events (
                    created_at, component, event, status,
                    duration_seconds, details_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    time.time(),
                    str(component or "unknown")[:160],
                    str(event or "event")[:160],
                    str(status or "ok")[:64],
                    None if duration_seconds is None else max(0.0, float(duration_seconds)),
                    self._safe_details(details),
                ),
            )
            return int(cursor.lastrowid or 0)

    def snapshot(self, *, limit: int = 1) -> dict[str, Any]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT created_at, component, event, status,
                       duration_seconds, details_json
                FROM runtime_events ORDER BY id DESC LIMIT ?
                """,
                (max(1, min(1000, int(limit))),),
            ).fetchall()
        events: list[dict[str, Any]] = []
        for row in rows:
            try:
                details = json.loads(str(row["details_json"] or "{}"))
            except ValueError:
                details = {}
            events.append(
                {
                    "created_at": float(row["created_at"]),
                    "component": str(row["component"]),
                    "event": str(row["event"]),
                    "status": str(row["status"]),
                    "duration_seconds": row["duration_seconds"],
                    "details": details,
                }
            )
        return {
            "version": OBSERVABILITY_VERSION,
            "database": str(self.path),
            "events": events,
            "errors": sum(1 for event in events if event["status"] in {"error", "failed"}),
        }


def record_event(
    path: Path | str,
    component: str,
    event: str,
    **kwargs: Any,
) -> int:
    return ObservabilityStore(path).record(component, event, **kwargs)
