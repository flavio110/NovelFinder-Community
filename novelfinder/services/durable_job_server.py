from __future__ import annotations
import argparse, hashlib, json, marshal, math, os, sqlite3, subprocess, sys, time, types, uuid
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing
from typing import Any

from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services import caption_source_native as _source_native
from novelfinder.services import durable_job_lineage as _lineage

VERSION = "1.0.0-durable-job-server"
POLL_SECONDS = 2.0
MAX_WORKERS = 1
MAX_ORPHAN_RECOVERIES = 2
MAX_RENDER_RESOURCE_WAIT_SECONDS = 6 * 3600
# A live worker that stops heartbeating AND stops updating progress for this
# long is treated as stuck and paused for human review (never killed).
# Conservative on purpose: long ffmpeg/TTS stretches report rarely.
STALE_HEARTBEAT_SECONDS = 30 * 60
_SERVER_LOCK_HANDLES: dict[Path, Any] = {}
# Metadata JSON lives before this offset; the OS lock byte sits at the
# offset so owner metadata stays readable while the lock is held.
_SERVER_LOCK_BYTE_OFFSET = 4096
_CHECKPOINT_STAMPS: dict[str, int] = {}
# Restaurado do bytecode CPython 3.15 (durable_job_server.cpython-315.pyc, 09/12/2026).
# Chave: str(path); valor: (st_mtime_ns, st_size, fields, full_cycle_run_id).
# source_revision_binding so entra quando presente, para manter o contrato
# testado em test_durable_job_server_payload_cache.py.
_DUBBING_PAYLOAD_FIELDS: dict[str, tuple[int, int, dict[str, str], str]] = {}
_DUBBING_PAYLOAD_CACHE_LIMIT = 64


def _dubbing_payload_fields(payload_path: Path) -> dict[str, str]:
    """output_dir/target_language of a dubbing payload, parsed again only when the file changes."""
    path = Path(payload_path)
    stat = path.stat()
    key = str(path)
    cached = _DUBBING_PAYLOAD_FIELDS.get(key)
    if cached is not None and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
        return cached[2]
    payload = json.loads(path.read_text(encoding="utf-8"))
    meta = payload.get("meta") or {}
    kwargs = payload.get("kwargs") or {}
    fields = {
        "output_dir": str(meta.get("output_dir") or kwargs.get("output_dir") or ""),
        "target_language": str(meta.get("target_language") or kwargs.get("target_language") or ""),
    }
    source_revision_binding = payload.get("source_revision_binding")
    if source_revision_binding is not None:
        fields["source_revision_binding"] = source_revision_binding
    full_cycle_run_id = str(meta.get("full_cycle_run_id") or "")
    if len(_DUBBING_PAYLOAD_FIELDS) >= _DUBBING_PAYLOAD_CACHE_LIMIT:
        _DUBBING_PAYLOAD_FIELDS.pop(next(iter(_DUBBING_PAYLOAD_FIELDS)), None)
    _DUBBING_PAYLOAD_FIELDS[key] = (stat.st_mtime_ns, stat.st_size, fields, full_cycle_run_id)
    return fields


def _dubbing_payload_run_id(payload_path: Path) -> str:
    """Return the run identity cached alongside the parsed dubbing payload."""
    path = Path(payload_path)
    _dubbing_payload_fields(path)
    cached = _DUBBING_PAYLOAD_FIELDS.get(str(path))
    return cached[3] if cached is not None else ""

def _file_fingerprint(path: Path) -> str:
    path = Path(path)
    if not path.is_file():
        return "missing"
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def _nonempty_file(path: Path) -> bool:
    try:
        return Path(path).is_file() and Path(path).stat().st_size > 0
    except OSError:
        return False

def paths(root: Path) -> dict[str, Path]:
    base = root / "data" / "job_server"
    return {
        "base": base,
        "db": base / "jobs.sqlite",
        "state": base / "server_state.json",
        "payloads": base / "payloads",
        "results": base / "results",
        "logs": base / "logs",
        "lock": base / "server.lock",
    }

def ensure_dirs(root: Path) -> dict[str, Path]:
    p = paths(root)
    for key in ("base","payloads","results","logs"):
        p[key].mkdir(parents=True, exist_ok=True)
    return p

def _lineage_migration_module():
    """Load the migration by file so test harnesses with a stub package still work."""
    name = "novelfinder.services.durable_job_lineage_migration"
    module = sys.modules.get(name)
    if module is not None:
        return module
    import importlib.util
    path = Path(__file__).with_name("durable_job_lineage_migration.py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        setattr(sys.modules.get("novelfinder.services"), "durable_job_lineage_migration", module)
    except Exception:
        pass
    spec.loader.exec_module(module)
    return module


def connect(root: Path, *, init_schema: bool = True) -> sqlite3.Connection:
    """Open the jobs database.

    init_schema=True (daemon/server side) runs WAL + DDL under BEGIN IMMEDIATE.
    The worker's frequent writes (heartbeat every 2 s, every progress update)
    pass init_schema=False: the schema already exists once the daemon claimed
    the job, and skipping the DDL removes a write-lock acquisition per update
    that was a steady source of "database is locked".
    """
    p = ensure_dirs(root)
    c = sqlite3.connect(p["db"], timeout=10.0)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=10000")
    if not init_schema:
        c.execute("PRAGMA synchronous=NORMAL")
        return c
    for _attempt in range(50):
        try:
            c.execute("PRAGMA journal_mode=WAL")
            break
        except sqlite3.OperationalError:
            if _attempt == 49:
                raise
            time.sleep(0.1)
    c.execute("PRAGMA synchronous=NORMAL")
    # Serialize schema setup: concurrent first connections used to race the
    # DDL below and fail with "database is locked".
    c.execute("BEGIN IMMEDIATE")
    c.execute("""
        CREATE TABLE IF NOT EXISTS jobs(
          job_id TEXT PRIMARY KEY,
          kind TEXT NOT NULL,
          dedupe_key TEXT NOT NULL DEFAULT '',
          state TEXT NOT NULL,
          payload_path TEXT NOT NULL,
          result_path TEXT NOT NULL,
          message TEXT NOT NULL DEFAULT '',
          progress REAL NOT NULL DEFAULT 0,
          worker_pid INTEGER NOT NULL DEFAULT 0,
          error TEXT NOT NULL DEFAULT '',
          created_at REAL NOT NULL,
          started_at REAL,
          updated_at REAL NOT NULL,
          heartbeat_at REAL,
          finished_at REAL,
          recovery_attempts INTEGER NOT NULL DEFAULT 0,
          resource_wait_started_at REAL,
          resource_retry_at REAL,
          resource_wait_attempts INTEGER NOT NULL DEFAULT 0,
          execution_policy TEXT NOT NULL DEFAULT '',
          pause_requested_at REAL,
          pause_acknowledged_at REAL,
          pause_reason TEXT NOT NULL DEFAULT '',
          attempt_token TEXT,
          attempt_version INTEGER NOT NULL DEFAULT 0,
          worker_created_at REAL,
          worker_executable TEXT,
          worker_cmdline_sha256 TEXT,
          full_cycle_run_id TEXT,
          lineage_version INTEGER NOT NULL DEFAULT 0,
          supersedes_job_id TEXT
        )
    """)
    columns = {str(item[1]) for item in c.execute("PRAGMA table_info(jobs)")}
    if "recovery_attempts" not in columns:
        c.execute("ALTER TABLE jobs ADD COLUMN recovery_attempts INTEGER NOT NULL DEFAULT 0")
    if "resource_wait_started_at" not in columns:
        c.execute("ALTER TABLE jobs ADD COLUMN resource_wait_started_at REAL")
    if "resource_retry_at" not in columns:
        c.execute("ALTER TABLE jobs ADD COLUMN resource_retry_at REAL")
    if "resource_wait_attempts" not in columns:
        c.execute("ALTER TABLE jobs ADD COLUMN resource_wait_attempts INTEGER NOT NULL DEFAULT 0")
    if "execution_policy" not in columns:
        c.execute("ALTER TABLE jobs ADD COLUMN execution_policy TEXT NOT NULL DEFAULT ''")
    if "pause_requested_at" not in columns:
        c.execute("ALTER TABLE jobs ADD COLUMN pause_requested_at REAL")
    if "pause_acknowledged_at" not in columns:
        c.execute("ALTER TABLE jobs ADD COLUMN pause_acknowledged_at REAL")
    if "pause_reason" not in columns:
        c.execute("ALTER TABLE jobs ADD COLUMN pause_reason TEXT NOT NULL DEFAULT ''")
    # Attempt fencing columns used by durable_job_control; without them the
    # pause acknowledgement path died on a missing column.
    for _column, _definition in (
        ("attempt_token", "TEXT"),
        ("attempt_version", "INTEGER NOT NULL DEFAULT 0"),
        ("worker_created_at", "REAL"),
        ("worker_executable", "TEXT"),
        ("worker_cmdline_sha256", "TEXT"),
        ("full_cycle_run_id", "TEXT"),
        ("lineage_version", "INTEGER NOT NULL DEFAULT 0"),
        ("supersedes_job_id", "TEXT"),
    ):
        if _column not in columns:
            c.execute(f"ALTER TABLE jobs ADD COLUMN {_column} {_definition}")
    # Lineage v1 (durable_job_lineage): colunas nullable, versao 0 para o legado
    # e indice unico de sucessor declarado. Bases antigas com
    # full_cycle_run_id NOT NULL DEFAULT '' passam pelo rebuild idempotente.
    _lineage_migration_module().migrate(c)
    c.execute("CREATE INDEX IF NOT EXISTS idx_jobs_state ON jobs(state, updated_at)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_jobs_dedupe ON jobs(kind, dedupe_key, state)")
    # One active job per (kind, dedupe_key), enforced by the database so
    # concurrent submits cannot both pass the SELECT-then-INSERT check.
    # Empty keys never collide. If legacy duplicates already exist the
    # index cannot be created; keep serving and let submit() dedupe by
    # SELECT until an operator resolves the duplicates.
    try:
        c.execute("SAVEPOINT dedupe_unique_index")
        c.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_dedupe_active "
            "ON jobs(kind, dedupe_key) WHERE dedupe_key <> '' "
            "AND state IN ('queued','running','paused','waiting_resource')"
        )
        c.execute("RELEASE dedupe_unique_index")
    except sqlite3.IntegrityError:
        c.execute("ROLLBACK TO dedupe_unique_index")
        c.execute("RELEASE dedupe_unique_index")
    # Progress is monotonic only inside the same active execution. Paused jobs
    # retain their last checkpoint progress when re-queued; failed jobs may restart.
    # Only migrate an outdated definition. Recreating this trigger at every
    # heartbeat used to invalidate statement caches and force a schema write.
    trigger_sql = """
        CREATE TRIGGER trg_jobs_progress_monotonic
        AFTER UPDATE OF progress ON jobs
        WHEN NEW.progress < OLD.progress
             AND NEW.state = OLD.state
             AND NEW.state IN ('queued','running')
        BEGIN
          UPDATE jobs SET progress=OLD.progress WHERE job_id=NEW.job_id;
        END
    """
    def current_trigger_sql() -> str:
        row = c.execute("SELECT sql FROM sqlite_master WHERE type='trigger' "
                        "AND name='trg_jobs_progress_monotonic'").fetchone()
        return " ".join((row[0] or "").split()) if row else ""

    expected_sql = " ".join(trigger_sql.split())
    if current_trigger_sql() != expected_sql:
        try:
            if current_trigger_sql() != expected_sql:
                c.execute("DROP TRIGGER IF EXISTS trg_jobs_progress_monotonic")
                c.execute(trigger_sql)
        except Exception:
            c.rollback()
            c.close()
            raise
    c.commit()
    return c

def _try_os_lock(handle) -> bool:
    """Take a non-blocking OS lock at _SERVER_LOCK_BYTE_OFFSET."""
    try:
        handle.seek(_SERVER_LOCK_BYTE_OFFSET)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _os_unlock(handle) -> None:
    try:
        handle.seek(_SERVER_LOCK_BYTE_OFFSET)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def _read_server_lock_owner(lock: Path) -> dict[str, Any]:
    """Read owner metadata without crossing the locked byte at the offset."""
    raw = b""
    try:
        if os.name == "nt":
            # The owner holds the file open read/write with a byte lock at
            # the offset; a plain open() hits a sharing violation. Open
            # with full sharing and read only the metadata region.
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.CreateFileW(
                str(lock), 0x80000000, 0x1 | 0x2 | 0x4, None, 3, 0, None,
            )
            if handle == ctypes.c_void_p(-1).value:
                return {}
            try:
                buffer = ctypes.create_string_buffer(_SERVER_LOCK_BYTE_OFFSET)
                read = wintypes.DWORD(0)
                if not kernel32.ReadFile(
                    handle, buffer, _SERVER_LOCK_BYTE_OFFSET,
                    ctypes.byref(read), None,
                ):
                    return {}
                raw = buffer.raw[: read.value]
            finally:
                kernel32.CloseHandle(handle)
        else:
            with open(lock, "rb") as handle:
                raw = handle.read(_SERVER_LOCK_BYTE_OFFSET)
        current = json.loads(raw.decode("utf-8-sig").strip().strip("\x00").strip())
    except Exception:
        return {}
    return current if isinstance(current, dict) else {}


def _read_lock_payload(lock: Path) -> dict[str, Any]:
    return _read_server_lock_owner(lock)


def _acquire_server_lock(root: Path) -> tuple[bool, dict[str, Any]]:
    """Single-daemon lock held by the OS, not by PID bookkeeping.

    The JSON payload is informational only. The previous implementation
    deleted the lock file whenever the recorded PID looked dead, and
    _pid_alive() returns False on any psutil error, so a transient failure
    let a second daemon steal the lock. Now the winner keeps the file open
    with an OS lock; the OS releases it when the process dies, however it
    dies. A payload naming a live PID is still honoured so a legacy daemon
    (started before this change, holding no OS lock) is not displaced.
    """
    p = ensure_dirs(root)
    lock = p["lock"]
    payload = {"pid": os.getpid(), "created_at": time.time(), "version": VERSION}
    current = _read_lock_payload(lock)
    owner_pid = int(current.get("pid") or 0)
    if owner_pid > 0 and _pid_alive(owner_pid):
        return False, current
    handle = open(lock, "a+", encoding="utf-8")
    if not _try_os_lock(handle):
        handle.close()
        return False, current
    try:
        handle.seek(0)
        handle.truncate()
        # Metadata before the locked byte; pad so the lock byte exists.
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        handle.write(text)
        handle.write(" " * max(0, _SERVER_LOCK_BYTE_OFFSET - len(text.encode("utf-8"))))
        handle.write(" ")
        handle.flush()
    except OSError:
        _os_unlock(handle)
        handle.close()
        return False, current
    _SERVER_LOCK_HANDLES[lock.resolve()] = handle
    return True, payload


