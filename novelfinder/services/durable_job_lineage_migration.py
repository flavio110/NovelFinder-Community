"""Migracao aditiva do schema `jobs` para o lineage v1, sem backfill.

Contrato (restaurado do bytecode CPython 3.15 de durable_job_server e do
contrato de tests/test_durable_job_lineage.py):

- ``lineage_version INTEGER NOT NULL DEFAULT 0``: 0 = linha legada, de
  origem desconhecida; 1 = declarada pelo submit atual. Nunca inferir.
- ``full_cycle_run_id TEXT NULL``: NULL = sem ciclo declarado. A versao
  antiga usava TEXT NOT NULL DEFAULT ''; a migracao converte '' em NULL.
- ``supersedes_job_id TEXT NULL`` + indice unico parcial: no maximo um
  sucessor declarado por job.

SQLite nao remove NOT NULL com ALTER TABLE, entao a coluna existente exige
rebuild da tabela (procedimento oficial de 12 passos, simplificado: sem
views, FKs ou triggers que apontem para a tabela durante o rebuild; os
indices e o trigger sao recriados pelo connect() logo depois).

Idempotente: a segunda execucao nao altera nada.
"""
from __future__ import annotations

import sqlite3
from typing import Any

ADDED_COLUMNS = (
    ("lineage_version", "INTEGER NOT NULL DEFAULT 0"),
    ("supersedes_job_id", "TEXT"),
)
SUCCESSOR_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_declared_successor "
    "ON jobs(supersedes_job_id) WHERE supersedes_job_id IS NOT NULL"
)
SUCCESSOR_INDEX_NAME = "idx_jobs_declared_successor"


def _table_info(connection: sqlite3.Connection) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in connection.execute("PRAGMA table_info(jobs)")]


def inspect(connection: sqlite3.Connection) -> dict[str, Any]:
    """Read-only view of the jobs table relevant to the lineage contract."""
    info = _table_info(connection)
    if not info:
        return {"exists": False, "columns": [], "pending": ["create_jobs"]}
    columns = {str(row[1]): row for row in info}
    run_id = columns.get("full_cycle_run_id")
    index = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (SUCCESSOR_INDEX_NAME,)
    ).fetchone()
    pending = []
    if run_id is not None and int(run_id[3] or 0):
        pending.append("rebuild_jobs_nullable_full_cycle_run_id")
    for name, _definition in ADDED_COLUMNS:
        if name not in columns:
            pending.append("add_" + name)
    if index is None:
        pending.append("add_" + SUCCESSOR_INDEX_NAME)
    empty_run_ids = 0
    if run_id is not None:
        empty_run_ids = int(
            connection.execute("SELECT COUNT(*) FROM jobs WHERE full_cycle_run_id=''").fetchone()[0]
        )
    return {
        "exists": True,
        "columns": sorted(columns),
        "row_count": int(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]),
        "empty_full_cycle_run_ids": empty_run_ids,
        "full_cycle_run_id_nullable": run_id is not None and not int(run_id[3] or 0),
        "pending": pending,
    }


def _rebuild_nullable_run_id(connection: sqlite3.Connection) -> None:
    info = _table_info(connection)
    definitions: list[str] = []
    names: list[str] = []
    for _cid, name, ctype, notnull, default, pk in info:
        name = str(name)
        names.append(name)
        if name == "full_cycle_run_id":
            definitions.append("full_cycle_run_id TEXT")
            continue
        part = f'"{name}" {ctype}'.rstrip()
        if int(pk or 0):
            part += " PRIMARY KEY"
        if default is not None:
            part += f" DEFAULT {default}"
        if int(notnull or 0) and not int(pk or 0):
            part += " NOT NULL"
        definitions.append(part)
    select_list = ", ".join(
        'NULLIF("full_cycle_run_id", \'\') AS "full_cycle_run_id"' if name == "full_cycle_run_id" else f'"{name}"'
        for name in names
    )
    column_list = ", ".join(f'"{name}"' for name in names)
    connection.execute("DROP TABLE IF EXISTS jobs_lineage_new")
    connection.execute(f"CREATE TABLE jobs_lineage_new({', '.join(definitions)})")
    connection.execute(
        f"INSERT INTO jobs_lineage_new({column_list}) SELECT {select_list} FROM jobs"
    )
    connection.execute("DROP TABLE jobs")
    connection.execute("ALTER TABLE jobs_lineage_new RENAME TO jobs")


def migrate(connection: sqlite3.Connection) -> dict[str, Any]:
    """Apply the lineage v1 schema to an existing `jobs` table. Caller owns the transaction.

    The caller must have created `jobs` already (durable_job_server.connect does).
    """
    before = inspect(connection)
    if not before["exists"]:
        raise RuntimeError("jobs table is missing; call durable_job_server.connect first")
    actions: list[str] = []
    if "rebuild_jobs_nullable_full_cycle_run_id" in before["pending"]:
        _rebuild_nullable_run_id(connection)
        actions.append("rebuild_jobs_nullable_full_cycle_run_id")
    columns = {str(row[1]) for row in _table_info(connection)}
    for name, definition in ADDED_COLUMNS:
        if name not in columns:
            connection.execute(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
            actions.append("add_" + name)
    if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (SUCCESSOR_INDEX_NAME,)
    ).fetchone() is None:
        connection.execute(SUCCESSOR_INDEX_SQL)
        actions.append("add_" + SUCCESSOR_INDEX_NAME)
    return {"actions": actions, "before": before, "after": inspect(connection)}
