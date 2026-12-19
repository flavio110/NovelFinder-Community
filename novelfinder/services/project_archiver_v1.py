"""Verified, copy-only project archiving for a separately approved worker root."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any


VERSION = "1.0"
MANIFEST_NAME = "novelfinder_archive_manifest.json"
DEFAULT_MIN_IDLE_DAYS = 30.0
_PROJECT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_TERMINAL_STATUSES = {"complete", "completed", "done", "success", "passed", "published"}
_CANONICAL_COMPLETE_RUN_STATUSES = {"complete", "completed", "done", "success", "passed", "published"}
_CANONICAL_COMPLETE_STAGE_STATUSES = {"complete", "completed", "done", "success", "passed", "skipped"}
_SENSITIVE_PARTS = {"credentials", "secrets", "private", ".ssh"}
_SENSITIVE_SUFFIXES = {".pem", ".key", ".ppk", ".pfx", ".p12"}
_SQLITE_EXTENSIONS = {".sqlite", ".sqlite3", ".db"}
_SQLITE_SIDECARS = ("-wal", "-shm")


@dataclass(frozen=True)
class PlannedFile:
    relative_path: str
    size_bytes: int
    mtime_ns: int
    sqlite_snapshot: bool = False


@dataclass(frozen=True)
class ArchivePlan:
    project_id: str
    source_root: str
    archive_root: str
    archive_id: str
    project_status: str
    idle_days: float | None
    eligible: bool
    blockers: tuple[str, ...]
    files: tuple[PlannedFile, ...]
    total_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": VERSION,
            "project_id": self.project_id,
            "source_root": self.source_root,
            "archive_root": self.archive_root,
            "archive_id": self.archive_id,
            "project_status": self.project_status,
            "idle_days": self.idle_days,
            "eligible": self.eligible,
            "blockers": list(self.blockers),
            "files": [
                {
                    "relative_path": item.relative_path,
                    "size_bytes": item.size_bytes,
                    "mtime_ns": item.mtime_ns,
                    "sqlite_snapshot": item.sqlite_snapshot,
                }
                for item in self.files
            ],
            "file_count": len(self.files),
            "total_bytes": self.total_bytes,
        }


def _inside(root: Path, child: Path) -> bool:
    try:
        child.relative_to(root)
        return True
    except ValueError:
        return False


def _is_sensitive(relative: Path) -> bool:
    parts = [part.casefold() for part in relative.parts]
    name = parts[-1] if parts else ""
    return (
        name == ".env"
        or name.startswith(".env.")
        or any(part in _SENSITIVE_PARTS for part in parts)
        or name in {"id_rsa", "id_ed25519"}
        or Path(name).suffix.casefold() in _SENSITIVE_SUFFIXES
    )


def _parse_epoch(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        epoch = float(value)
        if epoch > 100_000_000_000:
            epoch /= 1000.0
        return epoch if math.isfinite(epoch) else None
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def read_analysis_completion_state(source_root: str | Path) -> dict[str, Any]:
    """Read canonical full-cycle completion metadata without modifying its database."""
    root = Path(source_root).resolve()
    db_path = root / "full_cycle.sqlite"
    if not db_path.is_file():
        return {"eligible": False, "reason": "canonical_database_missing", "project_status": "unknown", "last_activity_epoch": None}

    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=3.0)
        connection.row_factory = sqlite3.Row
        tables = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if not {"full_cycle_runs", "full_cycle_stages"}.issubset(tables):
            return {"eligible": False, "reason": "canonical_schema_missing", "project_status": "unknown", "last_activity_epoch": None}

        run_columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(full_cycle_runs)")}
        order_columns = [name for name in ("updated_at", "created_at") if name in run_columns]
        order_by = f"COALESCE({', '.join(order_columns)}) DESC" if len(order_columns) == 2 else f"{order_columns[0]} DESC" if order_columns else "rowid DESC"
        run_row = connection.execute(f"SELECT * FROM full_cycle_runs ORDER BY {order_by} LIMIT 1").fetchone()
        if run_row is None:
            return {"eligible": False, "reason": "canonical_run_missing", "project_status": "unknown", "last_activity_epoch": None}

        run = dict(run_row)
        run_id = str(run.get("run_id") or "")
        expected_id = root.name
        video_id = str(run.get("video_id") or "")
        run_status = str(run.get("status") or "unknown").casefold().strip()
        if not run_id or not video_id or video_id.casefold() != expected_id.casefold():
            return {
                "eligible": False,
                "reason": "canonical_project_identity_mismatch",
                "project_status": run_status,
                "last_activity_epoch": None,
                "run_id": run_id,
                "video_id": video_id,
            }

        stage_rows = [
            dict(row)
            for row in connection.execute("SELECT * FROM full_cycle_stages WHERE run_id=?", (run_id,)).fetchall()
        ]
        stage_statuses = [str(row.get("status") or "unknown").casefold().strip() for row in stage_rows]
        timestamps = [
            _parse_epoch(value)
            for row in [run, *stage_rows]
            for key, value in row.items()
            if key in {"created_at", "updated_at", "started_at", "completed_at"}
        ]
        valid_timestamps = [value for value in timestamps if value is not None]
        last_activity = max(valid_timestamps) if valid_timestamps else None

        success = (
            run_status in _CANONICAL_COMPLETE_RUN_STATUSES
            and bool(stage_statuses)
            and all(status in _CANONICAL_COMPLETE_STAGE_STATUSES for status in stage_statuses)
        )
        return {
            "eligible": success,
            "reason": "canonical_completion_confirmed" if success else "canonical_completion_not_confirmed",
            "project_status": "complete" if success else run_status,
            "run_status": run_status,
            "run_id": run_id,
            "video_id": video_id,
            "stage_count": len(stage_statuses),
            "stage_statuses": stage_statuses,
            "last_activity_epoch": last_activity,
        }
    except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
        return {
            "eligible": False,
            "reason": f"canonical_read_failed:{type(exc).__name__}",
            "project_status": "unknown",
            "last_activity_epoch": None,
        }
    finally:
        if connection is not None:
            connection.close()


def archive_analysis_project(
    *,
    project_id: str,
    analyses_root: str | Path,
    archive_root: str | Path,
    destination_protected: bool = False,
    catalog_path: str | Path | None = None,
    min_idle_days: float = DEFAULT_MIN_IDLE_DAYS,
    now: float | None = None,
    dry_run: bool = True,
    resume_interrupted: bool = False,
    resume_archive_id: str | None = None,
) -> dict[str, Any]:
    """Archive one analysis only when its canonical run and every stage succeeded."""
    if not _PROJECT_ID.fullmatch(str(project_id or "")) or ".." in str(project_id):
        return {"status": "BLOCKED", "reason": "invalid_project_id"}
    analyses = Path(analyses_root).resolve()
    source = (analyses / project_id).resolve()
    if not _inside(analyses, source) or source == analyses:
        return {"status": "BLOCKED", "reason": "analysis_path_outside_root"}

    completion = read_analysis_completion_state(source)
    if not completion["eligible"]:
        return {"status": "BLOCKED", "reason": completion["reason"], "completion": completion}
    report = archive_project(
        project_id=project_id,
        source_root=source,
        archive_root=archive_root,
        project_status="complete",
        last_activity_epoch=completion["last_activity_epoch"],
        destination_protected=destination_protected,
        catalog_path=catalog_path,
        min_idle_days=min_idle_days,
        now=now,
        dry_run=dry_run,
        resume_interrupted=resume_interrupted,
        resume_archive_id=resume_archive_id,
    )
    return {**report, "completion": completion}


def _sidecar_kind(name: str) -> str | None:
    lowered = name.casefold()
    for suffix in (*_SQLITE_SIDECARS, "-journal"):
        if lowered.endswith(suffix):
            return suffix
    return None


def _sidecar_database_name(name: str, suffix: str) -> str:
    return name[:-len(suffix)]


def build_archive_plan(
    *,
    project_id: str,
    source_root: str | Path,
    archive_root: str | Path,
    project_status: str,
    last_activity_epoch: float | None,
    destination_protected: bool = False,
    min_idle_days: float = DEFAULT_MIN_IDLE_DAYS,
    now: float | None = None,
) -> ArchivePlan:
    """Create a metadata-only plan. It never reads file contents or writes data."""
    blockers: list[str] = []
    raw_id = str(project_id or "")
    if not _PROJECT_ID.fullmatch(raw_id) or ".." in raw_id:
        blockers.append("invalid_project_id")

    raw_source = Path(source_root)
    if not raw_source.is_dir():
        blockers.append("source_missing_or_not_directory")
        source = raw_source.absolute()
    else:
        source = raw_source.resolve()
    archive = Path(archive_root).resolve()
    if _inside(source, archive) or _inside(archive, source) or source == archive:
        blockers.append("archive_root_overlaps_source")

    status = str(project_status or "").casefold().strip()
    if status not in _TERMINAL_STATUSES:
        blockers.append("project_not_complete")

    requested_activity: float | None = None
    if last_activity_epoch is None:
        blockers.append("activity_time_unknown")
    else:
        try:
            requested_activity = float(last_activity_epoch)
            if not math.isfinite(requested_activity):
                raise ValueError("non_finite_activity_time")
        except (TypeError, ValueError, OverflowError):
            blockers.append("activity_time_invalid")
            requested_activity = None

    if not destination_protected:
        blockers.append("destination_protection_unconfirmed")

    files: list[PlannedFile] = []
    present_names: set[str] = set()
    destination_names: set[str] = set()
    sidecars: list[tuple[str, str, int, int]] = []
    latest_source_mtime_ns: int | None = None
    try:
        if source.is_dir():
            for current, dirnames, filenames in os.walk(source, topdown=True, followlinks=False):
                current_path = Path(current)
                try:
                    directory_mtime_ns = current_path.stat().st_mtime_ns
                    latest_source_mtime_ns = max(latest_source_mtime_ns or directory_mtime_ns, directory_mtime_ns)
                except OSError:
                    blockers.append("source_scan_failed")
                kept_dirs: list[str] = []
                for dirname in dirnames:
                    path = current_path / dirname
                    try:
                        if path.is_symlink():
                            blockers.append("symlink_present")
                        else:
                            kept_dirs.append(dirname)
                    except OSError:
                        blockers.append("source_scan_failed")
                dirnames[:] = kept_dirs
                for filename in filenames:
                    path = current_path / filename
                    try:
                        if path.is_symlink():
                            blockers.append("symlink_present")
                            continue
                        relative = path.relative_to(source)
                        if _is_sensitive(relative):
                            blockers.append("sensitive_path_present")
                            continue
                        if relative.as_posix().casefold() == MANIFEST_NAME.casefold():
                            blockers.append("reserved_manifest_name_present")
                            continue
                        info = path.stat()
                        latest_source_mtime_ns = max(latest_source_mtime_ns or info.st_mtime_ns, info.st_mtime_ns)
                        rel = relative.as_posix()
                        present_names.add(rel.casefold())
                        sidecar = _sidecar_kind(filename)
                        if sidecar:
                            if sidecar == "-journal":
                                blockers.append("sqlite_journal_present")
                            else:
                                sidecars.append((rel, _sidecar_database_name(filename, sidecar).casefold(), int(info.st_size), int(info.st_mtime_ns)))
                            continue
                        if rel.casefold() in destination_names:
                            blockers.append("case_insensitive_path_collision")
                            continue
                        destination_names.add(rel.casefold())
                        files.append(PlannedFile(
                            relative_path=rel,
                            size_bytes=int(info.st_size),
                            mtime_ns=int(info.st_mtime_ns),
                            sqlite_snapshot=path.suffix.casefold() in _SQLITE_EXTENSIONS,
                        ))
                    except OSError:
                        blockers.append("source_scan_failed")
    except OSError:
        blockers.append("source_scan_failed")

    for sidecar_path, database_name, _, _ in sidecars:
        parent = str(Path(sidecar_path).parent).replace("\\", "/")
        expected = f"{parent}/{database_name}" if parent != "." else database_name
        if expected.casefold() not in present_names:
            blockers.append("orphan_sqlite_sidecar")

    files.sort(key=lambda item: item.relative_path.casefold())
    if not files:
        blockers.append("no_archivable_files")

    idle_days: float | None = None
    if requested_activity is not None:
        effective_activity = max(
            requested_activity,
            latest_source_mtime_ns / 1_000_000_000 if latest_source_mtime_ns is not None else requested_activity,
        )
        try:
            current_time = float(time.time() if now is None else now)
            retention_days = max(0.0, float(min_idle_days))
            if not math.isfinite(current_time) or not math.isfinite(retention_days):
                raise ValueError("non_finite_retention_time")
            idle_days = max(0.0, (current_time - effective_activity) / 86400.0)
            if idle_days < retention_days:
                blockers.append("retention_window_not_elapsed")
        except (TypeError, ValueError, OverflowError):
            blockers.append("activity_time_invalid")
            idle_days = None

    fingerprint = {
        "project_id": raw_id,
        "files": [
            [item.relative_path, item.size_bytes, item.mtime_ns, item.sqlite_snapshot]
            for item in files
        ],
        "sqlite_sidecars": [list(item) for item in sorted(sidecars)],
    }
    archive_id = hashlib.sha256(
        json.dumps(fingerprint, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:32]
    unique_blockers = tuple(sorted(set(blockers)))
    return ArchivePlan(
        project_id=raw_id,
        source_root=str(source),
        archive_root=str(archive),
        archive_id=archive_id,
        project_status=status,
        idle_days=round(idle_days, 3) if idle_days is not None else None,
        eligible=not unique_blockers,
        blockers=unique_blockers,
        files=tuple(files),
        total_bytes=sum(item.size_bytes for item in files),
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_sqlite(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_uri = source.resolve().as_uri() + "?mode=ro"
    source_db = sqlite3.connect(source_uri, uri=True, timeout=10.0)
    target_db = sqlite3.connect(str(destination), timeout=10.0)
    try:
        source_db.backup(target_db)
        check = target_db.execute("PRAGMA integrity_check").fetchone()
        if not check or str(check[0]).casefold() != "ok":
            raise RuntimeError("sqlite_snapshot_integrity_failed")
    finally:
        target_db.close()
        source_db.close()


_COPY_BLOCK = 1024 * 1024
_TRANSIENT_NETWORK_WINERROR = frozenset({53, 59, 64, 121, 1222, 1231, 1232, 1236, 1237, 10051, 10053, 10054, 10060, 10065})


def _transient_copy_error(exc: OSError) -> bool:
    # Never retry access denial, disk full, integrity failures or arbitrary I/O.
    return isinstance(exc, (ConnectionResetError, ConnectionAbortedError, TimeoutError)) or getattr(exc, "winerror", None) in _TRANSIENT_NETWORK_WINERROR


def _copy_regular(path: Path):
    import stat
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
        raise RuntimeError("unsafe_copy_file")
    return info


def _copy_progress(source: Path, partial: Path, signature: tuple[int, int]) -> str:
    """Recheck every retained byte against the immutable source before append."""
    size, mtime = signature
    if (_copy_regular(source).st_size, _copy_regular(source).st_mtime_ns) != signature:
        raise RuntimeError("source_changed_during_copy")
    retained = _copy_regular(partial).st_size
    if retained > size:
        raise RuntimeError("partial_size_mismatch")
    digest = hashlib.sha256()
    with source.open("rb") as inp, partial.open("r+b") as out:
        left = retained
        while left:
            n = min(_COPY_BLOCK, left)
            a, b = inp.read(n), out.read(n)
            if len(a) != n or a != b:
                raise RuntimeError("partial_prefix_mismatch")
            digest.update(a)
            left -= n
        written = retained
        while written < size:
            chunk = inp.read(min(_COPY_BLOCK, size - written))
            if not chunk:
                raise RuntimeError("source_truncated")
            if out.write(chunk) != len(chunk):
                raise RuntimeError("short_copy_write")
            digest.update(chunk)
            written += len(chunk)
        if inp.read(1):
            raise RuntimeError("source_grew_during_copy")
        out.flush()
        os.fsync(out.fileno())
    after = _copy_regular(source)
    if (after.st_size, after.st_mtime_ns) != signature:
        raise RuntimeError("source_changed_during_copy")
    return digest.hexdigest()


def _copy_verified(source: Path, destination: Path, expected: PlannedFile | None, *,
                   resume_partial: Path | None = None, expected_sha256: str | None = None) -> dict[str, Any]:
    """Bounded retry inside a single owned staging transaction, never source deletion.

    A unique partial path avoids collision with real project filenames.
    No automatic replay of an entire archive after a process crash.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_before = _copy_regular(source)
    signature = (source_before.st_size, source_before.st_mtime_ns)
    if expected and not expected.sqlite_snapshot:
        if signature != (expected.size_bytes, expected.mtime_ns):
            raise RuntimeError("source_changed_after_plan")
    if (resume_partial is None) != (expected_sha256 is None):
        raise ValueError("resume_ticket_contract")
    if resume_partial is not None:
        if (expected is None or resume_partial.parent != destination.parent
                or not re.fullmatch(r"\.nf-copy-[0-9a-f]{32}\.partial", resume_partial.name)
                or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256 or "")
                or resume_partial == destination):
            raise ValueError("resume_ticket_contract")
        if _sha256(source) != expected_sha256:
            raise RuntimeError("resume_source_hash_changed")
    if destination.exists() or destination.is_symlink():
        if (resume_partial is not None and not resume_partial.exists() and not resume_partial.is_symlink()
                and _copy_regular(destination).st_size == signature[0]
                and _sha256(destination) == expected_sha256):
            return {"relative_path": expected.relative_path, "size_bytes": signature[0],
                    "sha256": expected_sha256, "sqlite_snapshot": bool(expected.sqlite_snapshot),
                    "copy_retries": 0, "resumed_bytes": signature[0], "reused_verified_copy": True}
        raise FileExistsError("copy_destination_exists")

    # Ordinary copies never reuse partial files. Only the caller holding a local,
    # verified archive journal may supply a known partial path.
    partial = resume_partial or destination.with_name(".nf-copy-" + uuid.uuid4().hex + ".partial")
    if resume_partial is None or not (partial.exists() or partial.is_symlink()):
        with partial.open("xb"):
            pass
    resumed_bytes = 0
    retries = 0
    digest = None
    for attempt in range(3):
        try:
            retained = _copy_regular(partial).st_size
            candidate = _copy_progress(source, partial, signature)
            if expected_sha256 is not None and candidate != expected_sha256:
                raise RuntimeError("resume_source_hash_changed")
            if _copy_regular(partial).st_size != signature[0] or _sha256(partial) != candidate:
                raise RuntimeError("destination_hash_mismatch")
            # Verify the source metadata again before publication.
            after = _copy_regular(source)
            if (after.st_size, after.st_mtime_ns) != signature:
                raise RuntimeError("source_changed_during_copy")
            resumed_bytes = retained
            digest = candidate
            break
        except OSError as exc:
            if attempt == 2 or not _transient_copy_error(exc):
                raise
            retries += 1
            time.sleep(2 ** (attempt + 1))
    if digest is None:
        raise RuntimeError("copy_retry_exhausted")

    # No overwrite. On Windows rename within the same directory is exclusive.
    # Publication ambiguity fails closed, leaving the staging tree for review.
    if os.name == "nt":
        os.rename(partial, destination)
    else:
        os.link(partial, destination)
        partial.unlink()
    if _copy_regular(destination).st_size != signature[0] or _sha256(destination) != digest:
        raise RuntimeError("published_copy_hash_mismatch")
    return {
        "relative_path": expected.relative_path if expected else destination.name,
        "size_bytes": signature[0],
        "sha256": digest,
        "sqlite_snapshot": bool(expected.sqlite_snapshot) if expected else False,
        "copy_retries": retries,
        "resumed_bytes": resumed_bytes,
    }