def _release_server_lock(root: Path) -> None:
    handle = _SERVER_LOCK_HANDLES.pop(paths(root)["lock"].resolve(), None)
    if handle is None:
        return
    try:
        # Clear the informational payload while still holding the lock so
        # the next owner never reads a stale PID. Never unlink: deleting
        # the file would let a waiter lock a different inode.
        handle.seek(0)
        handle.truncate()
        handle.flush()
    except OSError:
        pass
    _os_unlock(handle)
    try:
        handle.close()
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        import psutil
        return bool(psutil.pid_exists(pid) and psutil.Process(pid).is_running())
    except Exception as exc:
        # AccessDenied means the process exists but cannot be inspected.
        # Treat it as alive: requeueing under a live worker would duplicate work.
        try:
            import psutil
            return isinstance(exc, psutil.AccessDenied)
        except Exception:
            return False

def atomic_json(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_json(Path(path), payload, indent=2, attempts=8, delay_seconds=0.12)


def _dubbing_payload_matches_translation_inputs(
    kwargs: dict[str, Any],
    translation_json_path: str,
) -> bool:
    """Allow evidence-only JSON updates when every dubbing input stays identical."""
    try:
        document = json.loads(Path(translation_json_path).read_text(encoding="utf-8-sig"))
    except (OSError, TypeError, UnicodeDecodeError, ValueError):
        return False
    if not isinstance(document, dict):
        return False
    rows = document.get("segments")
    payload_rows = kwargs.get("segments")
    target_language = str(kwargs.get("target_language") or "")
    if (
        not isinstance(rows, list)
        or not isinstance(payload_rows, list)
        or not rows
        or len(rows) != len(payload_rows)
        or not target_language
        or str(document.get("target_language") or "") != target_language
    ):
        return False

    required = ("id", "start", "end", "text", "translated_text", "tts_text")
    numeric = {"start", "end", "caption_start", "caption_end"}
    integer = {"id", "source_segment_id", "source_piece_index"}
    textual = {
        "text", "translated_text", "tts_text", "source_language", "target_language",
    }
    fields = (
        "id", "start", "end", "caption_start", "caption_end", "text",
        "translated_text", "tts_text", "source_segment_id", "source_piece_index",
        "source_language", "target_language",
    )

    def normalized(row: Any) -> tuple[Any, ...] | None:
        if not isinstance(row, dict) or any(key not in row for key in required):
            return None
        values: list[Any] = []
        try:
            for key in fields:
                value = row.get(key)
                if key in numeric:
                    if value in (None, ""):
                        values.append(None)
                        continue
                    number = float(value)
                    if not math.isfinite(number):
                        return None
                    values.append(round(number, 6))
                elif key in integer:
                    if key == "source_segment_id" and value in (None, ""):
                        values.append(None)
                    else:
                        values.append(int(value))
                elif key in textual:
                    values.append(str(value or ""))
                else:
                    return None
        except (TypeError, ValueError, OverflowError):
            return None
        if not values[10] or values[11] != target_language:
            return None
        return tuple(values)

    expected = [normalized(row) for row in payload_rows]
    current = [normalized(row) for row in rows]
    return (
        all(item is not None for item in expected)
        and all(item is not None for item in current)
        and expected == current
    )


def _validate_dubbing_review_payload(payload: dict[str, Any]) -> dict[str, Any]:
    kwargs = payload.get("kwargs") if isinstance(payload, dict) else None
    review_gate = kwargs.get("_translation_review_gate") if isinstance(kwargs, dict) else None
    if not isinstance(review_gate, dict):
        raise ValueError("DURABLE_DUBBING_REQUIRES_SEMANTIC_REVIEW_GATE")
    automatic = review_gate.get("automatic")
    if type(automatic) is not bool:
        raise ValueError("DURABLE_DUBBING_REVIEW_GATE_REQUIRES_EXPLICIT_MODE")
    translation_json_path = str(review_gate.get("json_path") or "")
    expected_sha256 = str(review_gate.get("translation_sha256") or "")
    from novelfinder.services import translation_semantic_review as _review
    require_current_translation_semantic_review = _review.require_current_translation_semantic_review
    translation_semantic_review_status = getattr(_review, "translation_semantic_review_status", None)

    try:
        current_review = translation_semantic_review_status(translation_json_path) if translation_semantic_review_status else {}
        current_sha256 = str((current_review or {}).get("translation_sha256") or "")
        if translation_semantic_review_status is not None and expected_sha256 != current_sha256:
            if not expected_sha256 or not current_sha256:
                raise ValueError("TRANSLATION_SEMANTIC_REVIEW_HASH_CHANGED")
            if not _dubbing_payload_matches_translation_inputs(kwargs, translation_json_path):
                raise ValueError("DURABLE_DUBBING_REVIEW_INPUTS_CHANGED")
            expected_sha256 = current_sha256
        require_current_translation_semantic_review(
            translation_json_path,
            expected_sha256=expected_sha256,
            expected_target_language=str(kwargs.get("target_language") or ""),
            automatic=automatic,
        )
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError(f"DURABLE_DUBBING_BLOCKED_BY_SEMANTIC_REVIEW: {exc}") from exc
    validated_gate = dict(review_gate)
    validated_gate["translation_sha256"] = expected_sha256
    return validated_gate


def _bind_dubbing_dedupe_key(dedupe_key: str, review_gate: dict[str, Any]) -> str:
    base = str(dedupe_key or "").strip()
    if not base:
        return ""
    mode = "automatic" if review_gate["automatic"] else "manual"
    suffix = f"|translation_sha256={review_gate.get('translation_sha256') or ''}|dubbing_mode={mode}"
    return base if base.endswith(suffix) else base + suffix


def submit(root: Path, *, kind: str, payload: dict[str, Any], dedupe_key: str = "",
           not_before_at: float | None = None, execution_policy: str | None = None,
           full_cycle_run_id: str | None = None, supersedes_job_id: str | None = None) -> str:
    full_cycle_run_id, supersedes_job_id = _lineage.normalize_declaration(
        full_cycle_run_id=full_cycle_run_id, supersedes_job_id=supersedes_job_id,
    )
    if str(kind) == "dubbing" and not (isinstance(payload, dict) and isinstance(payload.get("kwargs"), dict)):
        raise ValueError("DURABLE_DUBBING_REQUIRES_SEMANTIC_REVIEW_GATE")
    payload = _source_native.bind_payload_source(payload)
    if str(kind) == "dubbing":
        review_gate = _validate_dubbing_review_payload(payload)
        dedupe_key = _bind_dubbing_dedupe_key(dedupe_key, review_gate)
    if not_before_at is not None and str(kind) != "semantic_judge":
        raise ValueError("DURABLE_JOB_DELAY_SUPPORTED_ONLY_FOR_SEMANTIC_JUDGE")
    requested_policy = "" if execution_policy is None else str(execution_policy).strip().casefold()
    if requested_policy not in frozenset(("", "local_tts_only")):
        raise ValueError("DURABLE_JOB_EXECUTION_POLICY_UNSUPPORTED")
    if requested_policy == "local_tts_only" and str(kind) != "dubbing":
        raise ValueError("LOCAL_TTS_ONLY_POLICY_REQUIRES_DUBBING_JOB")

    p = ensure_dirs(root)
    c = connect(root)
    payload_path = None
    payload_prepared = False
    inserted = False
    try:
        job_id = f"{kind}-{int(time.time()*1000)}-{uuid.uuid4().hex[:10]}"
        payload_path = p["payloads"] / f"{job_id}.json"
        result_path = p["results"] / f"{job_id}.json"
        atomic_json(payload_path, payload)
        payload_prepared = True
        try:
            # BEGIN IMMEDIATE serializes submitters so the dedupe SELECT,
            # the predecessor check and the INSERT are one atomic step; the
            # partial unique index in connect() is the backstop.
            c.execute("BEGIN IMMEDIATE")
            if dedupe_key:
                row = c.execute(
                    "SELECT job_id,execution_policy,lineage_version,full_cycle_run_id,supersedes_job_id "
                    "FROM jobs WHERE kind=? AND dedupe_key=? "
                    "AND state IN ('queued','running','paused','waiting_resource') "
                    "ORDER BY created_at DESC LIMIT 1",
                    (kind, dedupe_key),
                ).fetchone()
                if row:
                    if requested_policy and requested_policy != str(row["execution_policy"] or ""):
                        raise RuntimeError("DURABLE_JOB_DEDUPE_EXECUTION_POLICY_CONFLICT")
                    _lineage.check_dedupe_lineage(
                        dict(row), full_cycle_run_id=full_cycle_run_id, supersedes_job_id=supersedes_job_id,
                    )
                    c.rollback()
                    return str(row["job_id"])
            if supersedes_job_id is not None:
                predecessor = c.execute(
                    "SELECT job_id,kind,state,lineage_version,full_cycle_run_id,supersedes_job_id "
                    "FROM jobs WHERE job_id=?", (supersedes_job_id,),
                ).fetchone()
                _lineage.check_predecessor(
                    dict(predecessor) if predecessor is not None else None,
                    new_job_id=job_id, kind=kind, full_cycle_run_id=full_cycle_run_id,
                    supersedes_job_id=supersedes_job_id,
                )
                if c.execute("SELECT job_id FROM jobs WHERE supersedes_job_id=? LIMIT 1",
                             (supersedes_job_id,)).fetchone():
                    raise RuntimeError("DURABLE_JOB_ALREADY_SUPERSEDED")
            now = time.time()
            c.execute(
                "INSERT INTO jobs(job_id,kind,dedupe_key,state,payload_path,result_path,created_at,updated_at,"
                "resource_retry_at,execution_policy,lineage_version,full_cycle_run_id,supersedes_job_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, kind, dedupe_key, "queued", str(payload_path), str(result_path), now, now,
                 not_before_at, requested_policy, _lineage.LINEAGE_VERSION, full_cycle_run_id,
                 supersedes_job_id),
            )
            c.commit()
            inserted = True
            return job_id
        except Exception:
            c.rollback()
            raise
    finally:
        c.close()
        if payload_prepared and not inserted:
            try:
                payload_path.unlink()
            except OSError:
                pass

def _existing_active_job(c: sqlite3.Connection, kind: str, dedupe_key: str):
    return c.execute(
        "SELECT job_id,payload_path FROM jobs WHERE kind=? AND dedupe_key=? "
        "AND state IN ('queued','running','paused','waiting_resource') "
        "ORDER BY created_at DESC LIMIT 1",
        (kind, dedupe_key),
    ).fetchone()


def _check_dubbing_cycle_owner(row, kind: str, full_cycle_run_id: str) -> None:
    if kind == "dubbing" and full_cycle_run_id:
        stored = json.loads(Path(row["payload_path"]).read_text(encoding="utf-8"))
        owner = str((stored.get("meta") or {}).get("full_cycle_run_id") or "")
        if owner != full_cycle_run_id:
            raise RuntimeError("DUBBING_EXISTING_JOB_DIFFERENT_CYCLE")

def snapshot(root: Path, job_id: str) -> dict[str, Any]:
    """Query an existing job without creating a database or changing schema."""
    db = paths(root)["db"]
    if not db.is_file():
        return {}
    from novelfinder.core.db.connection import open_connection

    c = open_connection(db, readonly=True)
    try:
        row = c.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        return dict(row) if row else {}
    finally:
        c.close()

def resume_job(root: Path, job_id: str, execution_policy: str | None = None,
               expected_payload_sha256: str | None = None,
               expected_pause_reason: str | None = None,
               expected_pause_acknowledged_at: float | None = None,
               resume_message: str | None = None,
               preserve_progress: bool = False) -> dict[str, Any]:
    """Requeue a durable job without changing its payload/checkpoints."""
    requested_policy = None if execution_policy is None else str(execution_policy).strip().casefold()
    if requested_policy not in frozenset((None, "", "local_tts_only")):
        raise ValueError("DURABLE_JOB_EXECUTION_POLICY_UNSUPPORTED")
    c = connect(root)
    try:
        row = c.execute("SELECT * FROM jobs WHERE job_id=?", (str(job_id),)).fetchone()
        if row is None:
            raise KeyError(f"JOB_NOT_FOUND:{job_id}")
        _lineage.validate_persisted_lineage(dict(row))
        if c.execute("SELECT job_id FROM jobs WHERE supersedes_job_id=? LIMIT 1", (str(job_id),)).fetchone():
            raise RuntimeError("DURABLE_JOB_ALREADY_SUPERSEDED")
        if expected_pause_reason is not None and str(row["pause_reason"] or "") != str(expected_pause_reason):
            raise RuntimeError("DURABLE_JOB_PAUSE_REASON_CHANGED")
        if (expected_pause_acknowledged_at is not None
                and float(row["pause_acknowledged_at"] or 0.0) != float(expected_pause_acknowledged_at)):
            raise RuntimeError("DURABLE_JOB_PAUSE_ACK_CHANGED")
        state = str(row["state"] or "").casefold()
        if state == "running" and row["pause_requested_at"]:
            raise RuntimeError("JOB_PAUSE_NOT_ACKNOWLEDGED")
        if state in {"queued", "waiting_resource", "running"}:
            if requested_policy is not None and requested_policy != str(row["execution_policy"] or ""):
                raise RuntimeError("DURABLE_JOB_EXECUTION_POLICY_ALREADY_ACTIVE")
            return dict(row)
        if state not in {"failed", "paused"}:
            raise RuntimeError(f"JOB_NOT_RESUMABLE:{state}")
        kind = str(row["kind"] or "")
        if requested_policy == "local_tts_only" and kind != "dubbing":
            raise ValueError("LOCAL_TTS_ONLY_POLICY_REQUIRES_DUBBING_JOB")
        payload_path = Path(str(row["payload_path"] or ""))
        payload_sha256 = _file_fingerprint(payload_path)
        if payload_sha256 == "missing":
            if kind == "dubbing":
                raise ValueError("DURABLE_DUBBING_PAYLOAD_INVALID:missing")
            raise ValueError("DURABLE_JOB_PAYLOAD_MISSING")
        if expected_payload_sha256 and expected_payload_sha256 != payload_sha256:
            raise ValueError("DURABLE_JOB_RESUME_PAYLOAD_CHANGED")
        if kind == "dubbing":
            payload_path = Path(str(row["payload_path"] or ""))
            try:
                payload = json.loads(payload_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError) as exc:
                raise ValueError(f"DURABLE_DUBBING_PAYLOAD_INVALID:{exc}") from exc
            _validate_dubbing_review_payload(payload)
        effective_policy = (str(row["execution_policy"] or "") if requested_policy is None else requested_policy)
        if effective_policy == "local_tts_only" and kind != "dubbing":
            raise ValueError("LOCAL_TTS_ONLY_POLICY_REQUIRES_DUBBING_JOB")
        now = time.time()
        if _file_fingerprint(payload_path) != payload_sha256:
            raise ValueError("DURABLE_JOB_RESUME_PAYLOAD_CHANGED")
        message = str(resume_message or "Job retomado dos checkpoints preservados.")[:1000]
        resumed_progress = float(row["progress"] or 0.0) if preserve_progress else 0.0
        # Final CAS: a successor declared after the snapshot above (or a worker
        # binding a new attempt) must win; lineage columns are never rewritten.
        changed = c.execute(
            "UPDATE jobs SET state='queued',worker_pid=0,message=?,error='',progress=?,updated_at=?,"
            "heartbeat_at=NULL,finished_at=NULL,execution_policy=?,pause_requested_at=NULL,"
            "pause_acknowledged_at=NULL,pause_reason='' "
            "WHERE job_id=? AND state=? AND COALESCE(attempt_token,'')=? AND attempt_version=? AND updated_at=? "
            "AND payload_path=? AND result_path=? AND (? IS NULL OR pause_reason=?) "
            "AND (? IS NULL OR pause_acknowledged_at=?) "
            "AND NOT EXISTS (SELECT 1 FROM jobs AS declared_successor "
            "WHERE declared_successor.supersedes_job_id=?)",
            (message, resumed_progress, now, effective_policy,
             str(job_id), state,
             str(row["attempt_token"] or ""), int(row["attempt_version"] or 0), row["updated_at"],
             row["payload_path"], row["result_path"],
             expected_pause_reason, expected_pause_reason,
             expected_pause_acknowledged_at, expected_pause_acknowledged_at,
             str(job_id)),
        )
        if changed.rowcount != 1:
            c.rollback()
            if c.execute("SELECT job_id FROM jobs WHERE supersedes_job_id=? LIMIT 1",
                         (str(job_id),)).fetchone():
                raise RuntimeError("DURABLE_JOB_ALREADY_SUPERSEDED")
            raise RuntimeError("JOB_STATE_CHANGED_DURING_RESUME")
        c.commit()
        updated = c.execute("SELECT * FROM jobs WHERE job_id=?", (str(job_id),)).fetchone()
        return dict(updated) if updated else {}
    finally:
        c.close()

