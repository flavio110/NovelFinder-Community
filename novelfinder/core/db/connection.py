"""
novelfinder.core.db.connection — safe SQLite connection factory.

Design decisions:
  - WAL journal mode: readers never block writers; concurrent reads are safe.
  - busy_timeout_ms: retries BUSY/LOCKED for up to the given duration instead of
    raising immediately — eliminates "database is locked" on short bursts.
  - foreign_keys=ON: referential integrity enforced at the SQLite layer.
  - readonly: opens the URI with mode=ro; raises if the file is missing rather
    than creating a blank database at the wrong path.
  - Short transactions: the context-manager helper `transaction()` commits on
    exit and rolls back on exception, keeping locks as short as possible.
"""
from __future__ import annotations

import contextlib
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator


@dataclass(frozen=True)
class ConnectionOptions:
    busy_timeout_ms: int = 5_000
    foreign_keys: bool = True
    wal: bool = True
    synchronous: str = "NORMAL"   # NORMAL is safe with WAL; FULL adds fsync overhead


def open_connection(
    path: str | Path,
    *,
    readonly: bool = False,
    options: ConnectionOptions | None = None,
) -> sqlite3.Connection:
    """
    Open a SQLite connection with safe defaults.

    Args:
        path: File path or ``":memory:"`` for an in-memory database.
        readonly: Open in read-only mode (URI mode=ro).  The file must already
                  exist; a missing file raises ``sqlite3.OperationalError``.
        options: Tuning knobs.  ``None`` uses ``ConnectionOptions()`` defaults.

    Returns:
        A configured ``sqlite3.Connection``.  The caller owns it and is
        responsible for closing it.
    """
    opts = options or ConnectionOptions()

    str_path = str(path)
    disk_readonly = bool(readonly and str_path != ":memory:")
    if disk_readonly:
        uri = f"file:{str_path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=opts.busy_timeout_ms / 1_000)
    else:
        conn = sqlite3.connect(str_path, timeout=opts.busy_timeout_ms / 1_000)

    try:
        conn.row_factory = sqlite3.Row
        if disk_readonly:
            # These settings are for the connection only. A read-only caller
            # must never attempt to change an existing database's journal mode.
            conn.execute("PRAGMA query_only = ON")
        else:
            if opts.wal and str_path != ":memory:":
                conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(f"PRAGMA synchronous = {opts.synchronous}")

        conn.execute(f"PRAGMA busy_timeout = {opts.busy_timeout_ms}")
        if opts.foreign_keys:
            conn.execute("PRAGMA foreign_keys = ON")
    except BaseException:
        conn.close()
        raise

    return conn


@contextlib.contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """
    Wrap a block in a SQLite transaction.

    Commits on clean exit; rolls back on any exception.  Keeps locks short by
    not holding BEGIN across I/O that doesn't need the transaction.
    """
    conn.execute("BEGIN")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
