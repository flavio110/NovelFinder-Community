"""Fail-closed decision used by the native UI recovery path.

The supervisor may restart an unresponsive UI only when no recent productive
task nor a dubbing single-flight lease exists.  It never resumes a paused job.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any


TERMINAL = {"complete", "completed", "failed", "blocked", "cancelled", "stale"}


def _recent_activity(database: Path, now: float) -> list[dict[str, Any]]:
    if not database.is_file():
        return []
    try:
        uri = "file:" + database.resolve().as_posix() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=0.5) as connection:
            tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "activity" in tables:
                has_worker_count = True
                rows = connection.execute(
                    "SELECT key,kind,state,stage,worker_count,updated_at FROM activity "
                    "ORDER BY updated_at DESC LIMIT 20"
                ).fetchall()
            elif "runtime_activity" in tables:
                has_worker_count = False
                rows = connection.execute(
                    "SELECT task_id,kind,state,stage,NULL,heartbeat_at FROM runtime_activity "
                    "ORDER BY heartbeat_at DESC LIMIT 20"
                ).fetchall()
            else:
                return [{"reason": "ACTIVITY_TABLE_MISSING"}]
    except sqlite3.Error:
        # An unreadable live database is not proof that it is safe to restart.
        return [{"reason": "ACTIVITY_DATABASE_UNREADABLE"}]
    return [
        {"task_id": str(row[0]), "kind": str(row[1]), "state": str(row[2]), "stage": str(row[3]), "age_seconds": round(max(0.0, now - float(row[5] or 0.0)), 2)}
        for row in rows
        if str(row[2] or "") not in TERMINAL
        and now - float(row[5] or 0.0) < 120.0
        # Only this known UI-only readiness notice is not productive activity:
        # the UI writes it on every rerun with zero workers. Other waiting
        # states, unknown schemas and real workers remain restart blockers.
        and not (
            has_worker_count
            and str(row[1] or "").casefold() == "dubbing"
            and str(row[2] or "").casefold() == "waiting"
            and str(row[3] or "").casefold() == "self_healing_ready"
            and int(row[4] or 0) == 0
        )
    ]


def recovery_decision(root: Path | str) -> dict[str, Any]:
    root = Path(root)
    now = time.time()
    active_locks: list[Path] = []
    stale_locks: list[Path] = []
    for lock in (root / "data" / "analyses").glob("**/.novelfinder_dubbing_singleflight.json"):
        try:
            row = json.loads(lock.read_text(encoding="utf-8-sig"))
            heartbeat_age = now - float(row.get("heartbeat_at") or 0.0)
            pid = int(row.get("pid") or 0)
            os.kill(pid, 0)
            alive = True
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            alive = False
            heartbeat_age = float("inf")
        if alive and heartbeat_age < 120.0:
            active_locks.append(lock)
        else:
            # Old locks are evidence to preserve for diagnostics, not a lease.
            stale_locks.append(lock)
    activity = _recent_activity(root / "data" / "runtime_activity.sqlite", now)
    reasons: list[str] = []
    if active_locks:
        reasons.append("DUBBING_SINGLEFLIGHT_ACTIVE")
    if activity:
        reasons.append("PRODUCTIVE_ACTIVITY_ACTIVE")
    return {
        "safe_to_restart_interface": not reasons,
        "reasons": reasons,
        "active_activity": activity,
        "dubbing_lock_count": len(active_locks),
        "stale_dubbing_lock_count": len(stale_locks),
        "checked_at_epoch": now,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    args = parser.parse_args()
    print(json.dumps(recovery_decision(args.root), ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()