def _terminate_process_tree(pid: int) -> None:
    if int(pid or 0) <= 0 or int(pid) == os.getpid():
        return
    try:
        import psutil
        parent = psutil.Process(int(pid))
        children = parent.children(recursive=True)
        for proc in reversed(children):
            try: proc.terminate()
            except Exception: pass
        try: parent.terminate()
        except Exception: pass
        _gone, alive = psutil.wait_procs([*children, parent], timeout=4.0)
        for proc in alive:
            try: proc.kill()
            except Exception: pass
    except Exception:
        pass

def pause_job(root: Path, job_id: str, reason: str = "Job pausado; checkpoints preservados.") -> dict[str, Any]:
    """Request a cooperative stop. Acknowledge immediately only before dispatch."""
    c = connect(root)
    try:
        row = c.execute("SELECT * FROM jobs WHERE job_id=?", (str(job_id),)).fetchone()
        if row is None:
            raise KeyError(f"JOB_NOT_FOUND:{job_id}")
        state = str(row["state"] or "").casefold()
        if state == "paused":
            old_reason = str(row["pause_reason"] or "").strip().casefold()
            new_reason = str(reason or "Pausa manual").strip()[:1000]
            if old_reason.startswith(_MEMORY_PAUSE_REASON_PREFIXES) and not new_reason.casefold().startswith(_MEMORY_PAUSE_REASON_PREFIXES):
                # A manual hold on a memory-paused job cancels automatic wakeup.
                changed = c.execute(
                    "UPDATE jobs SET pause_reason=?,message=?,updated_at=? WHERE job_id=? AND state='paused' "
                    "AND pause_reason IS ? AND pause_acknowledged_at IS ? AND pause_requested_at IS ?",
                    (new_reason, new_reason, time.time(), str(job_id), row["pause_reason"],
                     row["pause_acknowledged_at"], row["pause_requested_at"]),
                ).rowcount
                c.commit()
                if not changed:
                    raise RuntimeError("JOB_STATE_CHANGED_DURING_PAUSE")
                return dict(c.execute("SELECT * FROM jobs WHERE job_id=?", (str(job_id),)).fetchone())
            return dict(row)
        if state not in {"queued", "running", "waiting_resource"}:
            raise RuntimeError(f"JOB_NOT_PAUSABLE:{state}")

        now = time.time()
        message = str(reason or "Job pausado; checkpoints preservados.")[:1000]
        if (row["pause_requested_at"] is not None
                and message.strip().casefold().startswith(_MEMORY_PAUSE_REASON_PREFIXES)):
            return dict(row)
        if state == "running":
            changed = c.execute(
                "UPDATE jobs SET pause_requested_at=COALESCE(pause_requested_at,?),pause_reason=?,"
                "message=?,updated_at=? WHERE job_id=? AND state='running' AND worker_pid IS ? "
                "AND pause_requested_at IS ? AND pause_reason IS ?",
                (now, message, "Pausa solicitada. Aguardando um ponto seguro.", now, str(job_id),
                 row["worker_pid"], row["pause_requested_at"], row["pause_reason"]),
            ).rowcount
        else:
            changed = c.execute(
                "UPDATE jobs SET state='paused',worker_pid=0,message=?,updated_at=?,heartbeat_at=?,"
                "pause_requested_at=?,pause_acknowledged_at=?,pause_reason=? "
                "WHERE job_id=? AND state=? AND updated_at IS ? AND worker_pid=0",
                (message, now, now, now, now, message, str(job_id), row["state"], row["updated_at"]),
            ).rowcount
        c.commit()
        current = c.execute("SELECT * FROM jobs WHERE job_id=?", (str(job_id),)).fetchone()
        if changed != 1:
            actual = str(current["state"] if current else "missing")
            if actual != "paused":
                raise RuntimeError(f"JOB_NOT_PAUSABLE:{actual}")
        return dict(current)
    finally:
        c.close()

def _refresh_running_job(row: sqlite3.Row, c: sqlite3.Connection) -> None:
    """Mirror checkpoint/mux progress into the row. Never heartbeat_at:
    only the worker may heartbeat, otherwise a stuck worker looks alive
    forever. Server-observed progress bumps updated_at instead."""
    job_id=str(row["job_id"])
    now=time.time()
    updates: dict[str, Any] = {}
    if str(row["kind"])=="dubbing":
        try:
            payload=json.loads(Path(str(row["payload_path"])).read_text(encoding="utf-8"))
            kwargs=payload.get("kwargs") or {}
            video=Path(str(kwargs.get("video_path") or ""))
            output=Path(str(kwargs.get("output_dir") or ""))
            language=str(kwargs.get("target_language") or "pt-BR")
            cp=output / f"{video.stem}.{language}.dubbing_checkpoint.json"
            stamp=int(cp.stat().st_mtime_ns) if cp.is_file() else 0
            if stamp and _CHECKPOINT_STAMPS.get(job_id)!=stamp:
                _CHECKPOINT_STAMPS[job_id]=stamp
                data=json.loads(cp.read_text(encoding="utf-8"))
                segments=list(data.get("segments") or [])
                total=len(segments)
                completed=sum(1 for item in segments if isinstance(item,dict) and item.get("audio_path"))
                if total and str(data.get("status") or "")=="tts":
                    inferred=.35 + .35 * completed / total
                    updates["progress"]=max(float(row["progress"] or 0.0), min(.70,inferred))
                    updates["message"]=f"Dublagem: tts - {completed}/{total} audios prontos"

            # ffmpeg does not report progress back through the Python callback.
            # While muxing a copied video stream, output size tracks source
            # traversal closely enough for UI telemetry in the 90-99% range.
            current_progress=float(row["progress"] or 0.0)
            message=str(row["message"] or "").casefold()
            if current_progress >= .90 or "mux" in message:
                dubbed=output / f"{video.stem}.{language}.dubbed.mp4"
                try:
                    source_size=max(1, int(video.stat().st_size))
                    produced_size=max(0, int(dubbed.stat().st_size)) if dubbed.is_file() else 0
                    ratio=max(0.0, min(1.0, produced_size/source_size))
                    inferred_mux=.90 + .09*ratio
                    updates["progress"]=max(current_progress, inferred_mux)
                    updates["message"]=f"Dublagem: mux - arquivo final {ratio*100:.1f}% gravado"
                except OSError:
                    pass
        except Exception:
            pass
    if not updates:
        return
    updates["updated_at"]=now
    keys=list(updates)
    c.execute(
        "UPDATE jobs SET "+",".join(f"{k}=?" for k in keys)+" WHERE job_id=? AND state='running' "
        "AND worker_pid IS ? AND pause_requested_at IS NULL",
        [updates[k] for k in keys]+[job_id,row["worker_pid"]],
    )

