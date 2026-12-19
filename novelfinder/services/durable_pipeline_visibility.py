"""Read-only visibility for durable pipeline jobs waiting for a worker.

No job submission, database creation, or worker/process mutation.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any


def pipeline_wait_details(root: Path, job_id: str, *, now: float | None = None) -> dict[str, Any]:
    database = Path(root) / "data" / "job_server" / "jobs.sqlite"
    if not database.is_file() or not str(job_id).strip():
        return {"state": "unknown", "reason": "job_not_found"}
    stamp = time.time() if now is None else float(now)
    db_uri = f"file:{database.resolve().as_posix()}?mode=ro"
    connection = sqlite3.connect(db_uri, uri=True, timeout=2.0)
    connection.row_factory = sqlite3.Row
    try:
        job = connection.execute(
            "SELECT job_id, kind, state, progress, created_at, started_at, heartbeat_at "
            "FROM jobs WHERE job_id=?", (str(job_id),)
        ).fetchone()
        if job is None or str(job["kind"]) != "pipeline":
            return {"state": "unknown", "reason": "job_not_found"}
        state = str(job["state"])
        result: dict[str, Any] = {
            "state": state,
            "job_id": str(job["job_id"]),
            "progress": max(0.0, min(1.0, float(job["progress"] or 0))),
            "wait_seconds": max(0, round(stamp - float(job["created_at"] or stamp))),
            "queue_position": None,
            "download_started": state != "queued",
            "reason": state,
            "blocking_job": None,
        }
        if state != "queued":
            return result
        ahead = connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE state='queued' "
            "AND (created_at < ? OR (created_at=? AND job_id < ?))",
            (job["created_at"], job["created_at"], job["job_id"]),
        ).fetchone()[0]
        result["queue_position"] = int(ahead) + 1
        active = connection.execute(
            "SELECT job_id,kind,progress,heartbeat_at FROM jobs "
            "WHERE state='running' ORDER BY started_at ASC LIMIT 1"
        ).fetchone()
        if active is None:
            result["reason"] = "queued_ahead" if ahead else "awaiting_worker"
        else:
            freshness = (
                max(0.0, stamp - float(active["heartbeat_at"]))
                if active["heartbeat_at"] is not None else None
            )
            result["blocking_job"] = {
                "job_id": str(active["job_id"]),
                "kind": str(active["kind"]),
                "progress": max(0.0, min(1.0, float(active["progress"] or 0))),
                "heartbeat_age_seconds": round(freshness, 1) if freshness is not None else None,
            }
            result["reason"] = (
                "worker_heartbeat_stale" if freshness is None or freshness > 30
                else "worker_busy"
            )
        return result
    finally:
        connection.close()
