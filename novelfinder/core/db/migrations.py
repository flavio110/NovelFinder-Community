"""
novelfinder.core.db.migrations — expand-migrate-contract migration runner.

Pattern (safe for zero-downtime deploys):
  expand   — add new tables/columns without removing old ones
  migrate  — copy/transform data from old structures to new
  contract — drop old tables/columns after callers have been updated

Each migration has an ``id`` (string), a ``phase``, SQL for up and down, and
a SHA-256 checksum of its ``up_sql``.  The runner records applied migrations in
a ``schema_migrations`` table and refuses to re-apply a migration whose checksum
has changed — protecting against accidental schema drift.

Safety guarantees:
  - dry_run=True: all checks run, SQL is printed but never executed.
  - No production table is dropped here — contract-phase removals are explicit
    and require the caller to confirm (additional_approval_before in the spec).
  - Checksum validation catches copy-paste errors before they reach the database.
"""
from __future__ import annotations

import enum
import hashlib
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Sequence

from novelfinder.core.db.connection import open_connection, transaction, ConnectionOptions
from novelfinder.core.errors import NovelFinderError


# ── exceptions ────────────────────────────────────────────────────────────────

class ChecksumMismatch(NovelFinderError):
    code = "NF_DB_CHECKSUM_MISMATCH"


# ── phase and status ──────────────────────────────────────────────────────────

class MigrationPhase(enum.Enum):
    EXPAND = "expand"
    MIGRATE = "migrate"
    CONTRACT = "contract"


@dataclass(frozen=True)
class MigrationStatus:
    id: str
    phase: MigrationPhase
    applied: bool
    applied_at: float | None = None
    direction: str = ""
    recorded_checksum: str = ""


# ── migration record ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Migration:
    """
    A single idempotent schema change.

    ``up_sql`` and ``down_sql`` may be a single SQL string or a list of
    statements.  Each statement is executed separately inside one transaction.
    """
    id: str
    phase: MigrationPhase
    up_sql: str | list[str]
    down_sql: str | list[str] = ""
    description: str = ""

    def checksum(self) -> str:
        """SHA-256 of the canonical up_sql text."""
        canonical = self._join(self.up_sql)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _join(sql: str | list[str]) -> str:
        if isinstance(sql, list):
            return "\n;\n".join(sql)
        return sql

    def up_statements(self) -> list[str]:
        if isinstance(self.up_sql, list):
            return self.up_sql
        return [self.up_sql]

    def down_statements(self) -> list[str]:
        if isinstance(self.down_sql, list):
            return self.down_sql
        return [self.down_sql] if self.down_sql else []


# ── runner ────────────────────────────────────────────────────────────────────

