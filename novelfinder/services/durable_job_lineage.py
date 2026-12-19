"""Typed declarations for newly created jobs; no I/O or historical inference.

An execution attempt remains part of its original job. A declared successor is
a different job, and its existence does not establish resolution or quality.
"""
from __future__ import annotations

import re
from typing import Any, Mapping


LINEAGE_VERSION = 1
CYCLE_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}\Z")
JOB_ID_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,47}-[0-9]{10,16}-[0-9a-f]{10}\Z")


def _optional_identifier(value: Any, pattern: re.Pattern[str], code: str) -> str | None:
    if value is None or (type(value) is str and value == ""):
        return None
    if type(value) is not str or pattern.fullmatch(value) is None:
        raise ValueError(code)
    return value


def normalize_declaration(*, full_cycle_run_id: Any = None,
                          supersedes_job_id: Any = None) -> tuple[str | None, str | None]:
    """Validate before filesystem/schema work; never trim or truncate an ID."""
    return (
        _optional_identifier(full_cycle_run_id, CYCLE_ID_PATTERN, "DURABLE_JOB_CYCLE_ID_INVALID"),
        _optional_identifier(supersedes_job_id, JOB_ID_PATTERN, "DURABLE_JOB_SUPERSEDES_ID_INVALID"),
    )


def validate_persisted_lineage(row: Mapping[str, Any]) -> tuple[int, str | None, str | None]:
    """Unknown legacy data is version zero with NULL links, never inferred."""
    version = row.get("lineage_version", 0)
    cycle_id = row.get("full_cycle_run_id")
    predecessor_id = row.get("supersedes_job_id")
    invalid = "DURABLE_JOB_LINEAGE_METADATA_INVALID"
    if type(version) is not int or version not in (0, LINEAGE_VERSION):
        raise ValueError(invalid)
    if version == 0:
        if cycle_id is not None or predecessor_id is not None:
            raise ValueError(invalid)
        return 0, None, None
    for value, pattern in ((cycle_id, CYCLE_ID_PATTERN), (predecessor_id, JOB_ID_PATTERN)):
        if value is not None and (type(value) is not str or pattern.fullmatch(value) is None):
            raise ValueError(invalid)
    return version, cycle_id, predecessor_id


def check_dedupe_lineage(row: Mapping[str, Any], *, full_cycle_run_id: str | None,
                         supersedes_job_id: str | None) -> None:
    """An old caller leaves existing declarations untouched; explicit ones must match."""
    if full_cycle_run_id is None and supersedes_job_id is None:
        return
    conflict = "DURABLE_JOB_DEDUPE_LINEAGE_CONFLICT"
    try:
        version, saved_cycle, saved_predecessor = validate_persisted_lineage(row)
    except ValueError:
        raise RuntimeError(conflict) from None
    if (version != LINEAGE_VERSION
            or full_cycle_run_id is not None and full_cycle_run_id != saved_cycle
            or supersedes_job_id is not None and supersedes_job_id != saved_predecessor):
        raise RuntimeError(conflict)


def check_predecessor(row: Mapping[str, Any] | None, *, new_job_id: str, kind: str,
                      full_cycle_run_id: str | None, supersedes_job_id: str) -> None:
    """Check only the exact declared predecessor; caller owns the writer transaction."""
    if new_job_id == supersedes_job_id:
        raise ValueError("DURABLE_JOB_LINEAGE_SELF_REFERENCE")
    if row is None or row.get("job_id") != supersedes_job_id:
        raise ValueError("DURABLE_JOB_LINEAGE_PREDECESSOR_NOT_FOUND")
    if row.get("kind") != kind:
        raise ValueError("DURABLE_JOB_LINEAGE_KIND_CONFLICT")
    if row.get("state") not in {"complete", "failed", "cancelled"}:
        raise RuntimeError("DURABLE_JOB_LINEAGE_PREDECESSOR_NOT_TERMINAL")
    _, saved_cycle, _ = validate_persisted_lineage(row)
    if full_cycle_run_id is not None and saved_cycle is not None and full_cycle_run_id != saved_cycle:
        raise ValueError("DURABLE_JOB_LINEAGE_CYCLE_CONFLICT")


def multilingual_cycle_id(dubbing_job: Mapping[str, Any], *, run_id: str,
                          run_id_hint: str, stage_job_id: str) -> str | None:
    """Only explicit v1 ownership can type the new multilingual row's cycle.

The legacy temporal selection remains operational but contributes no evidence.
The dubbing job is a dependency, not a superseded job.
"""
    version, cycle_id, _ = validate_persisted_lineage(dubbing_job)
    if (version != LINEAGE_VERSION or cycle_id is None
            or dubbing_job.get("kind") != "dubbing"
            or not run_id_hint or cycle_id != run_id_hint or cycle_id != run_id
            or stage_job_id != dubbing_job.get("job_id")):
        return None
    return cycle_id