def _atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _acquire_catalog_lock(catalog_path: Path, archive_id: str) -> tuple[Path, str]:
    lock_path = catalog_path.with_name(catalog_path.name + ".lock")
    token = uuid.uuid4().hex
    descriptor = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps({"token": token, "pid": os.getpid(), "archive_id": archive_id, "created_at": time.time()}))
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            lock_path.unlink()
        except OSError:
            pass
        raise
    return lock_path, token


def _release_catalog_lock(lock_path: Path, token: str) -> None:
    try:
        payload = json.loads(lock_path.read_text(encoding="utf-8"))
        if payload.get("token") == token:
            lock_path.unlink()
    except (OSError, ValueError, TypeError):
        pass


def _existing_archive_matches(final_dir: Path, plan: ArchivePlan, source_snapshot_root: Path) -> bool:
    try:
        if final_dir.is_symlink() or not final_dir.is_dir():
            return False
        manifest = json.loads((final_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
        if manifest.get("archive_id") != plan.archive_id or manifest.get("project_id") != plan.project_id:
            return False
        rows = manifest.get("files")
        if not isinstance(rows, list) or len(rows) != len(plan.files):
            return False
        by_path = {str(row.get("relative_path")): row for row in rows if isinstance(row, dict)}
        for item in plan.files:
            row = by_path.get(item.relative_path)
            if not row:
                return False
            source = Path(plan.source_root) / Path(item.relative_path)
            if item.sqlite_snapshot:
                source = source_snapshot_root / Path(item.relative_path)
                _snapshot_sqlite(Path(plan.source_root) / Path(item.relative_path), source)
            dest = final_dir / Path(item.relative_path)
            if (
                not dest.is_file()
                or type(row.get("size_bytes")) is not int
                or row["size_bytes"] < 0
                or dest.stat().st_size != row["size_bytes"]
                or _sha256(dest) != row.get("sha256")
                or _sha256(source) != row.get("sha256")
            ):
                return False
        expected_paths = {item.relative_path.casefold() for item in plan.files}
        expected_paths.add(MANIFEST_NAME.casefold())
        actual_paths: set[str] = set()
        for path in final_dir.rglob("*"):
            if path.is_symlink():
                return False
            if path.is_file():
                actual_paths.add(path.relative_to(final_dir).as_posix().casefold())
        if actual_paths != expected_paths:
            return False
        return True
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, RuntimeError):
        return False


_RESUME_MAX_FILES = 1024
_RESUME_MAX_JOURNAL = 2 * 1024 * 1024
_RESUME_MAX_ATTEMPTS = 5
_RESUME_SQLITE_TOTAL = 1024 * 1024 * 1024
_RESUME_SQLITE_RESERVE = 5 * 1024 * 1024 * 1024


def _resume_directory(path: Path) -> None:
    import stat
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or path.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
        raise RuntimeError("resume_unsafe_directory")


def _sqlite_signature(path: Path) -> tuple:
    values = []
    for suffix in ("", "-wal", "-shm", "-journal"):
        p = path.with_name(path.name + suffix)
        try:
            info = _copy_regular(p)
        except FileNotFoundError:
            if not suffix:
                raise
            values.append((suffix, None, None))
        else:
            if suffix == "-journal":
                raise RuntimeError("sqlite_journal_present")
            values.append((suffix, info.st_size, info.st_mtime_ns))
    return tuple(values)


def _resume_source(plan: ArchivePlan, item: PlannedFile, snapshot_root: Path,
                   snapshot_budget: list[int]) -> tuple[str, int]:
    """Hash regular bytes or a fresh, integrity-checked, local SQLite backup."""
    base = Path(plan.source_root)
    rel = PurePosixPath(item.relative_path)
    if rel.is_absolute() or ".." in rel.parts:
        raise RuntimeError("resume_unsafe_source_path")
    current = base
    _resume_directory(current)
    for part in rel.parts[:-1]:
        current = current / part
        _resume_directory(current)
    p = current / rel.name
    before = _copy_regular(p)
    if (before.st_size, before.st_mtime_ns) != (item.size_bytes, item.mtime_ns):
        raise RuntimeError("resume_source_metadata_changed")
    copy_source = p
    if item.sqlite_snapshot:
        signature = _sqlite_signature(p)
        # -shm is coordination metadata; database and WAL bound the copied data.
        estimated = sum(size or 0 for suffix, size, _ in signature if suffix in ("", "-wal"))
        if estimated > snapshot_budget[0] or shutil.disk_usage(snapshot_root).free < estimated + _RESUME_SQLITE_RESERVE:
            raise RuntimeError("resume_sqlite_snapshot_budget")
        copy_source = snapshot_root.joinpath(*rel.parts)
        if copy_source.exists() or copy_source.is_symlink():
            raise RuntimeError("resume_sqlite_snapshot_conflict")
        _snapshot_sqlite(p, copy_source)
        # SHM is permitted to change during a read-only SQLite connection.
        if tuple(x for x in _sqlite_signature(p) if x[0] != "-shm") != tuple(x for x in signature if x[0] != "-shm"):
            raise RuntimeError("resume_sqlite_source_changed")
        copied_size = _copy_regular(copy_source).st_size
        if copied_size > snapshot_budget[0]:
            raise RuntimeError("resume_sqlite_snapshot_budget")
        snapshot_budget[0] -= copied_size
    info = _copy_regular(copy_source)
    value = _sha256(copy_source)
    after = _copy_regular(p)
    if (after.st_size, after.st_mtime_ns) != (item.size_bytes, item.mtime_ns):
        raise RuntimeError("resume_source_metadata_changed")
    return value, info.st_size



def _resume_ticket(plan: ArchivePlan, staging_dir: Path, path: Path, *,
                   existing: bool, snapshot_root: Path) -> dict[str, Any]:
    if len(plan.files) > _RESUME_MAX_FILES:
        raise RuntimeError("resume_file_limit")
    snapshot_budget = [_RESUME_SQLITE_TOTAL]
    _resume_directory(staging_dir.parent)
    _resume_directory(staging_dir)
    identity = {"project_id": plan.project_id, "archive_id": plan.archive_id,
                "source_root": plan.source_root, "archive_root": plan.archive_root,
                "staging_path": str(staging_dir)}
    if existing:
        info = _copy_regular(path)
        if info.st_size > _RESUME_MAX_JOURNAL:
            raise RuntimeError("resume_journal_limit")
        with path.open("rb") as f:
            raw = f.read(_RESUME_MAX_JOURNAL + 1)
        if len(raw) > _RESUME_MAX_JOURNAL:
            raise RuntimeError("resume_journal_limit")
        ticket = json.loads(raw.decode("utf-8"))
        if (not isinstance(ticket, dict) or ticket.get("schema") != "nf-archive-resume-v3"
                or ticket.get("identity") != identity or ticket.get("state") != "WAIT_RECONNECT"
                or type(ticket.get("attempts")) is not int
                or not 1 <= ticket["attempts"] < _RESUME_MAX_ATTEMPTS):
            raise RuntimeError("resume_journal_not_eligible")
        rows = ticket.get("files")
        if not isinstance(rows, list) or len(rows) != len(plan.files):
            raise RuntimeError("resume_journal_file_count")
    else:
        ticket = {"schema": "nf-archive-resume-v3", "identity": identity,
                  "state": "COPYING", "attempts": 0, "files": []}
        rows = []
        for item in plan.files:
            digest, copy_size = _resume_source(plan, item, snapshot_root, snapshot_budget)
            rows.append({"relative_path": item.relative_path, "size_bytes": item.size_bytes,
                         "mtime_ns": item.mtime_ns, "sha256": digest, "copy_size_bytes": copy_size,
                         "sqlite_snapshot": item.sqlite_snapshot,
                         "partial_name": ".nf-copy-" + uuid.uuid4().hex + ".partial"})
        ticket["files"] = rows
    allowed_files: set[str] = set()
    allowed_dirs: set[str] = set()
    for row, item in zip(rows, plan.files):
        if not isinstance(row, dict) or set(row) != {"relative_path", "size_bytes", "mtime_ns", "sha256", "partial_name", "copy_size_bytes", "sqlite_snapshot"}:
            raise RuntimeError("resume_journal_row")
        if (row["relative_path"], row["size_bytes"], row["mtime_ns"]) != (item.relative_path, item.size_bytes, item.mtime_ns):
            raise RuntimeError("resume_journal_plan_changed")
        if (not isinstance(row["partial_name"], str) or not re.fullmatch(r"\.nf-copy-[0-9a-f]{32}\.partial", row["partial_name"])
                or not isinstance(row["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", row["sha256"])):
            raise RuntimeError("resume_journal_metadata")
        if (type(row["sqlite_snapshot"]) is not bool or row["sqlite_snapshot"] != item.sqlite_snapshot
                or type(row["copy_size_bytes"]) is not int or row["copy_size_bytes"] < 0
                or (not item.sqlite_snapshot and row["copy_size_bytes"] != item.size_bytes)):
            raise RuntimeError("resume_journal_copy_contract")
        if existing and _resume_source(plan, item, snapshot_root, snapshot_budget) != (row["sha256"], row["copy_size_bytes"]):
            raise RuntimeError("resume_source_hash_changed")
        rel = PurePosixPath(item.relative_path)
        names = [rel.as_posix().casefold(), (rel.parent / row["partial_name"]).as_posix().casefold()]
        if len(set(names)) != 2 or any(n in allowed_files for n in names):
            raise RuntimeError("resume_name_collision")
        allowed_files.update(names)
        allowed_dirs.update(x.as_posix().casefold() for x in rel.parents if x.as_posix() != ".")
    if allowed_files & allowed_dirs:
        raise RuntimeError("resume_name_collision")
    # Never trust remote staging merely because a directory with the right ID exists.
    # Bound traversal and reject unknown content and all symlinks/reparse points.
    count = 0
    def walk_failed(exc):
        raise exc
    for current, dirs, files in os.walk(staging_dir, topdown=True, followlinks=False, onerror=walk_failed):
        base = Path(current)
        _resume_directory(base)
        for name in dirs:
            candidate = base / name
            _resume_directory(candidate)
            if candidate.relative_to(staging_dir).as_posix().casefold() not in allowed_dirs:
                raise RuntimeError("resume_foreign_directory")
            count += 1
        for name in files:
            candidate = base / name
            _copy_regular(candidate)
            if candidate.relative_to(staging_dir).as_posix().casefold() not in allowed_files:
                raise RuntimeError("resume_foreign_file")
            count += 1
        if count > len(allowed_dirs) + len(allowed_files):
            raise RuntimeError("resume_staging_limit")
    ticket["state"] = "COPYING"
    ticket["attempts"] += 1
    ticket["updated_at_epoch"] = time.time()
    serialized = json.dumps(ticket, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if len(serialized.encode("utf-8")) > _RESUME_MAX_JOURNAL:
        raise RuntimeError("resume_journal_limit")
    if existing:
        _atomic_json(path, ticket)
    else:
        # Exclusive initial creation: no overwriting another transaction's proof.
        with path.open("x", encoding="utf-8") as f:
            f.write(serialized)
            f.flush()
            os.fsync(f.fileno())
    return ticket


def archive_project(
    *,
    project_id: str,
    source_root: str | Path,
    archive_root: str | Path,
    project_status: str,
    last_activity_epoch: float | None,
    destination_protected: bool = False,
    catalog_path: str | Path | None = None,
    min_idle_days: float = DEFAULT_MIN_IDLE_DAYS,
    now: float | None = None,
    dry_run: bool = True,
    resume_interrupted: bool = False,
    resume_archive_id: str | None = None,
) -> dict[str, Any]:
    """Plan by default; when explicitly enabled, create and verify a worker copy.

    This operation never removes or renames any source file.
    """
    plan = build_archive_plan(
        project_id=project_id,
        source_root=source_root,
        archive_root=archive_root,
        project_status=project_status,
        last_activity_epoch=last_activity_epoch,
        destination_protected=destination_protected,
        min_idle_days=min_idle_days,
        now=now,
    )
    report = {"version": VERSION, "plan": plan.to_dict(), "dry_run": bool(dry_run)}
    # A queued retry must pin the original ID. If source metadata (including WAL)
    # changes, do not silently begin a different transaction.
    if resume_archive_id is not None:
        if (not resume_interrupted or not isinstance(resume_archive_id, str)
                or not re.fullmatch(r"[0-9a-f]{32}", resume_archive_id)):
            return {**report, "status": "BLOCKED", "reason": "resume_archive_id_invalid"}
        if plan.archive_id != resume_archive_id:
            return {**report, "status": "STAGING_REQUIRES_REVIEW", "reason": "resume_archive_identity_changed",
                    "source_preserved": True}
    if not plan.eligible:
        return {**report, "status": "BLOCKED"}
    if dry_run:
        return {**report, "status": "DRY_RUN"}
    if catalog_path is None:
        return {**report, "status": "BLOCKED", "reason": "catalog_path_required"}

    source = Path(plan.source_root)
    root = Path(plan.archive_root)
    final_dir = root / plan.project_id / plan.archive_id
    staging_root = root / ".staging"
    staging_dir = staging_root / (plan.archive_id + ".partial")
    catalog_file = Path(catalog_path)
    catalog_resolved = catalog_file.resolve()
    if (
        _inside(source, catalog_resolved)
        or catalog_resolved == source
        or _inside(root, catalog_resolved)
        or catalog_resolved == root
    ):
        return {**report, "status": "BLOCKED", "reason": "catalog_path_overlaps_source_or_archive"}

    if resume_interrupted and len(plan.files) > _RESUME_MAX_FILES:
        return {**report, "status": "BLOCKED", "reason": "resume_file_limit"}
    journal_path = catalog_file.with_name(catalog_file.name + "." + plan.archive_id + ".resume.json")
    ticket = None
    try:
        lock_path, lock_token = _acquire_catalog_lock(catalog_file, plan.archive_id)
    except FileExistsError:
        return {**report, "status": "CATALOG_BUSY", "reason": "catalog_lock_present"}
    except OSError as exc:
        return {**report, "status": "BLOCKED", "reason": f"catalog_lock_failed:{type(exc).__name__}"}

    try:
        catalog = []
        if catalog_file.exists():
            loaded = json.loads(catalog_file.read_text(encoding="utf-8"))
            if not isinstance(loaded, list) or any(not isinstance(row, dict) for row in loaded):
                return {**report, "status": "BLOCKED", "reason": "catalog_invalid"}
            catalog = loaded

        if final_dir.exists():
            with tempfile.TemporaryDirectory(prefix="nf_archive_verify_") as tmp:
                if _existing_archive_matches(final_dir, plan, Path(tmp)):
                    manifest = json.loads((final_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
                    entry = {
                        "project_id": plan.project_id,
                        "archive_id": plan.archive_id,
                        "archive_path": final_dir.relative_to(root).as_posix(),
                        "manifest_sha256": _sha256(final_dir / MANIFEST_NAME),
                        "file_count": len(manifest["files"]),
                        "total_bytes": int(manifest["total_bytes"]),
                        "created_at_epoch": manifest["created_at_epoch"],
                    }
                    repaired_catalog = [row for row in catalog if row.get("archive_id") != plan.archive_id]
                    repaired_catalog.append(entry)
                    try:
                        if repaired_catalog != catalog:
                            _atomic_json(catalog_file, repaired_catalog)
                    except OSError as exc:
                        return {
                            **report,
                            "status": "ARCHIVED_CATALOG_PENDING",
                            "archive_path": str(final_dir),
                            "error": type(exc).__name__,
                        }
                    return {
                        **report,
                        "status": "ALREADY_ARCHIVED",
                        "archive_path": str(final_dir),
                        "catalog_entry": entry,
                    }
            return {**report, "status": "ARCHIVE_CONFLICT", "archive_path": str(final_dir)}
        with tempfile.TemporaryDirectory(prefix="nf_archive_sqlite_") as snapshot_tmp:
            snapshot_root = Path(snapshot_tmp)
            existing_staging = staging_dir.exists() or staging_dir.is_symlink()
            if existing_staging:
                if not resume_interrupted or not journal_path.is_file():
                    return {**report, "status": "STAGING_REQUIRES_REVIEW", "staging_path": str(staging_dir)}
                try:
                    ticket = _resume_ticket(plan, staging_dir, journal_path, existing=True, snapshot_root=snapshot_root)
                except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
                    return {**report, "status": "STAGING_REQUIRES_REVIEW", "staging_path": str(staging_dir),
                            "reason": str(exc)[:160], "source_preserved": True}
            else:
                if resume_archive_id is not None or (resume_interrupted and (journal_path.exists() or journal_path.is_symlink())):
                    return {**report, "status": "STAGING_REQUIRES_REVIEW", "reason": "resume_staging_missing"}
                staging_root.mkdir(parents=True, exist_ok=True)
                staging_dir.mkdir(parents=False, exist_ok=False)
                if resume_interrupted:
                    ticket = _resume_ticket(plan, staging_dir, journal_path, existing=False, snapshot_root=snapshot_root)
            copied: list[dict[str, Any]] = []
            for index, item in enumerate(plan.files):
                original = source / Path(item.relative_path)
                copy_source = original
                if item.sqlite_snapshot:
                    copy_source = snapshot_root / Path(item.relative_path)
                    if ticket is None:
                        _snapshot_sqlite(original, copy_source)
                    if original.stat().st_size != item.size_bytes or original.stat().st_mtime_ns != item.mtime_ns:
                        raise RuntimeError("sqlite_source_changed_after_plan")
                destination = staging_dir / Path(item.relative_path)
                if ticket is not None:
                    row = ticket["files"][index]
                    if _copy_regular(copy_source).st_size != row["copy_size_bytes"]:
                        raise RuntimeError("resume_copy_size_changed")
                    copied.append(_copy_verified(copy_source, destination, item,
                        resume_partial=destination.with_name(row["partial_name"]), expected_sha256=row["sha256"]))
                else:
                    copied.append(_copy_verified(copy_source, destination, item))

        manifest = {
            "schema_version": 1,
            "archiver_version": VERSION,
            "project_id": plan.project_id,
            "archive_id": plan.archive_id,
            "project_status": plan.project_status,
            "idle_days_at_archive": plan.idle_days,
            "created_at_epoch": float(now or time.time()),
            "files": copied,
            "total_bytes": sum(int(row["size_bytes"]) for row in copied),
        }
        _atomic_json(staging_dir / MANIFEST_NAME, manifest)
        final_dir.parent.mkdir(parents=True, exist_ok=True)
        os.rename(staging_dir, final_dir)

        with tempfile.TemporaryDirectory(prefix="nf_archive_final_verify_") as tmp:
            if not _existing_archive_matches(final_dir, plan, Path(tmp)):
                return {
                    **report,
                    "status": "ARCHIVE_VERIFY_FAILED",
                    "archive_path": str(final_dir),
                    "source_preserved": True,
                }

        entry = {
            "project_id": plan.project_id,
            "archive_id": plan.archive_id,
            "archive_path": final_dir.relative_to(root).as_posix(),
            "manifest_sha256": _sha256(final_dir / MANIFEST_NAME),
            "file_count": len(copied),
            "total_bytes": manifest["total_bytes"],
            "created_at_epoch": manifest["created_at_epoch"],
        }
        catalog = [row for row in catalog if row.get("archive_id") != plan.archive_id]
        catalog.append(entry)
        try:
            _atomic_json(Path(catalog_path), catalog)
        except OSError as exc:
            return {**report, "status": "ARCHIVED_CATALOG_PENDING", "archive_path": str(final_dir), "error": type(exc).__name__}
        outcome = {**report, "status": "ARCHIVED", "archive_path": str(final_dir), "catalog_entry": entry}
        if ticket is not None:
            ticket.update(state="ARCHIVED", updated_at_epoch=time.time())
            try:
                _atomic_json(journal_path, ticket)
                outcome["resume_journal"] = str(journal_path)
            except OSError:
                outcome["resume_journal_status"] = "FINAL_ARCHIVE_VALIDATED_JOURNAL_UPDATE_FAILED"
        return outcome
    except (OSError, ValueError, TypeError, sqlite3.Error, RuntimeError) as exc:
        # Do not re-probe an unavailable UNC path while reporting the failure.
        # Only a known transient I/O failure may authorize a later resume.
        status = "TRANSFER_FAILED"
        if ticket is not None:
            retryable = isinstance(exc, OSError) and _transient_copy_error(exc)
            ticket.update(state="WAIT_RECONNECT" if retryable else "REVIEW_REQUIRED", updated_at_epoch=time.time())
            try:
                _atomic_json(journal_path, ticket)
                if retryable and ticket["attempts"] < _RESUME_MAX_ATTEMPTS:
                    status = "WAIT_RECONNECT"
            except OSError:
                pass
        return {
            **report,
            "status": status,
            "error": f"{type(exc).__name__}:{exc}"[:240],
            "staging_path": str(staging_dir),
            "source_preserved": True,
        }
    finally:
        _release_catalog_lock(lock_path, lock_token)


def restore_archive_project(
    *,
    archive_path: str | Path,
    destination_root: str | Path,
    expected_manifest_sha256: str | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Verify an archive and restore it to a new sibling directory, simulation by default."""
    staging: Path | None = None
    archive_dir = Path(archive_path)
    if archive_dir.is_symlink() or not archive_dir.is_dir():
        return {"status": "BLOCKED", "reason": "archive_missing_or_symlink", "dry_run": bool(dry_run)}
    archive_dir = archive_dir.resolve()
    manifest_path = archive_dir / MANIFEST_NAME
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return {"status": "BLOCKED", "reason": "archive_manifest_missing_or_symlink", "dry_run": bool(dry_run)}
    expected_manifest_sha256 = str(expected_manifest_sha256 or "").casefold()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_manifest_sha256):
        return {"status": "BLOCKED", "reason": "trusted_manifest_hash_required", "dry_run": bool(dry_run)}
    if _sha256(manifest_path) != expected_manifest_sha256:
        return {"status": "BLOCKED", "reason": "archive_manifest_hash_mismatch", "dry_run": bool(dry_run)}

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or int(manifest.get("schema_version") or 0) != 1:
            return {"status": "BLOCKED", "reason": "archive_manifest_invalid", "dry_run": bool(dry_run)}
        project_id = str(manifest.get("project_id") or "")
        archive_id = str(manifest.get("archive_id") or "")
        if not _PROJECT_ID.fullmatch(project_id) or ".." in project_id or not re.fullmatch(r"[0-9a-f]{32}", archive_id):
            return {"status": "BLOCKED", "reason": "archive_identity_invalid", "dry_run": bool(dry_run)}
        rows = manifest.get("files")
        if not isinstance(rows, list) or not rows:
            return {"status": "BLOCKED", "reason": "archive_file_list_invalid", "dry_run": bool(dry_run)}

        entries: list[tuple[str, int, str, Path]] = []
        names: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                return {"status": "BLOCKED", "reason": "archive_file_entry_invalid", "dry_run": bool(dry_run)}
            raw_relative = str(row.get("relative_path") or "")
            relative = PurePosixPath(raw_relative)
            if (
                not raw_relative
                or "\\" in raw_relative
                or ":" in raw_relative
                or relative.is_absolute()
                or any(part in {"", ".", ".."} for part in relative.parts)
                or relative.as_posix() != raw_relative
                or raw_relative.casefold() == MANIFEST_NAME.casefold()
            ):
                return {"status": "BLOCKED", "reason": "archive_path_invalid", "dry_run": bool(dry_run)}
            if _is_sensitive(Path(*relative.parts)):
                return {"status": "BLOCKED", "reason": "sensitive_path_present", "dry_run": bool(dry_run)}
            if raw_relative.casefold() in names:
                return {"status": "BLOCKED", "reason": "archive_path_collision", "dry_run": bool(dry_run)}
            names.add(raw_relative.casefold())
            size = row.get("size_bytes")
            digest = str(row.get("sha256") or "").casefold()
            if not isinstance(size, int) or isinstance(size, bool) or size < 0 or not re.fullmatch(r"[0-9a-f]{64}", digest):
                return {"status": "BLOCKED", "reason": "archive_file_integrity_metadata_invalid", "dry_run": bool(dry_run)}
            source_file = archive_dir.joinpath(*relative.parts)
            if source_file.is_symlink() or not source_file.is_file() or not _inside(archive_dir, source_file.resolve()):
                return {"status": "BLOCKED", "reason": "archive_file_missing_or_unsafe", "dry_run": bool(dry_run)}
            if source_file.stat().st_size != size:
                return {"status": "BLOCKED", "reason": "archive_file_size_mismatch", "dry_run": bool(dry_run)}
            entries.append((raw_relative, size, digest, source_file))

        expected_paths = names | {MANIFEST_NAME.casefold()}
        actual_paths: set[str] = set()
        for path in archive_dir.rglob("*"):
            if path.is_symlink():
                return {"status": "BLOCKED", "reason": "archive_contains_symlink", "dry_run": bool(dry_run)}
            if path.is_file():
                actual_paths.add(path.relative_to(archive_dir).as_posix().casefold())
        if actual_paths != expected_paths:
            return {"status": "BLOCKED", "reason": "archive_contents_do_not_match_manifest", "dry_run": bool(dry_run)}

        destination = Path(destination_root).resolve()
        target = destination / project_id
        if _inside(archive_dir, destination) or _inside(destination, archive_dir) or destination == archive_dir:
            return {"status": "BLOCKED", "reason": "restore_destination_overlaps_archive", "dry_run": bool(dry_run)}
        total_bytes = sum(size for _, size, _, _ in entries)
        report = {
            "status": "DRY_RUN" if dry_run else "READY",
            "dry_run": bool(dry_run),
            "project_id": project_id,
            "archive_id": archive_id,
            "archive_path": str(archive_dir),
            "destination_path": str(target),
            "file_count": len(entries),
            "total_bytes": total_bytes,
        }
        if target.exists() or target.is_symlink():
            return {**report, "status": "RESTORE_TARGET_EXISTS"}
        if dry_run:
            return report

        destination.mkdir(parents=True, exist_ok=True)
        staging = destination / f".{project_id}.{archive_id}.restore.partial"
        if staging.exists():
            return {**report, "status": "STAGING_REQUIRES_REVIEW", "staging_path": str(staging), "dry_run": False}
        staging.mkdir(parents=False, exist_ok=False)
        for relative, size, digest, source_file in entries:
            copied = _copy_verified(
                source_file,
                staging.joinpath(*PurePosixPath(relative).parts),
                PlannedFile(relative, size, source_file.stat().st_mtime_ns),
            )
            if copied["sha256"] != digest or copied["size_bytes"] != size:
                raise RuntimeError("archive_hash_mismatch")

        os.rename(staging, target)
        for relative, size, digest, _ in entries:
            restored_file = target.joinpath(*PurePosixPath(relative).parts)
            if not restored_file.is_file() or restored_file.stat().st_size != size or _sha256(restored_file) != digest:
                return {**report, "status": "RESTORE_VERIFY_FAILED", "restored_path": str(target), "source_preserved": True}
        return {**report, "status": "RESTORED", "dry_run": False, "restored_path": str(target)}
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        report = {
            "status": "RESTORE_FAILED",
            "dry_run": bool(dry_run),
            "error": f"{type(exc).__name__}:{exc}"[:240],
        }
        if staging is not None and staging.exists():
            report["staging_path"] = str(staging)
        return report


def restore_catalogued_archive(
    *,
    catalog_path: str | Path,
    archive_id: str,
    archive_root: str | Path,
    destination_root: str | Path,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Resolve a package through the local catalog, then run verified restore."""
    if not re.fullmatch(r"[0-9a-f]{32}", str(archive_id or "")):
        return {"status": "BLOCKED", "reason": "archive_id_invalid", "dry_run": bool(dry_run)}
    catalog_file = Path(catalog_path)
    if catalog_file.is_symlink() or not catalog_file.is_file():
        return {"status": "BLOCKED", "reason": "catalog_missing_or_symlink", "dry_run": bool(dry_run)}
    try:
        rows = json.loads(catalog_file.read_text(encoding="utf-8"))
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            return {"status": "BLOCKED", "reason": "catalog_invalid", "dry_run": bool(dry_run)}
        matches = [row for row in rows if row.get("archive_id") == archive_id]
        if len(matches) != 1:
            return {"status": "BLOCKED", "reason": "catalog_entry_missing_or_ambiguous", "dry_run": bool(dry_run)}
        entry = matches[0]
        relative_or_absolute = Path(str(entry.get("archive_path") or ""))
        root = Path(archive_root).resolve()
        if relative_or_absolute.is_absolute():
            archive_dir = relative_or_absolute.resolve()
        else:
            if not relative_or_absolute.parts or ".." in relative_or_absolute.parts:
                return {"status": "BLOCKED", "reason": "catalog_archive_path_invalid", "dry_run": bool(dry_run)}
            archive_dir = (root / relative_or_absolute).resolve()
        if archive_dir == root or not _inside(root, archive_dir):
            return {"status": "BLOCKED", "reason": "catalog_archive_path_outside_root", "dry_run": bool(dry_run)}
        return restore_archive_project(
            archive_path=archive_dir,
            destination_root=destination_root,
            expected_manifest_sha256=str(entry.get("manifest_sha256") or ""),
            dry_run=dry_run,
        )
    except (OSError, ValueError, TypeError) as exc:
        return {
            "status": "BLOCKED",
            "reason": f"catalog_read_failed:{type(exc).__name__}",
            "dry_run": bool(dry_run),
        }