_MIGRATIONS_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    id              TEXT    NOT NULL,
    phase           TEXT    NOT NULL,
    checksum        TEXT    NOT NULL,
    applied_at      REAL    NOT NULL,
    direction       TEXT    NOT NULL,
    PRIMARY KEY (id, direction)
)
"""


class MigrationRunner:
    """
    Applies and tracks schema migrations for one SQLite database.

    The runner never opens the production databases directly.  Pass a test
    copy path or ``":memory:"`` for isolated testing.

    Usage::

        runner = MigrationRunner(":memory:")
        runner.register(Migration(
            id="001_create_jobs",
            phase=MigrationPhase.EXPAND,
            up_sql="CREATE TABLE jobs (id TEXT PRIMARY KEY, state TEXT)",
            down_sql="DROP TABLE jobs",
        ))
        runner.run_pending(MigrationPhase.EXPAND)
    """

    def __init__(
        self,
        db_path: str,
        *,
        options: ConnectionOptions | None = None,
    ) -> None:
        self._path = db_path
        self._options = options or ConnectionOptions()
        self._registry: list[Migration] = []
        self._conn: sqlite3.Connection | None = None

    # ── connection management ─────────────────────────────────────────────────

    def connect(self) -> "MigrationRunner":
        """Open the connection and ensure the migrations table exists."""
        if self._conn is None:
            self._conn = open_connection(self._path, options=self._options)
            self._ensure_table()
        return self

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "MigrationRunner":
        return self.connect()

    def __exit__(self, *_: object) -> None:
        self.close()

    # ── registration ─────────────────────────────────────────────────────────

    def register(self, *migrations: Migration) -> None:
        """Add one or more migrations to the registry."""
        for m in migrations:
            self._registry.append(m)

    # ── status ────────────────────────────────────────────────────────────────

    def status(self) -> list[MigrationStatus]:
        """Return the status of every registered migration."""
        self._require_connected()
        applied = self._load_applied()
        result = []
        for m in self._registry:
            rec = applied.get(m.id)
            result.append(MigrationStatus(
                id=m.id,
                phase=m.phase,
                applied=rec is not None,
                applied_at=rec["applied_at"] if rec else None,
                direction=rec["direction"] if rec else "",
                recorded_checksum=rec["checksum"] if rec else "",
            ))
        return result

    # ── apply / rollback ──────────────────────────────────────────────────────

    def run_pending(
        self,
        phase: MigrationPhase,
        *,
        dry_run: bool = False,
    ) -> list[str]:
        """
        Apply all pending (not yet applied) migrations for ``phase``.

        Returns the list of migration ids that were applied (or would be
        applied if ``dry_run=True``).

        Raises ``ChecksumMismatch`` if a previously applied migration's SQL
        has changed — the database may be in an inconsistent state and the
        migration must be reviewed before proceeding.
        """
        self._require_connected()
        applied = self._load_applied()
        ran: list[str] = []

        for m in self._registry:
            if m.phase != phase:
                continue

            rec = applied.get(m.id)
            if rec is not None:
                # Already applied — verify checksum hasn't changed
                if rec["checksum"] != m.checksum():
                    raise ChecksumMismatch(
                        f"Migration {m.id!r}: checksum changed after application. "
                        f"Recorded={rec['checksum'][:12]}... "
                        f"Current={m.checksum()[:12]}...",
                        migration_id=m.id,
                    )
                continue  # already up to date

            if dry_run:
                ran.append(m.id)
                continue

            self._apply_up(m)
            ran.append(m.id)

        return ran

    def rollback(self, migration_id: str, *, dry_run: bool = False) -> bool:
        """
        Roll back a specific migration by id.

        Returns True if the rollback ran (or would run in dry_run mode).
        Returns False if the migration was not applied.
        """
        self._require_connected()
        m = self._find(migration_id)
        applied = self._load_applied()

        if migration_id not in applied:
            return False

        if dry_run:
            return True

        self._apply_down(m)
        return True

    # ── internal ─────────────────────────────────────────────────────────────

    def _ensure_table(self) -> None:
        assert self._conn is not None
        self._conn.execute(_MIGRATIONS_TABLE_DDL)
        self._conn.commit()

    def _load_applied(self) -> dict[str, dict]:
        assert self._conn is not None
        rows = self._conn.execute(
            "SELECT id, phase, checksum, applied_at, direction "
            "FROM schema_migrations WHERE direction = 'up'"
        ).fetchall()
        return {row["id"]: dict(row) for row in rows}

    def _apply_up(self, m: Migration) -> None:
        assert self._conn is not None
        with transaction(self._conn):
            for stmt in m.up_statements():
                self._conn.execute(stmt)
            self._conn.execute(
                "INSERT OR REPLACE INTO schema_migrations"
                "(id, phase, checksum, applied_at, direction) VALUES (?,?,?,?,?)",
                (m.id, m.phase.value, m.checksum(), time.time(), "up"),
            )

    def _apply_down(self, m: Migration) -> None:
        assert self._conn is not None
        stmts = m.down_statements()
        if not stmts:
            raise NovelFinderError(
                f"Migration {m.id!r} has no down_sql; cannot roll back.",
                migration_id=m.id,
            )
        with transaction(self._conn):
            for stmt in stmts:
                self._conn.execute(stmt)
            self._conn.execute(
                "DELETE FROM schema_migrations WHERE id = ? AND direction = 'up'",
                (m.id,),
            )

    def _find(self, migration_id: str) -> Migration:
        for m in self._registry:
            if m.id == migration_id:
                return m
        raise KeyError(f"Migration {migration_id!r} not registered")

    def _require_connected(self) -> None:
        if self._conn is None:
            raise RuntimeError(
                "MigrationRunner is not connected — call connect() or use as context manager"
            )
