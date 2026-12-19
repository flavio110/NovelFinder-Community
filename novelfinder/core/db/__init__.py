# novelfinder.core.db — SQLite connection helpers and migration runner
from novelfinder.core.db.connection import open_connection, ConnectionOptions
from novelfinder.core.db.migrations import (
    Migration,
    MigrationPhase,
    MigrationRunner,
    MigrationStatus,
    ChecksumMismatch,
)

__all__ = [
    "open_connection",
    "ConnectionOptions",
    "Migration",
    "MigrationPhase",
    "MigrationRunner",
    "MigrationStatus",
    "ChecksumMismatch",
]