def _sync_runtime_activity(root: Path, c: sqlite3.Connection) -> None:
    """Mirror durable jobs into the UI activity database as canonical rows."""
    activity_db = root / "data" / "runtime_activity.sqlite"
    try:
        with closing(sqlite3.connect(str(activity_db), timeout=2.0)) as a:
            a.execute(
                "CREATE TABLE IF NOT EXISTS activity ("
                "key TEXT PRIMARY KEY, kind TEXT, state TEXT, stage TEXT, message TEXT, "
                "current REAL, total REAL, worker_count INTEGER, metadata TEXT, updated_at REAL)"
            )
            # Always mirror live work, even if a long job predates the latest 100 results.
            rows = c.execute(
                "SELECT job_id,kind,state,progress,worker_pid,message,error,updated_at FROM jobs "
                "WHERE state IN ('queued','running','waiting_resource') OR job_id IN ("
                "SELECT job_id FROM jobs WHERE state IN ('paused','complete','failed','cancelled') "
                "ORDER BY updated_at DESC LIMIT 100) ORDER BY updated_at DESC"
            ).fetchall()
            now = time.time()
            kind_map = {"pipeline": "research_analysis", "translation": "translation", "dubbing": "dubbing"}
            state_map = {"queued": "waiting", "running": "running", "waiting_resource": "waiting", "paused": "paused", "complete": "completed", "failed": "failed", "cancelled": "cancelled"}
            for row in rows:
                job = dict(row)
                job_id = str(job.get("job_id") or "")
                raw_kind = str(job.get("kind") or "")
                kind = kind_map.get(raw_kind, raw_kind)
                raw_state = str(job.get("state") or "")
                state = state_map.get(raw_state, raw_state)
                message = str(job.get("message") or "")
                if raw_state == "queued":
                    message = message or "Na fila segura - aguardando o worker pesado atual."
                elif raw_state == "running":
                    message = message or "Worker persistente executando."
                elif raw_state == "complete":
                    message = "Job concluído no servidor."
                elif raw_state == "failed":
                    message = message or ("Job falhou: " + str(job.get("error") or ""))[:1000]
                worker_count = 1 if raw_state == "running" and int(job.get("worker_pid") or 0) > 0 else 0
                metadata = json.dumps({
                    "durable": True,
                    "job_id": job_id,
                    "job_state": raw_state,
                    "raw_kind": raw_kind,
                    "worker_pid": int(job.get("worker_pid") or 0) if state == "running" else 0,
                }, ensure_ascii=False)
                a.execute(
                    """
                    INSERT INTO activity(key,kind,state,stage,message,current,total,worker_count,metadata,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(key) DO UPDATE SET
                      kind=excluded.kind,state=excluded.state,stage=excluded.stage,
                      message=excluded.message,current=excluded.current,total=excluded.total,
                      worker_count=excluded.worker_count,metadata=excluded.metadata,updated_at=excluded.updated_at
                    WHERE activity.updated_at IS NOT excluded.updated_at OR activity.state IS NOT excluded.state
                       OR activity.worker_count IS NOT excluded.worker_count OR activity.message IS NOT excluded.message
                       OR activity.current IS NOT excluded.current OR activity.metadata IS NOT excluded.metadata
                       OR activity.kind IS NOT excluded.kind OR activity.stage IS NOT excluded.stage
                       OR activity.total IS NOT excluded.total
                    """,
                    (
                        "durable:" + job_id, kind, state, raw_kind, message,
                        max(0.0, min(1.0, float(job.get("progress") or 0.0))), 1.0,
                        worker_count, metadata, float(job.get("updated_at") or now),
                    ),
                )
            a.commit()
    except Exception as exc:
        print(f"durable_job_server: _sync_runtime_activity falhou: "
              f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def _mark_translation_runs_paused(root: Path, job: dict[str, Any]) -> int:
    """Mark only this attempt's owned translation runs as paused.

    Ownership comes from the checkpoint receipt the worker committed under
    data/job_server/attempts/<job_id>/<attempt_token>/; anything else is a
    no-op so a stale or unknown attempt can never pause a neighbour run.
    """
    if str(job.get("kind") or "") != "translation":
        return 0
    job_id = str(job.get("job_id") or "")
    token = str(job.get("attempt_token") or "")
    if not job_id or not token:
        return 0
    receipt_path = (
        Path(root) / "data" / "job_server" / "attempts" / job_id / token
        / "checkpoint_ownership.json"
    )
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if receipt.get("job_id") != job_id or receipt.get("attempt_token") != token:
        return 0
    marked = 0
    for binding in receipt.get("bindings") or []:
        if not isinstance(binding, dict):
            continue
        db_path = str(binding.get("checkpoint_db_path") or "")
        fingerprint = str(binding.get("fingerprint") or "")
        if not db_path or not fingerprint or not Path(db_path).is_file():
            continue
        try:
            connection = sqlite3.connect(db_path, timeout=3.0)
            try:
                changed = connection.execute(
                    "UPDATE translation_runs SET status='paused', updated_at=? "
                    "WHERE fingerprint=? AND status='running'",
                    (datetime.now(timezone.utc).isoformat(), fingerprint),
                ).rowcount
                connection.commit()
                marked += max(0, int(changed or 0))
            finally:
                connection.close()
        except sqlite3.Error:
            continue
    return marked


def _sync_fullcycle_dubbing(
    root: Path, c: sqlite3.Connection, *, job_id: str | None = None
) -> None:
    """Keep FullCycle dubbing truth aligned with the durable worker.

    Restaurado do bytecode CPython 3.15. Vinculo da execucao: o job com
    full_cycle_run_id no payload aponta para o proprio run; sem essa pista, o
    job so se vincula quando existe UM unico run ativo criado ate o job (o
    mesmo criterio temporal de _enqueue_fullcycle_multilingual).
    """
    from novelfinder.services import caption_source_native as _source_native

    rows = c.execute(
        "SELECT * FROM jobs WHERE kind='dubbing' AND state IN ('queued','running','paused','complete','failed') "
        "AND (? IS NULL OR job_id=?) ORDER BY created_at DESC LIMIT 20",
        (job_id, job_id),
    ).fetchall()
    now = time.time()
    for row in rows:
        job = dict(row)
        try:
            fields = _dubbing_payload_fields(Path(str(job.get("payload_path") or "")))
            output_dir = Path(fields["output_dir"])
            project_dir = output_dir.parent
            _source_details = _source_native.reconciliation_details(project_dir, fields, {})
            db = project_dir / "full_cycle.sqlite"
            if not db.is_file():
                continue
            fc = _open_full_cycle(db)
            fc.row_factory = sqlite3.Row
            run_id_hint = _dubbing_payload_run_id(Path(str(job.get("payload_path") or "")))
            if run_id_hint:
                run = fc.execute(
                    "SELECT run_id,status,created_at FROM full_cycle_runs WHERE run_id=? "
                    "AND lower(COALESCE(status,'')) NOT IN "
                    "('complete','completed','done','success','passed','cancelled','obsolete')",
                    (run_id_hint,),
                ).fetchone()
            else:
                candidates = fc.execute(
                    "SELECT run_id,status,created_at FROM full_cycle_runs "
                    "WHERE lower(COALESCE(status,'')) NOT IN "
                    "('complete','completed','done','success','passed','cancelled','obsolete') "
                    "AND COALESCE(created_at,0)<=? ORDER BY updated_at DESC,created_at DESC LIMIT 2",
                    (float(job.get("created_at") or 0.0),),
                ).fetchall()
                run = candidates[0] if len(candidates) == 1 else None
            if run is None:
                fc.close()
                continue
            run_id = str(run["run_id"])
            stage = fc.execute(
                "SELECT status,error,details_json FROM full_cycle_stages WHERE run_id=? AND stage='dubbing'",
                (run_id,),
            ).fetchone()
            if stage is None:
                fc.close()
                continue
            try:
                details = json.loads(str(stage["details_json"] or "{}"))
                if not isinstance(details, dict):
                    details = {}
            except Exception:
                details = {}
            state = str(job.get("state") or "")
            current_stage_job_id = str(details.get("job_id") or "")
            job_id = str(job.get("job_id") or "")
            if (str(stage["status"] or "") == "pending" and state in {"failed", "complete", "paused"}) or (
                current_stage_job_id != job_id
                and (current_stage_job_id or state in {"failed", "complete", "paused"})
            ):
                fc.close()
                continue
            if state == "paused" and str(stage["status"] or "") == "failed":
                try:
                    requested_at = float(job.get("pause_requested_at") or 0)
                    failed_at = float(details.get("failed_at") or 0)
                except (TypeError, ValueError, OverflowError):
                    requested_at = failed_at = 0
                if not (0 < failed_at < requested_at < float("inf")):
                    fc.close()
                    continue
            if state in {"queued", "running", "complete"} and (
                "last_job_error" in details or "failed_at" in details or stage["error"]
            ):
                previous_failure = {
                    "error": str(details.pop("last_job_error", "") or ""),
                    "failed_at": details.pop("failed_at", None),
                    "superseded_by_job_id": job_id,
                }
                stage_error = str(stage["error"] or "")
                if stage_error and stage_error != previous_failure["error"]:
                    previous_failure["stage_error"] = stage_error
                history = details.get("previous_job_failures", [])
                if not isinstance(history, list):
                    history = [{"legacy_value": history}]
                if previous_failure not in history:
                    history.append(previous_failure)
                details["previous_job_failures"] = history
            if isinstance(_source_details, dict):
                details.update(_source_details)
            details.update({
                "reconciliation": "durable_job_server",
                "job_id": job_id,
                "job_state": state,
                "worker_pid": int(job.get("worker_pid") or 0) if state == "running" else 0,
                "target_language": fields["target_language"],
                "progress": max(0.0, min(1.0, float(job.get("progress") or 0.0))),
                "message": str(job.get("message") or "")[:1000],
                "heartbeat_at": float(job.get("heartbeat_at") or 0.0),
            })

            if state in {"queued", "running"}:
                if str(stage["status"] or "") != "complete":
                    # Compare-and-set: nunca sobrescreve um update concorrente da stage.
                    projected = fc.execute(
                        "UPDATE full_cycle_stages SET status='running',error='',details_json=?,updated_at=? "
                        "WHERE run_id=? AND stage='dubbing' AND status=? AND details_json=?",
                        (json.dumps(details, ensure_ascii=False, default=str), now, run_id,
                         stage["status"], stage["details_json"]),
                    )
                    if projected.rowcount:
                        fc.execute("UPDATE full_cycle_runs SET updated_at=? WHERE run_id=?", (now, run_id))
            elif state == "paused":
                if current_stage_job_id == job_id and str(stage["status"] or "") != "complete":
                    details["pause_requested_at"] = job.get("pause_requested_at")
                    details["pause_acknowledged_at"] = job.get("pause_acknowledged_at")
                    details["checkpoint_preserved"] = bool(job.get("pause_acknowledged_at"))
                    details["attempt_token"] = str(job.get("attempt_token") or "")
                    projected = fc.execute(
                        "UPDATE full_cycle_stages SET status='blocked',error=?,details_json=?,updated_at=? "
                        "WHERE run_id=? AND stage='dubbing' AND status=? AND details_json=?",
                        (str(job.get("message") or "Dublagem pausada."),
                         json.dumps(details, ensure_ascii=False), now, run_id,
                         stage["status"], stage["details_json"]),
                    )
                    if projected.rowcount:
                        fc.execute("UPDATE full_cycle_runs SET updated_at=? WHERE run_id=?", (now, run_id))
            elif state == "complete":
                result_path = Path(str(job.get("result_path") or ""))
                result = {}
                if result_path.is_file():
                    try:
                        loaded = json.loads(result_path.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            result = loaded
                    except Exception:
                        result = {}
                artifacts = {
                    "job_id": job_id,
                    "result_path": str(result_path),
                    "manifest_path": str(result.get("manifest_path") or ""),
                    "video_path": str(result.get("video_path") or result.get("output_path") or ""),
                    "audio_path": str(result.get("audio_path") or ""),
                    "target_language": fields["target_language"],
                }
                details["completed_at"] = float(job.get("finished_at") or now)
                if _source_native.repair.source_revision_guard(project_dir).get("applicable"):
                    fc.commit()
                    _source_native.complete_reconciled_stage(
                        fc, project_dir, run_id, "dubbing",
                        artifacts=artifacts,
                        details=_source_native.reconciliation_details(project_dir, fields, details),
                        result=result,
                    )
                else:
                    fc.execute(
                        "UPDATE full_cycle_stages SET status='complete',error='',details_json=?,artifacts_json=?,updated_at=? "
                        "WHERE run_id=? AND stage='dubbing'",
                        (
                            json.dumps(details, ensure_ascii=False, default=str),
                            json.dumps(artifacts, ensure_ascii=False, default=str),
                            now, run_id,
                        ),
                    )
                fc.execute("UPDATE full_cycle_runs SET updated_at=? WHERE run_id=?", (now, run_id))
            elif state == "failed":
                details["last_job_error"] = str(job.get("error") or "")[:2000]
                details["failed_at"] = float(job.get("finished_at") or now)
                stage_status = str(stage["status"] or "")
                stage_error = str(job.get("error") or "")[:2000]
                details_json = json.dumps(details, ensure_ascii=False, default=str)
                if stage_status != "complete" and current_stage_job_id in {"", str(job.get("job_id") or "")}:
                    if (stage_status != "failed" or str(stage["error"] or "") != stage_error
                            or str(stage["details_json"] or "{}") != details_json):
                        fc.execute(
                            "UPDATE full_cycle_stages SET status='failed',error=?,details_json=?,updated_at=? "
                            "WHERE run_id=? AND stage='dubbing'",
                            (stage_error, details_json, now, run_id),
                        )
                        fc.execute("UPDATE full_cycle_runs SET updated_at=? WHERE run_id=?", (now, run_id))
            fc.commit()
            fc.close()
        except Exception:
            try:
                fc.close()
            except Exception:
                pass

def _enqueue_fullcycle_multilingual(root: Path, c: sqlite3.Connection) -> None:
    """Create the post-dubbing multilingual job without requiring a browser rerun."""
    if c.in_transaction:
        raise RuntimeError("DURABLE_JOB_MULTILINGUAL_TRANSACTION_ALREADY_OPEN")
    dubbing_rows = c.execute(
        "SELECT * FROM jobs WHERE kind='dubbing' AND state='complete' ORDER BY finished_at DESC LIMIT 20"
    ).fetchall()
    for drow in dubbing_rows:
        fc = None
        payload_path = None
        payload_prepared = False
        inserted = False
        write_transaction = False
        try:
            fields = _dubbing_payload_fields(Path(str(drow["payload_path"])))
            media_root = Path(fields["output_dir"])
            project_dir = media_root.parent
            fc_path = project_dir / "full_cycle.sqlite"
            if not fc_path.is_file():
                continue
            fc = _open_full_cycle(fc_path)
            run_id_hint = _dubbing_payload_run_id(Path(str(drow["payload_path"])))
            if run_id_hint:
                run = fc.execute(
                    "SELECT run_id,video_id,profile_json,created_at FROM full_cycle_runs "
                    "WHERE run_id=? AND lower(COALESCE(status,'')) NOT IN ('complete','cancelled','obsolete')",
                    (run_id_hint,),
                ).fetchone()
            else:
                candidates = fc.execute(
                    "SELECT run_id,video_id,profile_json,created_at FROM full_cycle_runs "
                    "WHERE lower(COALESCE(status,'')) NOT IN ('complete','cancelled','obsolete') "
                    "AND COALESCE(created_at,0)<=? ORDER BY updated_at DESC,created_at DESC LIMIT 2",
                    (float(drow["created_at"] or 0.0),),
                ).fetchall()
                run = candidates[0] if len(candidates) == 1 else None
            if run is None:
                fc.close(); continue
            run_id = str(run["run_id"]); video_id = str(run["video_id"] or project_dir.name)
            dubbing_stage = fc.execute(
                "SELECT status,details_json FROM full_cycle_stages WHERE run_id=? AND stage='dubbing'",
                (run_id,),
            ).fetchone()
            try:
                stage_details = json.loads(str(dubbing_stage["details_json"] or "{}")) if dubbing_stage else {}
            except Exception:
                stage_details = {}
            bound_job_id = (str(stage_details.get("job_id") or "")
                            if isinstance(stage_details, dict) else "")
            if (not dubbing_stage or str(dubbing_stage["status"] or "") != "complete"
                    or bound_job_id != str(drow["job_id"] or "")):
                fc.close(); continue
            # Only explicit v1 ownership types the child; the legacy temporal
            # selection above stays operational but contributes no evidence.
            declared_cycle_id = _lineage.multilingual_cycle_id(
                dict(drow), run_id=run_id, run_id_hint=run_id_hint, stage_job_id=bound_job_id,
            )
            profile = json.loads(str(run["profile_json"] or "{}"))
            if not bool(profile.get("generate_multilingual_media", True)):
                fc.close(); continue
            stage = fc.execute(
                "SELECT status,error,details_json FROM full_cycle_stages WHERE run_id=? AND stage='multilingual_media'",
                (run_id,),
            ).fetchone()
            if stage is None:
                fc.close(); continue
            status = str(stage["status"] or "")
            allowed = status == "pending"
            if status == "blocked":
                allowed = str(stage["error"] or "") == "DURABLE_SERVER_MIGRATION"
            if not allowed:
                fc.close(); continue
            transcript_path = project_dir / "transcript.txt"
            transcript_fingerprint = _file_fingerprint(transcript_path)
            try:
                from novelfinder.services.dubbing_policy import DUBBING_POLICY_VERSION
                policy_version = str(DUBBING_POLICY_VERSION)
            except Exception:
                policy_version = "unknown"
            dedupe = f"{run_id}|multilingual|source:{transcript_fingerprint[:20]}|policy:{policy_version}"
            existing = c.execute(
                "SELECT job_id,state FROM jobs WHERE kind='multilingual' AND dedupe_key=? "
                "ORDER BY created_at DESC LIMIT 1", (dedupe,),
            ).fetchone()
            if existing is not None and str(existing["state"] or "") in {
                    "queued", "running", "paused", "waiting_resource", "complete"}:
                fc.close(); continue
            job_id = f"multilingual-{int(time.time()*1000)}-{uuid.uuid4().hex[:10]}"
            p = ensure_dirs(root)
            payload_path = p["payloads"] / f"{job_id}.json"
            result_path = p["results"] / f"{job_id}.json"
            out_dir = media_root / "unified_multilingual"
            try:
                from novelfinder.services.azure_free_tier import is_service_enabled
                allow_azure_translator_f0 = is_service_enabled("translator") is True
            except Exception:
                allow_azure_translator_f0 = False
            payload = {
                "version": "1",
                "video_id": video_id,
                "run_id": run_id,
                "project_dir": str(project_dir),
                "media_root": str(media_root),
                "transcript_path": str(transcript_path),
                "transcript_fingerprint": transcript_fingerprint,
                "dubbing_policy_version": policy_version,
                "video_path": str(project_dir / "source.mp4"),
                "output_dir": str(out_dir),
                "result_path": str(project_dir / "result.json"),
                "scene_analysis_path": str(media_root / "scene_analysis.json"),
                "allow_external_services": bool(profile.get("allow_external_services", False)),
                "allow_azure_translator_f0": allow_azure_translator_f0,
            }
            payload = _source_native.bind_payload_source(payload)
            atomic_json(payload_path, payload)
            payload_prepared = True
            c.execute("BEGIN IMMEDIATE")
            write_transaction = True
            existing = c.execute(
                "SELECT job_id,state FROM jobs WHERE kind='multilingual' AND dedupe_key=? "
                "ORDER BY created_at DESC LIMIT 1", (dedupe,),
            ).fetchone()
            if existing is not None and str(existing["state"] or "") in {
                    "queued", "running", "paused", "waiting_resource", "complete"}:
                c.rollback()
                write_transaction = False
                fc.close(); continue
            now = time.time()
            c.execute(
                "INSERT INTO jobs(job_id,kind,dedupe_key,state,payload_path,result_path,created_at,updated_at,"
                "message,lineage_version,full_cycle_run_id,supersedes_job_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, "multilingual", dedupe, "queued", str(payload_path), str(result_path), now, now,
                 "Na fila segura - preparando midia multilingue persistente.",
                 _lineage.LINEAGE_VERSION, declared_cycle_id, None),
            )
            details = {"reconciliation": "durable_job_server", "job_id": job_id, "job_state": "queued",
                       "languages": ["pt-BR", "en-US", "zh-CN"], "checkpoint_reset": False}
            fc.execute(
                "UPDATE full_cycle_stages SET status='running',error='',details_json=?,started_at=COALESCE(started_at,?),updated_at=?,"
                "attempts=attempts+1 WHERE run_id=? AND stage='multilingual_media'",
                (json.dumps(details, ensure_ascii=False), now, now, run_id),
            )
            fc.execute("UPDATE full_cycle_runs SET updated_at=? WHERE run_id=?", (now, run_id))
            fc.commit(); fc.close(); c.commit()
            write_transaction = False
            inserted = True
        except Exception:
            pass
        finally:
            # Cleanup must survive every continue path, so it lives in finally.
            if write_transaction:
                try:
                    c.rollback()
                except Exception:
                    pass
                write_transaction = False
            try:
                if fc is not None:
                    fc.close()
            except Exception:
                pass
            if payload_prepared and not inserted:
                try:
                    payload_path.unlink()
                except OSError:
                    pass


_CLOSED_RUNS = frozenset({"obsolete", "cancelled", "complete", "completed", "passed", "done", "success"})
_LOCAL_STAGES = frozenset({
    "research_analysis", "visual_scene_analysis", "translation", "translation_quality",
    "dubbing", "multilingual_media", "final_validation", "learning",
})
_MEDIA_LANGUAGES = ("pt-BR", "en-US", "zh-CN")


def _media_parent_status(fc, run_id, current, stage_status, now, *, changed=False, recovered=False):
    # A media retry must never clear a separate quality hold or a manual pause.
    if current not in {"running", "blocked", "pending"}:
        return
    next_status = current
    if stage_status == "blocked":
        next_status = "blocked"
    elif (stage_status == "running" or recovered) and current in {"blocked", "pending"}:
        other = fc.execute(
            "SELECT 1 FROM full_cycle_stages WHERE run_id=? AND stage!='multilingual_media' "
            "AND status IN ('blocked','failed','paused') LIMIT 1", (run_id,),
        ).fetchone()
        if not other:
            next_status = "running"
    if changed or next_status != current:
        fc.execute("UPDATE full_cycle_runs SET status=?,updated_at=? WHERE run_id=? AND status=?",
                   (next_status, now, run_id, current))


def _media_report_stamp(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


# Cache only compact stage display fields. Publication always reopens the result.
_MEDIA_FIELDS = {}


def _media_stage_fields(path):
    from copy import deepcopy
    before = _media_report_stamp(path)
    cache = _MEDIA_FIELDS.get(path)
    if cache is not None and cache[0] == before:
        return deepcopy(cache[1])
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("MULTILINGUAL_RESULT_INVALID")
    fields = {k: data[k] for k in (
        "status", "errors", "completed_languages", "approval_status",
        "manifest_path", "master_path", "review_item_id", "report_path",
    ) if k in data}
    if _media_report_stamp(path) != before:
        raise OSError("MULTILINGUAL_RESULT_CHANGED")
    if not fields.get("errors") and len(json.dumps(fields)) <= 16384:
        if len(_MEDIA_FIELDS) >= 32:
            _MEDIA_FIELDS.pop(next(iter(_MEDIA_FIELDS)), None)
        _MEDIA_FIELDS[path] = (before, deepcopy(fields))
    return fields



def _sync_fullcycle_translation(root: Path, c: sqlite3.Connection) -> None:
    """Project complete durable translation jobs into their full-cycle run.

    Only a job whose payload declares the run and whose result artifacts
    still match the stage's current translation binding may reconcile the
    translation_quality receipt; an older job can never reclaim a newer
    translation or override a current source rejection. Identical receipts
    are left untouched (idempotent).
    """
    try:
        rows = c.execute(
            "SELECT * FROM jobs WHERE kind='translation' AND state='complete' "
            "ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
    except sqlite3.Error:
        return
    for row in rows:
        job = dict(row)
        try:
            payload = json.loads(Path(str(job.get("payload_path") or "")).read_text(encoding="utf-8-sig"))
            run_id = str(payload.get("full_cycle_run_id")
                         or (payload.get("meta") or {}).get("full_cycle_run_id") or "")
            kwargs = payload.get("kwargs") or {}
            output_dir = Path(str(kwargs.get("output_dir") or payload.get("output_dir") or ""))
            if not run_id or not str(output_dir):
                continue
            db = output_dir.parent / "full_cycle.sqlite"
            if not db.is_file():
                continue
            artifacts = json.loads(Path(str(job.get("result_path") or "")).read_text(encoding="utf-8-sig"))
            if not isinstance(artifacts, dict):
                continue
            from novelfinder.services import autonomous_accept_reject as _decisions
            if not _decisions.validate_job_result(artifacts, stage="translation"):
                continue
            _decisions.artifact_receipt("translation", artifacts)
            _source_native.reconciliation_details(output_dir.parent, {}, {})
            from novelfinder.services.full_cycle import (
                FullCycleStore, reconcile_translation_quality_checkpoint,
            )
            store = FullCycleStore(db)
            try:
                # The stage must still be bound to this job (or unbound):
                # a newer translation job owns the stage otherwise.
                details = store.stage_details(run_id, "translation")
                bound_job = str(details.get("job_id") or "")
                if bound_job and bound_job != str(job.get("job_id") or ""):
                    continue
                current_artifacts = store.stage_artifacts(run_id, "translation")
                if current_artifacts and (
                    current_artifacts.get("translation_content_fingerprint")
                    != artifacts.get("translation_content_fingerprint")
                ):
                    continue
                profile = store.run_profile(run_id) if hasattr(store, "run_profile") else None
                minimum = float(getattr(profile, "minimum_translation_coverage", 95.0) or 95.0)
                reconcile_translation_quality_checkpoint(
                    store, run_id, dict(artifacts),
                    minimum_coverage=minimum,
                    translation_job_id=str(job.get("job_id") or ""),
                )
            finally:
                close = getattr(store, "close", None)
                if callable(close):
                    close()
        except Exception:
            continue


def _sync_fullcycle_multilingual(root: Path, c: sqlite3.Connection) -> None:
    rows=c.execute(
        "SELECT * FROM jobs WHERE kind='multilingual' AND state IN ('queued','running','paused','complete','failed') "
        "ORDER BY created_at DESC LIMIT 20"
    ).fetchall()
    seen_run_ids: set[str] = set()
    for row in rows:
        job=dict(row)
        try:
            payload=json.loads(Path(str(job.get("payload_path") or "")).read_text(encoding="utf-8"))
            project_dir=Path(str(payload.get("project_dir") or ""))
            fc_path=project_dir/"full_cycle.sqlite"
            run_id=str(payload.get("run_id") or "")
            if run_id in seen_run_ids:
                continue
            seen_run_ids.add(run_id)
            if not (fc_path.is_file() and run_id):
                continue
            fc=_open_full_cycle(fc_path)
            fc.execute("BEGIN IMMEDIATE")
            run_row = fc.execute("SELECT status FROM full_cycle_runs WHERE run_id=?", (run_id,)).fetchone()
            if run_row is None or str(run_row["status"] or "").casefold() in _CLOSED_RUNS | {"paused"}:
                fc.close(); continue
            ended = fc.execute(
                "SELECT 1 FROM full_cycle_stages WHERE run_id=? AND stage='publication' "
                "AND status IN ('complete','cancelled')", (run_id,),
            ).fetchone()
            if ended:
                fc.close()
                continue
            stage=fc.execute(
                "SELECT * FROM full_cycle_stages WHERE run_id=? AND stage='multilingual_media'",
                (run_id,)
            ).fetchone()
            if stage is None:
                fc.close(); continue
            try:
                details=json.loads(str(stage["details_json"] or "{}"))
                if not isinstance(details,dict): details={}
            except Exception: details={}
            previous_details = details.copy()
            state=str(job.get("state") or "")
            owner = str(details.get("job_id") or "")
            if (owner and owner != job["job_id"]) or (not owner and state not in {"queued", "running"}):
                fc.close()
                continue
            if stage["status"] == "cancelled" or (stage["status"] == "complete" and state != "complete"):
                fc.close()
                continue
            if state in {"queued", "running"}:
                # A retry supersedes the previous terminal attempt. Do not keep
                # stale error banners while the current producer is healthy.
                details.pop("errors", None)
                details.pop("completed_languages", None)
                details.pop("failed_at", None)
                details.pop("last_job_error", None)
            details.update({
                "reconciliation":"durable_job_server",
                "job_id":str(job.get("job_id") or ""),
                "job_state":state,
                "worker_pid":int(job.get("worker_pid") or 0),
                "progress":max(0.0,min(1.0,float(job.get("progress") or 0.0))),
                "message":str(job.get("message") or "")[:1000],
                "heartbeat_at":float(job.get("heartbeat_at") or 0.0),
            })
            now=time.time()
            if previous_details == details and (
                (state in {"queued", "running"} and stage["status"] == "running")
                or (state == "failed" and stage["status"] == "blocked"
                    and stage["error"] == str(job.get("error") or "Durable multilingual job failed")[:2000])
                or (state == "paused" and stage["status"] == "blocked"
                    and stage["error"] == str(job.get("message") or "Job pausado; checkpoints preservados.")[:2000])
            ):
                _media_parent_status(fc, run_id, run_row["status"], stage["status"], now)
                fc.commit()
                fc.close()
                continue
            if state in {"queued","running"}:
                fc.execute(
                    "UPDATE full_cycle_stages SET status='running',error='',details_json=?,updated_at=? "
                    "WHERE run_id=? AND stage='multilingual_media'",
                    (json.dumps(details,ensure_ascii=False,default=str),now,run_id)
                )
            elif state=="paused":
                fc.execute(
                    "UPDATE full_cycle_stages SET status='blocked',error=?,details_json=?,updated_at=? "
                    "WHERE run_id=? AND stage='multilingual_media'",
                    (str(job.get("message") or "Job pausado; checkpoints preservados.")[:2000],
                     json.dumps(details,ensure_ascii=False,default=str),now,run_id)
                )
            elif state=="complete":
                rp = Path(str(job.get("result_path") or ""))
                try:
                    result = _media_stage_fields(rp)
                except (OSError, ValueError):
                    result = {}
                errors = dict(result.get("errors") or {})
                languages = list(result.get("completed_languages") or [])
                pending = [lang for lang in _MEDIA_LANGUAGES if lang not in languages]
                blocked = bool(errors or result.get("status") != "complete")
                next_status = "blocked" if blocked else "complete"
                next_error = "Alguns idiomas aguardam retomada; checkpoints preservados." if blocked else ""
                details["completed_languages"] = languages
                if pending or blocked:
                    details["partial_delivery"] = {
                        "ready": languages,
                        "pending": {lang: {"reason": "translation_incomplete_or_missing"} for lang in pending},
                    }
                else:
                    details.pop("partial_delivery", None)
                if blocked:
                    details["errors"] = errors
                    artifacts = {k: str(result.get(k) or "") for k in ("report_path", "manifest_path")}
                else:
                    details.pop("errors", None)
                    details["languages"] = languages if pending else list(_MEDIA_LANGUAGES)
                    details["approval_status"] = result.get("approval_status", "pending")
                    artifacts = {k: result.get(k) for k in ("manifest_path", "master_path", "review_item_id", "report_path")}
                serialized = json.dumps(artifacts, ensure_ascii=False, default=str)
                if (stage["status"] != next_status or stage["error"] != next_error
                        or previous_details != details or stage["artifacts_json"] != serialized):
                    fc.execute(
                        "UPDATE full_cycle_stages SET status=?,error=?,details_json=?,artifacts_json=?,updated_at=? "
                        "WHERE run_id=? AND stage='multilingual_media'",
                        (next_status, next_error, json.dumps(details, ensure_ascii=False, default=str),
                         serialized, now, run_id),
                    )
            elif state=="failed":
                fc.execute(
                    "UPDATE full_cycle_stages SET status='blocked',error=?,details_json=?,updated_at=? "
                    "WHERE run_id=? AND stage='multilingual_media'",
                    (str(job.get("error") or "Durable multilingual job failed")[:2000],
                     json.dumps(details,ensure_ascii=False,default=str),now,run_id)
                )
            changed = fc.total_changes > 0
            stage_status = fc.execute(
                "SELECT status FROM full_cycle_stages WHERE run_id=? AND stage='multilingual_media'",
                (run_id,),
            ).fetchone()[0]
            _media_parent_status(
                fc, run_id, run_row["status"], stage_status, now, changed=changed,
                recovered=stage["status"] == "blocked" and stage_status == "complete",
            )
            fc.commit(); fc.close()
        except Exception:
            try: fc.close()
            except Exception: pass


def _completed_multilingual_artifact_report(root: Path, job: dict[str, Any]) -> dict[str, Any] | None:
    """Return a fresh, complete project report that can safely finish a paused job."""
    try:
        payload_path = Path(str(job.get("payload_path") or "")).resolve()
        expected_payload_dir = paths(root)["payloads"].resolve()
        if payload_path.parent != expected_payload_dir:
            return None
        payload = json.loads(payload_path.read_text(encoding="utf-8"))
        video_id = str(payload.get("video_id") or "").strip()
        if not video_id or video_id in {".", ".."} or "/" in video_id or "\\" in video_id:
            return None
        project_dir = (root / "data" / "analyses" / video_id).resolve()
        if Path(str(payload.get("project_dir") or "")).resolve() != project_dir:
            return None
        output_dir = Path(str(payload.get("output_dir") or "")).resolve()
        if not output_dir.is_relative_to(project_dir):
            return None
        video_path = Path(str(payload.get("video_path") or "")).resolve()
        report_path = output_dir / "multilingual_report.json"
        if not video_path.is_relative_to(project_dir) or not _nonempty_file(video_path):
            return None
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if (
            not isinstance(report, dict)
            or str(report.get("status") or "") != "complete"
            or dict(report.get("errors") or {})
            or str(report.get("video_id") or "") != video_id
            or Path(str(report.get("video_path") or "")).resolve() != video_path
        ):
            return None

        from novelfinder.services.global_media import SUPPORTED_LANGUAGES, multilingual_media_refresh_reasons

        languages = report.get("languages") or {}
        if not set(SUPPORTED_LANGUAGES).issubset(languages):
            return None
        if not set(SUPPORTED_LANGUAGES).issubset(set(report.get("completed_languages") or [])):
            return None
        for language in SUPPORTED_LANGUAGES:
            media = languages.get(language) or {}
            translation = media.get("translation") or {}
            dubbing = media.get("dubbing") or {}
            if not media.get("completed"):
                return None
            if not _nonempty_file(Path(str(translation.get("srt_path") or ""))):
                return None
            if not _nonempty_file(Path(str(dubbing.get("video_path") or ""))):
                return None
            if not media.get("uses_original_audio") and not _nonempty_file(Path(str(media.get("audio_track_path") or ""))):
                return None
        if multilingual_media_refresh_reasons(report, video_path=video_path, languages=SUPPORTED_LANGUAGES):
            return None

        manifest_path = Path(str(report.get("manifest_path") or "")).resolve()
        if not manifest_path.is_relative_to(output_dir) or not _nonempty_file(manifest_path):
            return None
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not set(SUPPORTED_LANGUAGES).issubset(manifest.get("languages") or {}):
            return None
        master_status = str(report.get("master_status") or "")
        master_path = Path(str(report.get("master_path") or "")).resolve()
        if master_status == "ready":
            if not master_path.is_relative_to(output_dir) or not _nonempty_file(master_path):
                return None
            if Path(str(manifest.get("master_path") or "")).resolve() != master_path:
                return None
        elif master_status != "skipped_low_disk":
            return None
        # Bound provenance evidence, when present, must still verify.
        # Legacy packages without it keep the previous adoption path.
        transcript_fingerprint = str(payload.get("transcript_fingerprint") or "")
        if transcript_fingerprint:
            transcript_path = Path(str(payload.get("transcript_path") or "")).resolve()
            if not transcript_path.is_relative_to(project_dir) or not _nonempty_file(transcript_path):
                return None
            if _file_fingerprint(transcript_path) != transcript_fingerprint:
                return None
        policy_version = str(payload.get("dubbing_policy_version") or "")
        if policy_version:
            from novelfinder.services.dubbing_policy import DUBBING_POLICY_VERSION
            if policy_version != DUBBING_POLICY_VERSION:
                return None
        integrity = manifest.get("technical_integrity")
        if integrity is not None:
            if not isinstance(integrity, dict):
                return None
            decision = str(report.get("technical_integrity_decision") or "")
            if decision and decision != str(integrity.get("decision") or ""):
                return None
            if str(manifest.get("video_id") or video_id) != video_id:
                return None
            source_bound = str(manifest.get("source_video_path") or "")
            if source_bound and Path(source_bound).resolve() != video_path:
                return None
            # Every integrity path must be bound inside this project (and
            # to the manifest entry it claims) before any hashing happens.
            bound_paths = []
            source_entry = integrity.get("source_video") or {}
            if str(source_entry.get("path") or ""):
                bound_paths.append(str(source_entry["path"]))
                if Path(str(source_entry["path"])).resolve() != video_path:
                    return None
            manifest_languages = manifest.get("languages") or {}
            for language, info in (integrity.get("languages") or {}).items():
                for key, entry in ((info or {}).get("files") or {}).items():
                    entry_path = str((entry or {}).get("path") or "")
                    if not entry_path:
                        continue
                    bound_paths.append(entry_path)
                    claimed = str((manifest_languages.get(language) or {}).get(key) or "")
                    if claimed and Path(claimed).resolve() != Path(entry_path).resolve():
                        return None
            master_entry = integrity.get("master") or {}
            if str(master_entry.get("path") or ""):
                bound_paths.append(str(master_entry["path"]))
                if master_status == "ready" and Path(str(master_entry["path"])).resolve() != master_path:
                    return None
            for bound in bound_paths:
                if not Path(bound).resolve().is_relative_to(project_dir):
                    return None
            from novelfinder.services import multilingual_package_integrity
            if not multilingual_package_integrity.verify_package_integrity(integrity):
                return None
        return report
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _reconcile_paused_multilingual_artifacts(root: Path, c: sqlite3.Connection) -> list[str]:
    """Adopt a fresh completed package instead of perpetually restoring a stale pause."""
    rows = c.execute(
        "SELECT * FROM jobs WHERE kind='multilingual' AND state='paused' AND worker_pid=0 "
        "ORDER BY created_at DESC LIMIT 20"
    ).fetchall()
    recovered: list[str] = []
    expected_results = paths(root)["results"].resolve()
    for row in rows:
        job = dict(row)
        result_path = Path(str(job.get("result_path") or "")).resolve()
        if result_path.parent != expected_results:
            continue
        report = _completed_multilingual_artifact_report(root, job)
        if report is None:
            continue
        atomic_json(result_path, report)
        now = time.time()
        cursor = c.execute(
            "UPDATE jobs SET state='complete',progress=1.0,worker_pid=0,message=?,error='',updated_at=?,"
            "heartbeat_at=?,finished_at=? WHERE job_id=? AND state='paused' AND worker_pid=0",
            (
                "Pacote multilíngue existente validado; job reconciliado sem refazer mídia.",
                now,
                now,
                now,
                str(job.get("job_id") or ""),
            ),
        )
        if cursor.rowcount == 1:
            recovered.append(str(job.get("job_id") or ""))
    c.commit()
    return recovered


def _withdraw_media_readiness(fc, run_id, status, details):
    """Remove an obsolete server hint without touching any human choices."""
    if details.get("reconciliation") != "durable_job_server":
        return
    now = time.time()
    if details.get("ready_for_publication") is True:
        details["ready_for_publication"] = False
        details.pop("prepared_at", None)
        fc.execute(
            "UPDATE full_cycle_stages SET details_json=?,updated_at=? "
            "WHERE run_id=? AND stage='publication' AND status='pending'",
            (json.dumps(details, ensure_ascii=False), now, run_id),
        )
    if status == "ready_for_publication":
        fc.execute("UPDATE full_cycle_runs SET status='blocked',updated_at=? WHERE run_id=?", (now, run_id))


def _server_learning_retry(stage, now):
    if not stage or stage["status"] != "blocked":
        return False
    try:
        details = json.loads(stage["details_json"] or "{}")
        return (isinstance(details, dict)
                and details.get("reconciliation") == "durable_job_server"
                and details.get("recoverable") is True
                and now - float(stage["updated_at"] or 0.0) >= 60.0)
    except (TypeError, ValueError):
        return False


def _current_media_package(root, job, payload, result_path):
    """Validate the result against live files before advancing local stages."""
    try:
        if result_path.resolve().parent != paths(root)["results"].resolve():
            return None
        stamp = _media_report_stamp(result_path)
        result = json.loads(result_path.read_text(encoding="utf-8"))
        if (not isinstance(result, dict) or result.get("status") != "complete"
                or result.get("errors") or not result.get("dependency_signature")
                or not isinstance(result.get("completed_languages"), list)
                or not all(lang in result["completed_languages"] for lang in _MEDIA_LANGUAGES)):
            return None
        report_path = Path(payload["output_dir"]) / "multilingual_report.json"
        if Path(result["report_path"]).resolve() != report_path.resolve():
            return None
        identity = {key: result.get(key) for key in (
            "video_id", "video_path", "master_status", "master_path", "manifest_path", "dependency_signature",
        )}
        del result
        report_stamp = _media_report_stamp(report_path)
        current = _completed_multilingual_artifact_report(root, job)
        if (not current or identity["video_id"] != payload.get("video_id")
                or any(current.get(k) != v for k, v in identity.items())
                or _media_report_stamp(report_path) != report_stamp
                or _media_report_stamp(result_path) != stamp):
            return None
        # Retain the small fields used below, never the language segments.
        return {k: current.get(k) for k in (
            "master_path", "master_status", "master_warning", "publication_mode", "report_path",
        )}
    except (ValueError, OSError, TypeError, KeyError, AttributeError):
        return None


def _advance_post_multilingual_stages(root: Path, c: sqlite3.Connection) -> None:
    """Advance lightweight post-media stages without requiring Streamlit.

    Publication remains pending until the user's persisted publication gates
    explicitly authorize an external upload.
    """
    jobs=c.execute(
        "SELECT * FROM jobs WHERE kind='multilingual' AND state='complete' "
        "ORDER BY finished_at DESC,created_at DESC LIMIT 20"
    ).fetchall()
    seen_run_ids: set[str] = set()
    for row in jobs:
        job=dict(row)
        try:
            payload=json.loads(Path(str(job.get("payload_path") or "")).read_text(encoding="utf-8"))
            project_dir=Path(str(payload.get("project_dir") or ""))
            run_id=str(payload.get("run_id") or "")
            if run_id in seen_run_ids:
                continue
            # Newer active attempts supersede an older completed result.
            newer=c.execute(
                "SELECT job_id,state,payload_path FROM jobs WHERE kind='multilingual' "
                "AND created_at>? AND state IN ('queued','running') ORDER BY created_at DESC",
                (float(job.get("created_at") or 0.0),),
            ).fetchall()
            superseded=False
            unreadable_newer=""
            for candidate in newer:
                try:
                    cp=json.loads(Path(str(candidate["payload_path"] or "")).read_text(encoding="utf-8"))
                    if not isinstance(cp, dict):
                        raise ValueError("payload is not an object")
                except Exception as exc:
                    # A newer attempt we cannot read may be this run's
                    # replacement. Ignoring it used to let the older
                    # completed result advance and publish as current.
                    # Block instead, and record why below.
                    unreadable_newer=(
                        f"NEWER_JOB_PAYLOAD_UNREADABLE:{candidate['job_id']}:"
                        f"{type(exc).__name__}"
                    )
                    superseded=True
                    break
                if str(cp.get("run_id") or "")==run_id and str(candidate["state"] or "") in {"queued","running"}:
                    superseded=True; break
            seen_run_ids.add(run_id)
            fc_path=project_dir/"full_cycle.sqlite"
            if not (run_id and fc_path.is_file()):
                continue
            fc = _open_full_cycle(fc_path)
            fc.row_factory = sqlite3.Row
            # Avoid holding a write lock during media and dependency checks.
            initial_version = fc.execute("PRAGMA data_version").fetchone()[0]
            run_row = fc.execute("SELECT status FROM full_cycle_runs WHERE run_id=?", (run_id,)).fetchone()
            if run_row is None or str(run_row["status"] or "").casefold() in _CLOSED_RUNS | {"paused"}:
                fc.close()
                continue
            stages = {v["stage"]: v for v in fc.execute(
                "SELECT stage,status,details_json,updated_at FROM full_cycle_stages WHERE run_id=?", (run_id,)
            )}
            publication = stages.get("publication")
            multi = stages.get("multilingual_media")
            if not publication or publication["status"] != "pending":
                fc.close()
                continue
            publication_details = json.loads(publication["details_json"] or "{}")
            if not isinstance(publication_details, dict):
                fc.close()
                continue
            try:
                owner = json.loads(multi["details_json"] or "{}").get("job_id") if multi else None
            except (ValueError, AttributeError):
                owner = None
            before_media = _LOCAL_STAGES - {"learning", "final_validation"}
            learning_retry = _server_learning_retry(stages.get("learning"), time.time())
            ready = (not superseded and owner == job["job_id"]
                     and _LOCAL_STAGES <= stages.keys()
                     and run_row["status"] in {"running", "pending", "ready_for_publication"}
                     and all(stages[k]["status"] == "complete" for k in before_media)
                     and stages["final_validation"]["status"] in {"pending", "complete"}
                     and (learning_retry or stages["learning"]["status"] in {"pending", "complete"}))
            result_path = Path(str(job.get("result_path") or ""))
            report = _current_media_package(root, job, payload, result_path) if ready else None
            fc.execute("BEGIN IMMEDIATE")
            if fc.execute("PRAGMA data_version").fetchone()[0] != initial_version:
                # An edit or manual decision intervened. Re-read on the next poll.
                fc.close()
                continue
            if report is None:
                if unreadable_newer:
                    blocked=dict(publication_details)
                    blocked.update({
                        "ready_for_publication": False,
                        "blocked_reason": unreadable_newer,
                        "reconciliation": "durable_job_server",
                    })
                    blocked.pop("prepared_at", None)
                    if blocked != publication_details:
                        fc.execute(
                            "UPDATE full_cycle_stages SET details_json=?,updated_at=? "
                            "WHERE run_id=? AND stage='publication' AND status='pending'",
                            (json.dumps(blocked, ensure_ascii=False), time.time(), run_id),
                        )
                    publication_details=blocked
                _withdraw_media_readiness(fc, run_id, run_row["status"], publication_details)
                fc.commit()
                fc.close()
                continue

            now=time.time()
            master_path=Path(str(report.get("master_path") or ""))
            master_ready = bool(report.get("master_status") == "ready"
                                and master_path.is_file() and master_path.stat().st_size > 0)
            publication_mode=str(
                report.get("publication_mode")
                or ("multilingual_master" if master_ready else "separate_language_videos")
            )

            validation=fc.execute(
                "SELECT status FROM full_cycle_stages WHERE run_id=? AND stage='final_validation'",
                (run_id,)
            ).fetchone()
            if validation is not None and str(validation["status"] or "") not in ("complete","cancelled"):
                validation_details={
                    "file_exists":master_ready,
                    "non_empty":master_ready,
                    "language_count":3,
                    "master_status":str(report.get("master_status") or ("ready" if master_ready else "missing")),
                    "master_warning":str(report.get("master_warning") or ""),
                    "reconciliation":"durable_job_server",
                    "publication_mode":publication_mode,
                }
                validation_artifacts={
                    "final_video_path":str(master_path) if master_ready else "",
                    "size_bytes":int(master_path.stat().st_size) if master_ready else 0,
                    "publication_mode":publication_mode,
                    "report_path":str(report.get("report_path") or result_path),
                }
                # Same semantics as the existing UI: a complete multilingual
                # package is valid even when low disk caused the optional MKV
                # master to be skipped and separate-language videos are used.
                fc.execute(
                    "UPDATE full_cycle_stages SET status='complete',error='',details_json=?,artifacts_json=?,"
                    "started_at=COALESCE(started_at,?),updated_at=?,attempts=CASE WHEN attempts<1 THEN 1 ELSE attempts END "
                    "WHERE run_id=? AND stage='final_validation'",
                    (
                        json.dumps(validation_details,ensure_ascii=False,default=str),
                        json.dumps(validation_artifacts,ensure_ascii=False,default=str),
                        now,now,run_id,
                    ),
                )

            learning=fc.execute(
                "SELECT status FROM full_cycle_stages WHERE run_id=? AND stage='learning'",
                (run_id,)
            ).fetchone()
            if learning is not None and str(learning["status"] or "") not in ("complete","cancelled"):
                try:
                    from novelfinder.config import SETTINGS
                    from novelfinder.services.evolutionary_memory import EvolutionaryMemory
                    analysis_result={}
                    analysis_path=project_dir/"result.json"
                    if analysis_path.is_file():
                        loaded=json.loads(analysis_path.read_text(encoding="utf-8-sig"))
                        if isinstance(loaded,dict): analysis_result=loaded
                    memory=EvolutionaryMemory(Path(SETTINGS.evolutionary_memory_path))
                    learning_analysis=memory.ingest_analysis_result(
                        analysis_result, source="full_cycle_multilingual"
                    )
                    export_path=project_dir/"evolutionary_memory_export.json"
                    memory.export_json(export_path)
                    learning_details={
                        **dict(learning_analysis or {}),
                        **dict(memory.summary() or {}),
                        "reconciliation":"durable_job_server",
                        "memory_first":True,
                        "multilingual":True,
                    }
                    fc.execute(
                        "UPDATE full_cycle_stages SET status='complete',error='',details_json=?,artifacts_json=?,"
                        "started_at=COALESCE(started_at,?),updated_at=?,attempts=CASE WHEN attempts<1 THEN 1 ELSE attempts END "
                        "WHERE run_id=? AND stage='learning'",
                        (
                            json.dumps(learning_details,ensure_ascii=False,default=str),
                            json.dumps({"memory_export_path":str(export_path)},ensure_ascii=False),
                            now,now,run_id,
                        ),
                    )
                except Exception as exc:
                    fc.execute(
                        "UPDATE full_cycle_stages SET status='blocked',error=?,details_json=?,"
                        "started_at=COALESCE(started_at,?),updated_at=?,attempts=CASE WHEN attempts<1 THEN 1 ELSE attempts END "
                        "WHERE run_id=? AND stage='learning'",
                        (
                            f"{type(exc).__name__}: {exc}"[:2000],
                            json.dumps({"reconciliation":"durable_job_server","recoverable":True},ensure_ascii=False),
                            now,now,run_id,
                        ),
                    )

            # Publication is an external side effect. Mark readiness but never
            # upload automatically merely because local production finished.
            complete = {v["stage"] for v in fc.execute(
                "SELECT stage FROM full_cycle_stages WHERE run_id=? AND status='complete'", (run_id,)
            )}
            if not _LOCAL_STAGES <= complete:
                _withdraw_media_readiness(fc, run_id, run_row["status"], publication_details)
                fc.commit()
                fc.close()
                continue
            updated = dict(publication_details)
            updated.update({
                "ready_for_publication": True,
                "awaiting_user_gate": True,
                "external_side_effect_performed": False,
                "publication_mode": publication_mode,
                "multilingual_report_path": str(report.get("report_path") or result_path),
                "reconciliation": "durable_job_server",
            })
            if updated != publication_details:
                updated["prepared_at"] = now
                fc.execute(
                    "UPDATE full_cycle_stages SET details_json=?,updated_at=? "
                    "WHERE run_id=? AND stage='publication' AND status='pending'",
                    (json.dumps(updated, ensure_ascii=False), now, run_id),
                )
            if run_row["status"] != "ready_for_publication":
                fc.execute(
                    "UPDATE full_cycle_runs SET status='ready_for_publication',updated_at=? WHERE run_id=?",
                    (now, run_id),
                )
            fc.commit(); fc.close()
        except Exception:
            try: fc.close()
            except Exception: pass


def _stale_heartbeat_seconds() -> float:
    try:
        value=float(os.environ.get("NOVELFINDER_DURABLE_STALE_HEARTBEAT_SECONDS") or STALE_HEARTBEAT_SECONDS)
    except (TypeError, ValueError):
        value=float(STALE_HEARTBEAT_SECONDS)
    return max(60.0, value)


def _recover_orphans(root: Path, c: sqlite3.Connection) -> None:
    rows=c.execute("SELECT * FROM jobs WHERE state='running'").fetchall()
    now=time.time()
    stale_after=_stale_heartbeat_seconds()
    for row in rows:
        pid=int(row["worker_pid"] or 0)
        if pid and _pid_alive(pid):
            # A live PID whose recorded identity no longer matches is a
            # reused PID, not our worker: fall through to lost-worker
            # recovery (never forge a pause ack). Identity None (legacy /
            # unverifiable) preserves the live worker below.
            from novelfinder.services import durable_job_control as _control_module
            try:
                _identity = _control_module.identity_matches(root, dict(row))
            except Exception:
                _identity = None
            if _identity is not False:
                _refresh_running_job(row,c)
                fresh=c.execute("SELECT * FROM jobs WHERE job_id=?", (row["job_id"],)).fetchone()
                if not fresh or fresh["state"] != "running" or fresh["worker_pid"] != row["worker_pid"]:
                    continue
                heartbeat=float(fresh["heartbeat_at"] or 0.0)
                updated=float(fresh["updated_at"] or 0.0)
                # Stuck = worker alive but neither heartbeating nor making
                # progress the server can observe, for the whole threshold.
                if heartbeat and now-heartbeat > stale_after and now-updated > stale_after:
                    # Pause for human review; never kill a live worker and
                    # never requeue under it. The guards make this a no-op
                    # if the worker woke up between the read and the write.
                    c.execute(
                        "UPDATE jobs SET state='paused',worker_pid=0,message=?,error=?,updated_at=? "
                        "WHERE job_id=? AND state='running' AND worker_pid IS ? "
                        "AND heartbeat_at IS ? AND updated_at IS ?",
                        ("Worker vivo sem heartbeat nem progresso; pausado para revisao. "
                         "Confira o processo antes de retomar.",
                         "WORKER_HEARTBEAT_STALE", now,
                         row["job_id"], row["worker_pid"],
                         fresh["heartbeat_at"], fresh["updated_at"]),
                    )
                continue
        # Re-read after checking the process: the user may have paused, the
        # worker may have finished, or another worker may now own this job.
        fresh = c.execute("SELECT * FROM jobs WHERE job_id=?", (row["job_id"],)).fetchone()
        if not fresh or fresh["state"] != "running" or fresh["worker_pid"] != row["worker_pid"]:
            continue
        row = fresh
        if row["pause_requested_at"] is not None:
            c.execute(
                "UPDATE jobs SET state='paused',worker_pid=0,message=?,updated_at=?,heartbeat_at=?,"
                "finished_at=NULL,error='PAUSE_CHECKPOINT_ACK_MISSING' WHERE job_id=? AND state='running' "
                "AND worker_pid IS ? AND pause_requested_at IS ? AND pause_acknowledged_at IS NULL",
                ("Processo encerrado sem confirmar a pausa. Confira o ponto salvo antes de retomar.",
                 now, now, row["job_id"], row["worker_pid"], row["pause_requested_at"]),
            )
            continue
        attempts = int(row["recovery_attempts"] or 0)
        if str(row["kind"]) == "dubbing":
            try:
                payload = json.loads(Path(str(row["payload_path"])).read_text(encoding="utf-8"))
                _validate_dubbing_review_payload(payload)
            except Exception as exc:
                c.execute(
                    "UPDATE jobs SET state='failed',worker_pid=0,message=?,error=?,updated_at=?,finished_at=? WHERE job_id=? AND state='running' AND worker_pid IS ? AND pause_requested_at IS NULL",
                    ("Retomada recusada: autorização semântica inválida.", f"{type(exc).__name__}: {exc}"[:2000], now, now, row["job_id"],row["worker_pid"]),
                )
                continue
        if attempts >= MAX_ORPHAN_RECOVERIES:
            c.execute(
                "UPDATE jobs SET state='failed',worker_pid=0,message=?,error=?,updated_at=?,finished_at=? WHERE job_id=? AND state='running' AND worker_pid IS ? AND pause_requested_at IS NULL",
                ("Limite de recuperação automática atingido.", "ORPHAN_RECOVERY_LIMIT_REACHED", now, now, row["job_id"],row["worker_pid"]),
            )
            continue
        c.execute(
            "UPDATE jobs SET state='queued',worker_pid=0,message=?,updated_at=?,heartbeat_at=NULL,recovery_attempts=? WHERE job_id=? AND state='running' AND worker_pid IS ? AND pause_requested_at IS NULL",
            ("Worker perdido; retomada limitada a partir dos checkpoints.", now, attempts + 1, row["job_id"],row["worker_pid"]),
        )
    c.commit()

def _open_full_cycle(path: Path) -> sqlite3.Connection:
    """Open a project full_cycle.sqlite without giving up on a busy writer.

    These databases are also written by the Streamlit UI and workers; a 3 s
    timeout used to surface as an OperationalError that aborted the cycle.
    """
    delay = 0.05
    last_exc: Exception | None = None
    for _attempt in range(3):
        try:
            fc = sqlite3.connect(str(path), timeout=10.0)
            fc.row_factory = sqlite3.Row
            fc.execute("PRAGMA busy_timeout=10000")
            return fc
        except sqlite3.OperationalError as exc:
            last_exc = exc
            time.sleep(delay + (0.05 * (int(time.time() * 1000) % 5)) / 100)
            delay = min(0.3, delay * 2)
    raise last_exc if last_exc is not None else sqlite3.OperationalError(str(path))


def _spawn_worker(root: Path, job_id: str) -> int:
    py = root / "venv" / "Scripts" / "python.exe"
    exe = str(py if py.is_file() else Path(sys.executable))
    flags = getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0) | getattr(subprocess,"CREATE_NO_WINDOW",0)
    # Keep the worker's output: a worker that dies before binding its PID
    # (import error, locked DB) used to vanish into DEVNULL, and the job only
    # showed ORPHAN_RECOVERY_LIMIT_REACHED with no cause.
    log_path = root / "data" / "job_server" / "logs" / f"worker-{job_id}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if log_path.is_file() and log_path.stat().st_size > 5 * 1024 * 1024:
            log_path.write_bytes(b"")
    except OSError:
        pass
    with open(log_path, "ab") as log:
        proc=subprocess.Popen(
            [exe,"-m","novelfinder.services.durable_job_worker","--root",str(root),"--job-id",job_id],
            cwd=str(root),stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
            creationflags=flags,close_fds=False,
        )
    return int(proc.pid)

def _wake_waiting_render_jobs(c: sqlite3.Connection, root: Path | None = None) -> None:
    now = time.time()
    rows = c.execute("SELECT * FROM jobs WHERE state='waiting_resource' AND resource_retry_at<=?", (now,)).fetchall()
    for row in rows:
        if str(row["kind"]) == "translation":
            resource_wait_message = ""
            try:
                from filelock import FileLock, Timeout
                from novelfinder.services.translation_auto_judge import local_inference_lock_path
                from novelfinder.services.translation_review_resources import (
                    available_review_memory_gib, review_memory_ready,
                )
                if not review_memory_ready(available_review_memory_gib()):
                    resource_wait_message = "Aguardando RAM livre para avaliação semântica; checkpoint preservado."
                else:
                    lease_path = local_inference_lock_path(root)
                    lease_path.parent.mkdir(parents=True, exist_ok=True)
                    lease = FileLock(str(lease_path), timeout=0)
                    try:
                        lease.acquire()
                    except Timeout:
                        resource_wait_message = "Avaliador local em uso; checkpoint preservado e retomada automática ativa."
                    else:
                        lease.release()
            except Exception:
                resource_wait_message = "Aguardando confirmação de recursos do avaliador local; checkpoint preservado."
            if resource_wait_message:
                c.execute(
                    "UPDATE jobs SET resource_retry_at=?,updated_at=?,heartbeat_at=?,message=? WHERE job_id=? AND state='waiting_resource' AND resource_retry_at IS ?",
                    (now + 60.0, now, now, resource_wait_message, row["job_id"], row["resource_retry_at"]),
                )
                continue
        elif now - float(row["resource_wait_started_at"] or now) >= MAX_RENDER_RESOURCE_WAIT_SECONDS:
            c.execute(
                "UPDATE jobs SET state='failed',finished_at=?,updated_at=?,error=? WHERE job_id=? AND state='waiting_resource' AND resource_retry_at IS ?",
                (now,now,"RENDER_RESOURCE_WAIT_TIMEOUT",row["job_id"],row["resource_retry_at"]),
            )
            continue
        if str(row["kind"]) == "dubbing":
            try:
                payload = json.loads(Path(str(row["payload_path"])).read_text(encoding="utf-8"))
                _validate_dubbing_review_payload(payload)
            except Exception as exc:
                c.execute(
                    "UPDATE jobs SET state='failed',finished_at=?,updated_at=?,error=? WHERE job_id=? AND state='waiting_resource' AND resource_retry_at IS ?",
                    (now,now,f"RENDER_REVIEW_CHANGED:{type(exc).__name__}",row["job_id"],row["resource_retry_at"]),
                )
                continue
        c.execute(
            "UPDATE jobs SET state='queued',updated_at=?,resource_retry_at=NULL,"
            "message='Recursos disponiveis. Retomada na fila.' "
            "WHERE job_id=? AND state='waiting_resource' AND resource_retry_at IS ? AND pause_requested_at IS NULL",
            (now, row["job_id"], row["resource_retry_at"]),
        )
    c.commit()


_MEMORY_PAUSE_REASON_PREFIXES = (
    "memoria livre abaixo do limite aprovado de 5 gib",
    "memoria livre indisponivel; pausa segura solicitada",
    "memoria livre caiu abaixo do limite aprovado de 5 gib; pausar cooperativamente",
)
_MEMORY_RESUME_STABLE_SECONDS = 10.0
_MEMORY_RECOVERY_SINCE: dict[str, float] = {}
_MEMORY_REVIEW_RETRY_AFTER: dict[str, float] = {}


def _wake_memory_paused_dubbing_job(c: sqlite3.Connection) -> int:
    """Resume one acknowledged, resource-paused local TTS job after RAM recovers."""
    from novelfinder.services import dubbing_memory_policy as memory
    from novelfinder.services.dubbing_memory_policy import MIN_FREE_MEMORY_GIB

    free = memory.available_memory_gib()
    if free is None or not math.isfinite(free) or free < MIN_FREE_MEMORY_GIB:
        _MEMORY_RECOVERY_SINCE.clear()
        return 0
    if c.execute(
        "SELECT 1 FROM jobs WHERE state IN ('queued','running','waiting_resource') LIMIT 1"
    ).fetchone():
        _MEMORY_RECOVERY_SINCE.clear()
        return 0
    now_monotonic = time.monotonic()
    rows = c.execute(
        "SELECT * FROM jobs WHERE state='paused' AND kind='dubbing' "
        "AND lower(execution_policy)='local_tts_only' "
        "AND pause_requested_at IS NOT NULL AND pause_acknowledged_at IS NOT NULL "
        "ORDER BY updated_at DESC LIMIT 20"
    ).fetchall()
    for row in rows:
        job_id = str(row["job_id"])
        reason = str(row["pause_reason"] or "").strip().casefold()
        if not any(reason.startswith(prefix) for prefix in _MEMORY_PAUSE_REASON_PREFIXES):
            continue
        recovered_since = _MEMORY_RECOVERY_SINCE.setdefault(job_id, now_monotonic)
        if now_monotonic - recovered_since < _MEMORY_RESUME_STABLE_SECONDS:
            continue
        last_review = _MEMORY_REVIEW_RETRY_AFTER.get(job_id, 0.0)
        if now_monotonic < last_review:
            continue
        _MEMORY_REVIEW_RETRY_AFTER[job_id] = now_monotonic + 60.0
        try:
            payload = json.loads(Path(str(row["payload_path"] or "")).read_text(encoding="utf-8"))
            _validate_dubbing_review_payload(payload)
            progress = max(0.0, min(1.0, float(row["progress"] or 0.0)))
        except Exception as exc:
            message = (
                "Retomada bloqueada pela revisao atual; checkpoint preservado. "
                f"{type(exc).__name__}: {str(exc)[:600]}"
            )
            blocked_at = time.time()
            c.execute(
                "UPDATE jobs SET message=?,updated_at=? WHERE job_id=? AND state='paused' "
                "AND pause_requested_at=? AND pause_acknowledged_at=? AND pause_reason=? AND message IS NOT ?",
                (
                    message[:1000], blocked_at, row["job_id"],
                    row["pause_requested_at"], row["pause_acknowledged_at"], row["pause_reason"], message[:1000],
                ),
            )
            c.commit()
            continue
        # Validation can take time. Both available RAM and the queue can change.
        free = memory.available_memory_gib()
        if free is None or not math.isfinite(free) or free < MIN_FREE_MEMORY_GIB:
            _MEMORY_RECOVERY_SINCE.clear()
            _MEMORY_REVIEW_RETRY_AFTER.pop(job_id, None)
            return 0
        now = time.time()
        cursor = c.execute(
            "UPDATE jobs SET state='queued',worker_pid=0,message=?,error='',progress=?,updated_at=?,"
            "heartbeat_at=NULL,finished_at=NULL,pause_requested_at=NULL,pause_acknowledged_at=NULL,pause_reason='' "
            "WHERE job_id=? AND state='paused' AND kind='dubbing' AND execution_policy='local_tts_only' "
            "AND pause_requested_at=? AND pause_acknowledged_at=? AND pause_reason=? "
            "AND NOT EXISTS (SELECT 1 FROM jobs WHERE state IN ('queued','running','waiting_resource'))",
            (
                f"RAM livre recuperada ({free:.1f} GiB); retomada automática pelo checkpoint preservado.",
                progress, now, row["job_id"], row["pause_requested_at"],
                row["pause_acknowledged_at"], row["pause_reason"],
            ),
        )
        _MEMORY_RECOVERY_SINCE.pop(job_id, None)
        _MEMORY_REVIEW_RETRY_AFTER.pop(job_id, None)
        c.commit()
        return int(cursor.rowcount == 1)
    return 0


def code_contract_sha256(code: Any) -> str:
    """Semantic fingerprint of one code object, independent of line numbers."""
    def constant(value: Any) -> dict[str, Any]:
        if isinstance(value, types.CodeType):
            return {"type": "code", "value": fields(value)}
        if isinstance(value, bytes):
            return {"type": "bytes", "value": value.hex()}
        if isinstance(value, tuple):
            return {"type": "tuple", "value": [constant(item) for item in value]}
        if isinstance(value, frozenset):
            items = [constant(item) for item in value]
            return {"type": "frozenset", "value": sorted(items, key=lambda item: json.dumps(item, sort_keys=True))}
        if isinstance(value, float):
            return {"type": "float", "value": value.hex()}
        if isinstance(value, complex):
            return {"type": "complex", "value": [value.real.hex(), value.imag.hex()]}
        if value is Ellipsis:
            return {"type": "ellipsis"}
        if value is None or type(value) in (bool, int, str):
            return {"type": type(value).__name__, "value": value}
        raise TypeError("UNSUPPORTED_CODE_CONSTANT:" + type(value).__name__)

    def fields(value: types.CodeType) -> dict[str, Any]:
        return {
            "name": value.co_name,
            "qualname": value.co_qualname,
            "argcount": value.co_argcount,
            "posonlyargcount": value.co_posonlyargcount,
            "kwonlyargcount": value.co_kwonlyargcount,
            "nlocals": value.co_nlocals,
            "stacksize": value.co_stacksize,
            "flags": value.co_flags,
            "bytecode": value.co_code.hex(),
            "exceptiontable": value.co_exceptiontable.hex(),
            "consts": [constant(item) for item in value.co_consts],
            "names": list(value.co_names),
            "varnames": list(value.co_varnames),
            "freevars": list(value.co_freevars),
            "cellvars": list(value.co_cellvars),
        }

    raw = json.dumps({"schema": "pycode-semantic-v1", "code": fields(code)},
                     ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def loaded_lineage_manifest() -> dict[str, Any]:
    """Attest loaded producers/helpers without opening a queue or running a cycle."""
    functions: dict[str, Any] = {
        "connect": connect,
        "submit": submit,
        "resume_job": resume_job,
        "_enqueue_fullcycle_multilingual": _enqueue_fullcycle_multilingual,
        "_recover_orphans": _recover_orphans,
        "loaded_lineage_manifest": loaded_lineage_manifest,
    }
    functions.update({
        "durable_job_lineage." + name: function
        for name, function in vars(_lineage).items()
        if isinstance(function, types.FunctionType) and function.__module__ == _lineage.__name__
    })
    return {
        "version": _lineage.LINEAGE_VERSION,
        "contract": "durable-job-lineage-v1",
        "identifier_patterns": {
            "cycle": _lineage.CYCLE_ID_PATTERN.pattern,
            "cycle_flags": _lineage.CYCLE_ID_PATTERN.flags,
            "job": _lineage.JOB_ID_PATTERN.pattern,
            "job_flags": _lineage.JOB_ID_PATTERN.flags,
        },
        "code_contract_sha256": {
            name: code_contract_sha256(function.__code__)
            for name, function in sorted(functions.items())
        },
    }


def cycle(root: Path) -> dict[str, Any]:
    c=connect(root)
    try:
        _recover_orphans(root,c)
        _wake_waiting_render_jobs(c, root)
        _reconcile_paused_multilingual_artifacts(root,c)
        _sync_runtime_activity(root,c)
        _sync_fullcycle_dubbing(root,c)
        _sync_fullcycle_multilingual(root,c)
        _sync_fullcycle_translation(root,c)
        _enqueue_fullcycle_multilingual(root,c)
        _advance_post_multilingual_stages(root,c)
        _wake_memory_paused_dubbing_job(c)
        active=c.execute("SELECT count(*) FROM jobs WHERE state='running'").fetchone()[0]
        started=[]
        while int(active) < MAX_WORKERS:
            row=c.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY created_at LIMIT 1").fetchone()
            if not row:
                break
            job_id=str(row["job_id"])
            if str(row["kind"] or "") == "dubbing" and str(row["execution_policy"] or "").casefold() == "local_tts_only":
                from novelfinder.services.dubbing_memory_policy import MIN_FREE_MEMORY_GIB, available_memory_gib
                free = available_memory_gib()
                if free is None or not math.isfinite(free) or free < MIN_FREE_MEMORY_GIB:
                    waiting = (
                        f"Aguardando {MIN_FREE_MEMORY_GIB:g} GiB de RAM livre para TTS local."
                        if free is not None else "Aguardando leitura confiavel da RAM livre para TTS local."
                    )
                    c.execute(
                        "UPDATE jobs SET message=? WHERE job_id=? AND state='queued' AND message<>?",
                        (waiting, job_id, waiting),
                    )
                    c.commit()
                    # Keep the voice job queued. Only a translation has a known
                    # lower admission threshold. Never skip other kinds of work.
                    from novelfinder.services.translation_review_resources import (
                        available_review_memory_gib, review_memory_ready,
                    )
                    if not review_memory_ready(free):
                        break
                    row = c.execute(
                        "SELECT * FROM jobs WHERE state='queued' "
                        "AND NOT (kind='dubbing' AND lower(execution_policy)='local_tts_only') "
                        "ORDER BY created_at, rowid LIMIT 1"
                    ).fetchone()
                    if not row or row["kind"] != "translation":
                        break
                    if not review_memory_ready(available_review_memory_gib()):
                        break
                    job_id = str(row["job_id"])

            # Shared inference lease held across claim, spawn and the
            # commit publishing state='running'; refused lease spawns nothing.
            from novelfinder.services import background_task_guard as _guard_module
            with _guard_module.shared_inference_lease(root) as _admitted:
                if not _admitted:
                    break
                now=time.time()
                claimed=c.execute(
                    "UPDATE jobs SET state='running',worker_pid=0,started_at=COALESCE(started_at,?),"
                    "progress=CASE WHEN kind='translation' AND resource_wait_attempts>0 THEN 0.0 "
                    "WHEN kind='translation' AND progress>=1.0 THEN 0.99 ELSE progress END,"
                    "updated_at=?,heartbeat_at=?,message=? WHERE job_id=? AND state='queued' "
                    "AND pause_requested_at IS NULL AND kind=? AND execution_policy=? "
                    "AND NOT EXISTS (SELECT 1 FROM jobs WHERE state='running')",
                    (now,now,now,"Worker persistente reservado; iniciando processo.",job_id,
                     row["kind"],row["execution_policy"]),
                ).rowcount
                c.commit()
                if claimed != 1:
                    break
                try:
                    pid=_spawn_worker(root,job_id)
                except Exception as exc:
                    failed_at=time.time()
                    c.execute(
                        "UPDATE jobs SET state='failed',worker_pid=0,message=?,error=?,updated_at=?,"
                        "heartbeat_at=?,finished_at=? WHERE job_id=? AND state='running' AND worker_pid=0",
                        (
                            "Falha ao iniciar o worker.", f"{type(exc).__name__}: {exc}"[:2000],
                            failed_at, failed_at, failed_at, job_id,
                        ),
                    )
                    c.commit()
                    continue
                now=time.time()
                c.execute(
                    "UPDATE jobs SET worker_pid=?,updated_at=?,heartbeat_at=?,message=? "
                    "WHERE job_id=? AND state='running' AND worker_pid=0",
                    (pid,now,now,"Worker persistente iniciado.",job_id),
                )
                c.commit()
                started.append({"job_id":job_id,"pid":pid})
                active+=1
        _sync_runtime_activity(root,c)
        _sync_fullcycle_dubbing(root,c)
        _sync_fullcycle_multilingual(root,c)
        _sync_fullcycle_translation(root,c)
        _advance_post_multilingual_stages(root,c)
        return {"active":int(active),"started":started}
    finally:
        c.close()

def daemon(root: Path) -> None:
    p=ensure_dirs(root)
    acquired, owner = _acquire_server_lock(root)
    if not acquired:
        # Another real daemon already owns this installation.
        return
    started = time.time()
    try:
        loaded_code = {
            "cycle_code_sha256": hashlib.sha256(marshal.dumps(cycle.__code__)).hexdigest(),
            "cycle_contract_sha256": code_contract_sha256(cycle.__code__),
            "admission_lease_version": "shared-local-inference-v1",
            "pause_protocol_version": "checkpoint-attempt-v2",
            "job_lineage_loaded_code": loaded_lineage_manifest(),
        }
        atomic_json(p["state"],{"version":VERSION,"pid":os.getpid(),"started_at":started,"heartbeat_at":time.time(),**loaded_code})
        consecutive_errors = 0
        last_error = ""
        while True:
            try:
                result=cycle(root)
                state={"version":VERSION,"pid":os.getpid(),"started_at":started,**loaded_code}
                state["active_workers"]=result["active"]
                state["heartbeat_at"]=time.time()
                atomic_json(p["state"],state)
                consecutive_errors = 0
                last_error = ""
            except Exception as exc:
                # Um ciclo que falha (SQLite locked, JSON invalido, OSError)
                # nao pode encerrar o daemon e parar a fila. Registra com
                # controle de repeticao e tenta de novo no proximo polling.
                # KeyboardInterrupt/SystemExit nao sao capturados aqui.
                consecutive_errors += 1
                signature = f"{type(exc).__name__}: {exc}"[:2000]
                if signature != last_error or consecutive_errors in {10, 100} or consecutive_errors % 100 == 0:
                    print(f"durable_job_server: erro no ciclo ({consecutive_errors} seguidos): {signature}",
                          file=sys.stderr, flush=True)
                    try:
                        atomic_json(p["state"],{"version":VERSION,"pid":os.getpid(),"started_at":started,
                            "heartbeat_at":time.time(),"last_cycle_error":signature,
                            "consecutive_cycle_errors":consecutive_errors})
                    except Exception:
                        pass
                last_error = signature
            # Bounded exponential backoff: a persistent failure (locked DB,
            # unreadable JSON) must not re-run the full cycle every 2 s.
            delay = POLL_SECONDS * (2 ** min(consecutive_errors, 5)) if consecutive_errors else POLL_SECONDS
            time.sleep(min(delay, 60.0))
    finally:
        _release_server_lock(root)

def main() -> int:
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--once",action="store_true")
    args=ap.parse_args()
    root=Path(args.root).resolve()
    if args.once:
        print(json.dumps(cycle(root),ensure_ascii=False))
        return 0
    daemon(root)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())



