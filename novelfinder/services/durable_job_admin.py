"""Bounded administrative pages; never open job payloads or mutate the queue.

Optional typed cycle/substitution declarations are read only from native
columns. Legacy rows stay unrecorded; age, state and equal kinds imply no relation.
Each page has its own read transaction. A cursor is an ordering boundary, not
a cross-page snapshot or an authorization/ownership token.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Sequence

from novelfinder.core.db.connection import ConnectionOptions, open_connection
from novelfinder.services.durable_job_lineage import CYCLE_ID_PATTERN, LINEAGE_VERSION

VERSION = "durable-jobs-admin-v2"
DEFAULT_LIMIT = 50
MAX_LIMIT = 100
MAX_RESPONSE_BYTES = 128 * 1024
QUERY_SECONDS = 1.0
MAX_SCHEMA_COLUMNS = 128
STATES = ("queued", "running", "paused", "waiting_resource", "complete", "failed", "cancelled")
FILTER_STATES = (*STATES, "other")
ID = re.compile(r"[a-z][a-z0-9_]{0,47}-[0-9]{10,16}-[0-9a-f]{10}\Z")
KIND = re.compile(r"[a-z][a-z0-9_]{0,47}\Z")
REQUIRED = ("job_id", "kind", "state", "created_at", "updated_at")
INTEGER_FIELDS = ("attempt_version", "worker_pid")
TIMESTAMP_FIELDS = (
    "created_at", "started_at", "updated_at", "heartbeat_at", "finished_at",
    "pause_requested_at", "pause_acknowledged_at",
)
LINEAGE_COLUMNS = ("lineage_version", "full_cycle_run_id", "supersedes_job_id")
PUBLIC_COLUMNS = frozenset((*REQUIRED, *INTEGER_FIELDS, *TIMESTAMP_FIELDS, *LINEAGE_COLUMNS))


class JobsAdminError(ValueError):
    """Only fixed administrative codes may cross this boundary."""


def _fail(code: str) -> None:
    raise JobsAdminError(code)


def _filters(states: Sequence[str] | None, kind: str | None) -> tuple[tuple[str, ...], str | None]:
    if states is None:
        selected = ()
    elif not isinstance(states, (tuple, list)) or len(states) > len(FILTER_STATES):
        _fail("ADMIN_INVALID_STATE_FILTER")
    else:
        if any(type(state) is not str or state not in FILTER_STATES for state in states):
            _fail("ADMIN_INVALID_STATE_FILTER")
        selected = tuple(sorted(set(states)))
    if kind is not None and (type(kind) is not str or not KIND.fullmatch(kind)):
        _fail("ADMIN_INVALID_KIND_FILTER")
    return selected, kind


def _scope_hash(states: tuple[str, ...], kind: str | None) -> str:
    raw = json.dumps({"states": states, "kind": kind}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def _cursor_after(cursor: dict[str, str] | None, scope: str) -> str | None:
    if cursor is None:
        return None
    if type(cursor) is not dict or set(cursor) != {"version", "after_job_id", "filter_sha256"}:
        _fail("ADMIN_INVALID_CURSOR")
    if cursor.get("version") != VERSION or cursor.get("filter_sha256") != scope:
        _fail("ADMIN_CURSOR_SCOPE_MISMATCH")
    after = cursor.get("after_job_id")
    if type(after) is not str or not ID.fullmatch(after):
        _fail("ADMIN_INVALID_CURSOR")
    return after


def _authorizer(action: int, first: str | None, second: str | None,
                database: str | None, source: str | None) -> int:
    # Views/triggers and attached databases are outside this fixed projection.
    if source is not None or database not in (None, "main"):
        return sqlite3.SQLITE_DENY
    allowed = (
        action == sqlite3.SQLITE_SELECT
        or (action == sqlite3.SQLITE_READ and first == "jobs" and second in PUBLIC_COLUMNS)
        or (action == sqlite3.SQLITE_PRAGMA and first == "table_info" and second == "jobs")
        or (action == sqlite3.SQLITE_TRANSACTION and first in ("BEGIN", "ROLLBACK"))
    )
    return sqlite3.SQLITE_OK if allowed else sqlite3.SQLITE_DENY


def _database(root: str | Path) -> Path | None:
    try:
        path = Path(root).absolute() / "data" / "job_server" / "jobs.sqlite"
        # The existing native factory builds a file: URI from the path.
        # Reject URI metacharacters rather than changing that shared factory.
        if any(character in str(path) for character in ("?", "#", "%", "\x00")):
            _fail("ADMIN_INVALID_ROOT")
        if not path.is_file():
            return None
        resolved = path.resolve(strict=True)
        if os.path.normcase(str(resolved)) != os.path.normcase(str(path)):
            _fail("ADMIN_PATH_ALIAS_REJECTED")
        return path
    except JobsAdminError:
        raise
    except (OSError, ValueError, TypeError):
        _fail("ADMIN_SOURCE_UNAVAILABLE")


def _timestamp(value: Any, *, required: bool = False) -> str | None:
    if value is None or (not required and value == 0):
        if required:
            _fail("ADMIN_INVALID_METADATA")
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        _fail("ADMIN_INVALID_METADATA")
    try:
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        _fail("ADMIN_INVALID_METADATA")


def _typed_links(row: sqlite3.Row, columns: set[str]) -> tuple[str, dict[str, Any]]:
    if not set(LINEAGE_COLUMNS).issubset(columns):
        return "schema_unavailable", {}
    version = row["lineage_version"]
    cycle, predecessor = row["full_cycle_run_id"], row["supersedes_job_id"]
    if type(version) is not int or version not in (0, LINEAGE_VERSION):
        _fail("ADMIN_INVALID_METADATA")
    if version == 0:
        if cycle is not None or predecessor is not None:
            _fail("ADMIN_INVALID_METADATA")
        return "not_recorded", {}
    if cycle is not None and (type(cycle) is not str or not CYCLE_ID_PATTERN.fullmatch(cycle)):
        _fail("ADMIN_INVALID_METADATA")
    if predecessor is not None and (
            type(predecessor) is not str or not ID.fullmatch(predecessor)
            or predecessor == row["job_id"] or not predecessor.startswith(row["kind"] + "-")):
        _fail("ADMIN_INVALID_METADATA")
    return "recorded", {"version": LINEAGE_VERSION, "full_cycle_run_id": cycle,
                        "supersedes_job_id": predecessor}


def _record(row: sqlite3.Row, columns: set[str]) -> dict[str, Any]:
    job_id, kind, state = row["job_id"], row["kind"], row["state"]
    if type(job_id) is not str or not ID.fullmatch(job_id):
        _fail("ADMIN_INVALID_METADATA")
    if type(kind) is not str or not KIND.fullmatch(kind):
        _fail("ADMIN_INVALID_METADATA")
    state = state if type(state) is str and state in STATES else "other"
    record: dict[str, Any] = {"job_id": job_id, "kind": kind, "state": state}
    for field in INTEGER_FIELDS:
        value = row[field] if field in columns else None
        if value is not None and (type(value) is not int or value < 0 or value > 2**32 - 1):
            _fail("ADMIN_INVALID_METADATA")
        record[field] = value
    stamps = {
        field: _timestamp(row[field] if field in columns else None, required=field in ("created_at", "updated_at"))
        for field in TIMESTAMP_FIELDS
    }
    acknowledged = bool(stamps["pause_acknowledged_at"]) if "pause_acknowledged_at" in columns else None
    category = {
        "complete": "terminal_complete", "failed": "terminal_failed",
        "cancelled": "terminal_cancelled", "queued": "active_or_waiting",
        "running": "active_or_waiting", "waiting_resource": "active_or_waiting",
        "other": "state_unknown",
    }.get(state)
    if state == "paused":
        category = ("paused_acknowledgement_unknown" if acknowledged is None else
                    "paused_acknowledged" if acknowledged else "paused_unacknowledged")
    links_status, links = _typed_links(row, columns)
    record.update(timestamps_utc=stamps, pause_acknowledged=acknowledged,
                  administrative_category=category, typed_links_status=links_status, typed_links=links)
    return record


def list_jobs_admin(root: str | Path, *, states: Sequence[str] | None = None,
                    kind: str | None = None, limit: int = DEFAULT_LIMIT,
                    cursor: dict[str, str] | None = None) -> dict[str, Any]:
    """Return one bounded page from the fixed native queue, with no side effects.

    Reuse next_cursor unchanged with the same filters. job_id is the immutable
    native primary key; ordering is explicitly BINARY. Concurrent changes to
    states/filters can affect subsequent pages; this is not a frozen export.
    Neither terminal state nor age determines whether the work is resolved.
    """
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        _fail("ADMIN_INVALID_LIMIT")
    selected, kind = _filters(states, kind)
    scope = _scope_hash(selected, kind)
    after = _cursor_after(cursor, scope)
    path = _database(root)
    document: dict[str, Any] = {
        "version": VERSION, "observed_utc": datetime.now(timezone.utc).isoformat(),
        "read_only": True, "status": "ok", "filters": {"states": list(selected), "kind": kind},
        "limit": limit, "order": "job_id_binary_ascending", "items": [], "returned": 0,
        "next_cursor": None, "has_more": False,
        "consistency": "one_read_transaction_per_page_not_cross_page_snapshot",
        "typed_links_status": "unavailable_in_reviewed_native_jobs_schema",
        "reason_codes_status": "unavailable_in_reviewed_native_jobs_schema",
        "work_resolution": "not_assessed", "supersession": "not_inferred",
        "ownership": "not_verified", "missing_optional_metadata": [],
    }
    if path is None:
        document.update(status="unavailable", code="ADMIN_JOB_DB_MISSING")
        return document
    connection = None
    deadline = time.monotonic() + QUERY_SECONDS
    try:
        connection = open_connection(path, readonly=True,
                                     options=ConnectionOptions(busy_timeout_ms=1000, foreign_keys=False, wal=False))
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.set_authorizer(_authorizer)
        connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        connection.execute("BEGIN")
        schema = connection.execute('PRAGMA main.table_info("jobs")').fetchmany(MAX_SCHEMA_COLUMNS + 1)
        if not schema or len(schema) > MAX_SCHEMA_COLUMNS:
            _fail("ADMIN_SCHEMA_UNSUPPORTED")
        columns = {row["name"] for row in schema}
        if not set(REQUIRED).issubset(columns):
            _fail("ADMIN_SCHEMA_UNSUPPORTED")
        present_links = set(LINEAGE_COLUMNS) & columns
        if present_links and present_links != set(LINEAGE_COLUMNS):
            _fail("ADMIN_SCHEMA_UNSUPPORTED")
        if present_links:
            document["typed_links_status"] = "available_typed_columns"
        keys = [row for row in schema if row["pk"] > 0]
        if len(keys) != 1 or keys[0]["name"] != "job_id" or str(keys[0]["type"]).upper() != "TEXT":
            _fail("ADMIN_SCHEMA_UNSUPPORTED")
        chosen = [field for field in ("job_id", "kind", "state", *INTEGER_FIELDS, *TIMESTAMP_FIELDS, *LINEAGE_COLUMNS) if field in columns]
        clauses, params = [], []
        if after is not None:
            clauses.append('"job_id" COLLATE BINARY > ?')
            params.append(after)
        if selected:
            regular = [state for state in selected if state != "other"]
            parts = []
            if regular:
                parts.append('"state" IN (' + ",".join("?" for _ in regular) + ")")
                params.extend(regular)
            if "other" in selected:
                parts.append('("state" IS NULL OR "state" NOT IN (' + ",".join("?" for _ in STATES) + "))")
                params.extend(STATES)
            clauses.append("(" + " OR ".join(parts) + ")")
        if kind is not None:
            clauses.append('"kind" = ?')
            params.append(kind)
        sql = "SELECT " + ",".join('"' + field + '"' for field in chosen) + ' FROM main."jobs"'
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += ' ORDER BY "job_id" COLLATE BINARY ASC LIMIT ?'
        params.append(limit + 1)
        rows = connection.execute(sql, params).fetchall()
        if time.monotonic() > deadline:
            _fail("ADMIN_QUERY_DEADLINE")
        items = [_record(row, columns) for row in rows[:limit]]
        more = len(rows) > limit
        next_cursor = {"version": VERSION, "after_job_id": items[-1]["job_id"], "filter_sha256": scope} if more else None
        document.update(items=items, returned=len(items), has_more=more, next_cursor=next_cursor,
                        missing_optional_metadata=sorted(PUBLIC_COLUMNS - columns))
        if len(json.dumps(document, ensure_ascii=True, separators=(",", ":")).encode("ascii")) > MAX_RESPONSE_BYTES:
            _fail("ADMIN_RESPONSE_LIMIT")
        return document
    except JobsAdminError:
        raise
    except sqlite3.Error:
        _fail("ADMIN_QUERY_DEADLINE" if time.monotonic() > deadline else "ADMIN_READ_UNAVAILABLE")
    except (OSError, ValueError, TypeError, OverflowError):
        _fail("ADMIN_SOURCE_UNAVAILABLE")
    finally:
        if connection is not None:
            try:
                connection.rollback()
            finally:
                connection.close()
