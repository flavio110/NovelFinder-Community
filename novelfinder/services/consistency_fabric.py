from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import contextlib
import hashlib
import json
import math
import os
import random
import shutil
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

VERSION = "A1.9.3"
ROOT = derive_project_root()
STATE_ROOT = ROOT / "data" / "state_intelligence"
LEDGER_DB = STATE_ROOT / "consistency_fabric.sqlite"
EVENTS_JSONL = STATE_ROOT / "consistency_fabric_events.jsonl"
QUARANTINE_ROOT = ROOT / "data" / "quarantine" / "consistency_fabric"

try:
    from novelfinder.services.atomic_state_io import (
        AtomicStateBusy,
        atomic_json_write,
        named_file_lock,
    )
except Exception:
    class AtomicStateBusy(RuntimeError):
        pass

    @contextlib.contextmanager
    def named_file_lock(name: str, *, timeout: float = policy_site_value('legacy.novelfinder.services.consistency_fabric.named_file_lock.timeout.L36', 'site_ef6eca8e11930424a9b9f6e0'), fail_soft: bool = False):
        yield True

    def atomic_json_write(path, data, *, timeout=policy_site_value('legacy.novelfinder.services.consistency_fabric.atomic_json_write.timeout.L39', 'site_117f42982ef7335e5dfdf2a1'), fail_soft=False, indent=2):
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name("." + p.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=indent) + "\n", encoding="utf-8")
            json.loads(tmp.read_text(encoding="utf-8"))
            os.replace(tmp, p)
            return p
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass


@dataclass(frozen=True)
class WriteResult:
    requested_path: str
    published_path: str
    domain: str
    critical: bool
    elapsed_ms: float
    sidecar: bool
    sha256: str
    ok: bool
    error: str = ""


_LOCK = threading.RLock()
_CONTENTION_EWMA: dict[str, float] = policy_site_value('legacy.novelfinder.services.consistency_fabric._CONTENTION_EWMA.L70', 'site_493b984eae3bbccc20aa8f4e')
ALPHA = 0.22
PHI = (1.0 + math.sqrt(5.0)) / 2.0


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _ewma(domain: str, sample: float) -> float:
    with _LOCK:
        previous = _CONTENTION_EWMA.get(domain, 0.0)
        value = ALPHA * float(sample) + (1.0 - ALPHA) * previous
        _CONTENTION_EWMA[domain] = value
        return value


def adaptive_delay(attempt: int, *, domain: str = "default", base: float = 0.012, cap: float = policy_site_value('legacy.novelfinder.services.consistency_fabric.adaptive_delay.cap.L91', 'site_6ed99b250c45bd6e8118475a')) -> float:
    """
    Damped retry law.
    Golden-ratio growth avoids synchronized powers-of-two retry waves.
    EWMA contention acts like damping: the noisier the shared resource,
    the more the next retry is spread in time.
    """
    pressure = _CONTENTION_EWMA.get(domain, 0.0)
    deterministic = base * (PHI ** max(0, int(attempt))) * (1.0 + min(4.0, pressure))
    jitter = random.uniform(0.0, max(base, deterministic * 0.23))
    return min(cap, deterministic + jitter)


def _connect_ledger() -> sqlite3.Connection:
    STATE_ROOT.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(LEDGER_DB, timeout=15.0, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=12000")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS state_events(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            event_id TEXT NOT NULL UNIQUE,
            domain TEXT NOT NULL,
            kind TEXT NOT NULL,
            path TEXT,
            revision INTEGER,
            payload_json TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS state_revisions(
            path TEXT PRIMARY KEY,
            revision INTEGER NOT NULL,
            updated_at REAL NOT NULL,
            sha256 TEXT,
            domain TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS contention_metrics(
            domain TEXT PRIMARY KEY,
            ewma REAL NOT NULL,
            last_elapsed_ms REAL NOT NULL,
            updated_at REAL NOT NULL
        )
    """)
    return conn


def sqlite_transaction(
    db_path: str | Path,
    *,
    timeout: float = policy_site_value('legacy.novelfinder.services.consistency_fabric.sqlite_transaction.timeout.L145', 'site_efb2b6fc17d89bd60634bd2a'),
    retries: int = 8,
    immediate: bool = True,
) -> Iterator[sqlite3.Connection]:
    """
    Context manager for state DB mutations. Each caller owns its connection;
    WAL + busy_timeout + bounded, damped retry prevents 'database is locked'
    from being treated as project corruption.
    """
    @contextlib.contextmanager
    def _tx():
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=max(1.0, timeout), isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute(f"PRAGMA busy_timeout={int(max(1000, timeout * 1000))}")
            last = None
            for attempt in range(max(1, retries)):
                try:
                    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
                    last = None
                    break
                except sqlite3.OperationalError as exc:
                    last = exc
                    if "locked" not in str(exc).casefold() and "busy" not in str(exc).casefold():
                        raise
                    _ewma("sqlite", 1.0)
                    time.sleep(adaptive_delay(attempt, domain="sqlite"))
            if last is not None:
                raise last
            try:
                yield conn
                conn.execute("COMMIT")
                _ewma("sqlite", 0.0)
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
        finally:
            conn.close()
    return _tx()


def _next_revision(path: Path, domain: str, sha: str = "") -> int:
    key = str(path.resolve()).casefold()
    for attempt in range(8):
        try:
            with sqlite_transaction(LEDGER_DB, timeout=12.0, retries=8) as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS state_revisions(
                        path TEXT PRIMARY KEY,
                        revision INTEGER NOT NULL,
                        updated_at REAL NOT NULL,
                        sha256 TEXT,
                        domain TEXT
                    )
                """)
                row = conn.execute("SELECT revision FROM state_revisions WHERE path=?", (key,)).fetchone()
                revision = int(row[0] if row else 0) + 1
                conn.execute(
                    """INSERT INTO state_revisions(path,revision,updated_at,sha256,domain)
                       VALUES(?,?,?,?,?)
                       ON CONFLICT(path) DO UPDATE SET
                         revision=excluded.revision,
                         updated_at=excluded.updated_at,
                         sha256=excluded.sha256,
                         domain=excluded.domain""",
                    (key, revision, time.time(), sha, domain),
                )
            return revision
        except sqlite3.OperationalError:
            time.sleep(adaptive_delay(attempt, domain="ledger"))
    return int(time.time() * 1000)


def _record_event(domain: str, kind: str, path: Path | None, revision: int | None, payload: dict[str, Any]) -> None:
    event_id = uuid.uuid4().hex
    row = dict(payload)
    row.update({
        "event_id": event_id,
        "version": VERSION,
        "timestamp": time.time(),
        "domain": domain,
        "kind": kind,
        "path": str(path) if path is not None else "",
        "revision": revision,
    })
    # SQLite ledger is preferred, JSONL is independent forensic lineage.
    try:
        with sqlite_transaction(LEDGER_DB, timeout=10.0, retries=7) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS state_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    event_id TEXT NOT NULL UNIQUE,
                    domain TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    path TEXT,
                    revision INTEGER,
                    payload_json TEXT NOT NULL
                )
            """)
            conn.execute(
                "INSERT OR IGNORE INTO state_events(ts,event_id,domain,kind,path,revision,payload_json) VALUES(?,?,?,?,?,?,?)",
                (time.time(), event_id, domain, kind, str(path or ""), revision, json.dumps(row, ensure_ascii=False)),
            )
    except Exception:
        pass
    try:
        append_jsonl(EVENTS_JSONL, row, domain="fabric_events", critical=False, record=False)
    except Exception:
        pass


def append_jsonl(
    path: str | Path,
    row: dict[str, Any],
    *,
    domain: str = "events",
    critical: bool = True,
    record: bool = True,
) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    key = "jsonl:" + str(target.resolve()).casefold()
    started = time.perf_counter()
    try:
        with named_file_lock(key, timeout=10.0, fail_soft=not critical) as acquired:
            if not acquired:
                raise AtomicStateBusy("jsonl_lock_deferred")
            with target.open("ab", buffering=0) as stream:
                stream.write(payload)
                os.fsync(stream.fileno())
        _ewma(domain, 0.0)
        if record:
            _record_event(domain, "jsonl_append", target, None, {"bytes": len(payload)})
        return target
    except Exception as exc:
        _ewma(domain, 1.0)
        if critical:
            raise
        side = target.with_name(target.name + ".deferred." + uuid.uuid4().hex[:12])
        side.write_bytes(payload)
        return side
    finally:
        elapsed = (time.perf_counter() - started) * 1000.0
        try:
            conn = _connect_ledger()
            conn.execute(
                """INSERT INTO contention_metrics(domain,ewma,last_elapsed_ms,updated_at)
                   VALUES(?,?,?,?)
                   ON CONFLICT(domain) DO UPDATE SET
                     ewma=excluded.ewma,last_elapsed_ms=excluded.last_elapsed_ms,updated_at=excluded.updated_at""",
                (domain, _CONTENTION_EWMA.get(domain, 0.0), elapsed, time.time()),
            )
            conn.close()
        except Exception:
            pass


def write_state_json(
    path: str | Path,
    data: Any,
    *,
    domain: str = "state",
    critical: bool = True,
    envelope: bool = False,
) -> Path:
    target = Path(path)
    started = time.perf_counter()
    requested = target
    try:
        payload = data
        if envelope and isinstance(data, dict):
            payload = dict(data)
            payload.setdefault("_consistency", {})
            if isinstance(payload["_consistency"], dict):
                payload["_consistency"].update({
                    "fabric_version": VERSION,
                    "writer_pid": os.getpid(),
                    "written_at": time.time(),
                })
        published = policy_dynamic_value('dyn_c390849c55ad94135b2d23b8', atomic_json_write(
            target,
            payload,
            timeout=10.0 if critical else 5.0,
            fail_soft=not critical,
            indent=2,
        ))
        published = policy_dynamic_value('dyn_d2e28178ab7eb07dbfaf354d', Path(published))
        sha = _sha256(published)
        revision = _next_revision(requested, domain, sha)
        _ewma(domain, 1.0 if published != policy_dynamic_value('dyn_860dc4a25ba9c39824423dbd', requested) else 0.0)
        _record_event(domain, "json_write", published, revision, {
            "requested_path": str(requested),
            "published_path": str(published),
            "sidecar": published != policy_dynamic_value('dyn_69762d9647b905a6ed337730', requested),
            "sha256": sha,
        })
        return published
    except Exception as exc:
        _ewma(domain, 1.0)
        _record_event(domain, "json_write_error", requested, None, {
            "error": f"{type(exc).__name__}: {exc}",
            "critical": critical,
        })
        if critical:
            raise
        return requested
    finally:
        elapsed = (time.perf_counter() - started) * 1000.0
        try:
            conn = _connect_ledger()
            conn.execute(
                """INSERT INTO contention_metrics(domain,ewma,last_elapsed_ms,updated_at)
                   VALUES(?,?,?,?)
                   ON CONFLICT(domain) DO UPDATE SET
                     ewma=excluded.ewma,last_elapsed_ms=excluded.last_elapsed_ms,updated_at=excluded.updated_at""",
                (domain, _CONTENTION_EWMA.get(domain, 0.0), elapsed, time.time()),
            )
            conn.close()
        except Exception:
            pass


def diagnostic_json(path: str | Path, data: Any, *, domain: str = "diagnostics") -> Path:
    """Diagnostics are evidence, never a reason to crash the application."""
    return write_state_json(path, data, domain=domain, critical=False, envelope=True)


def read_json_resilient(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    candidates = [target]
    if target.parent.is_dir():
        candidates.extend(sorted(
            target.parent.glob(target.stem + ".concurrent.*" + target.suffix),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:12])
    valid = []
    for p in candidates:
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                valid.append((p.stat().st_mtime, p, data))
        except Exception:
            continue
    if not valid:
        return {}
    valid.sort(key=lambda row: row[0], reverse=True)
    return valid[0][2]


TERMINAL = {"complete", "completed", "done", "success", "ready", "published"}
ACTIVE = {"running", "working", "active", "processing"}
FAILED = {"failed", "error", "blocked"}


def _status(value: Any) -> str:
    return str(value or "").strip().casefold()


def _artifact_fraction(value: dict[str, Any]) -> float:
    paths: list[str] = []
    def walk(obj: Any, key: str = "") -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = str(k).casefold()
                if isinstance(v, str) and (
                    kl.endswith("_path")
                    or kl in {"audio", "video", "srt", "subtitle", "manifest"}
                ):
                    paths.append(v)
                elif isinstance(v, (dict, list)):
                    walk(v, kl)
        elif isinstance(obj, list):
            for x in obj[:200]:
                if isinstance(x, (dict, list)):
                    walk(x, key)
    walk(value)
    if not paths:
        return 0.5
    checked = 0
    existing = 0
    for raw in paths[:40]:
        try:
            p = Path(raw)
        except Exception:
            continue
        checked += 1
        if p.is_file() and p.stat().st_size > 0:
            existing += 1
    return existing / max(1, checked)


def score_snapshot(snapshot: dict[str, Any], *, age_seconds: float = 0.0) -> float:
    status = _status(snapshot.get("status") or snapshot.get("state"))
    validity = 1.0
    completeness = 0.5
    if status in TERMINAL:
        completeness = 1.0
    elif status in ACTIVE:
        completeness = 0.58
    elif status in FAILED:
        completeness = 0.30

    progress = snapshot.get("progress_percent")
    if progress is None:
        progress = snapshot.get("progress")
    try:
        p = float(progress)
        if p > 1.0:
            p /= 100.0
        completeness = max(completeness, max(0.0, min(1.0, p)))
    except Exception:
        pass

    artifacts = _artifact_fraction(snapshot)
    recency = math.exp(-max(0.0, age_seconds) / (7.0 * 86400.0))
    explicit = 1.0 if status else 0.45
    score = (
        0.28 * validity
        + 0.30 * artifacts
        + 0.24 * completeness
        + 0.10 * recency
        + 0.08 * explicit
    )
    # Physics-style inertia: terminal states with physical artifacts resist
    # regression caused by a stale "running" checkpoint.
    if status in TERMINAL and artifacts >= 0.5:
        score += 0.12
    return max(0.0, min(1.0, score))


def reconcile_snapshots(
    snapshots: list[dict[str, Any]],
    *,
    current_index: int | None = None,
    hysteresis_margin: float = 0.12,
) -> dict[str, Any]:
    scored = []
    now = time.time()
    for idx, item in enumerate(snapshots):
        data = item.get("data") if isinstance(item.get("data"), dict) else item
        mtime = float(item.get("mtime") or now)
        score = score_snapshot(data, age_seconds=max(0.0, now - mtime))
        scored.append({
            "index": idx,
            "score": score,
            "status": _status(data.get("status") or data.get("state")),
            "source": item.get("source") or item.get("path") or f"snapshot:{idx}",
            "data": data,
        })
    if not scored:
        return {"winner": None, "scores": [], "reason": "no_snapshots"}

    best = max(scored, key=lambda row: row["score"])
    if current_index is not None and 0 <= current_index < len(scored):
        current = scored[current_index]
        if best["index"] != current_index and best["score"] < current["score"] + hysteresis_margin:
            best = current
            reason = "hysteresis_kept_current"
        else:
            reason = "candidate_exceeded_hysteresis"
    else:
        reason = "highest_evidence_score"

    # Never regress complete->running on weaker evidence.
    terminal_rows = [
        row for row in scored
        if row["status"] in TERMINAL and _artifact_fraction(row["data"]) >= 0.5
    ]
    if terminal_rows and best["status"] in ACTIVE:
        terminal_best = max(terminal_rows, key=lambda row: row["score"])
        if terminal_best["score"] + 0.03 >= best["score"]:
            best = terminal_best
            reason = "terminal_artifact_inertia"

    return {
        "winner": {k: v for k, v in best.items() if k != "data"},
        "winner_data": best["data"],
        "scores": [{k: v for k, v in row.items() if k != "data"} for row in scored],
        "reason": reason,
        "hysteresis_margin": hysteresis_margin,
    }


def plan_quarantine(root: str | Path, *, older_than_hours: float = 24.0) -> list[dict[str, Any]]:
    base = Path(root)
    if not base.is_dir():
        return []
    cutoff = time.time() - max(1.0, older_than_hours) * 3600.0
    patterns = ("*.tmp", "*.tmp.*", ".*.tmp.*", "*.partial", "*.part")
    found: dict[str, Path] = {}
    for pattern in patterns:
        for p in base.rglob(pattern):
            if p.is_file():
                found[str(p.resolve()).casefold()] = p
    out = []
    for p in found.values():
        try:
            stat = p.stat()
        except OSError:
            continue
        if stat.st_mtime >= cutoff:
            continue
        out.append({
            "path": str(p),
            "size": stat.st_size,
            "mtime": stat.st_mtime,
            "reason": "stale_temporary_state_artifact",
        })
    return sorted(out, key=lambda row: row["mtime"])


def quarantine_stale(root: str | Path, *, older_than_hours: float = 24.0) -> dict[str, Any]:
    plan = plan_quarantine(root, older_than_hours=older_than_hours)
    if not plan:
        return {"moved": [], "count": 0}
    stamp = time.strftime("%Y%m%d-%H%M%S")
    qroot = QUARANTINE_ROOT / stamp
    qroot.mkdir(parents=True, exist_ok=False)
    moved = []
    for row in plan:
        src = Path(row["path"])
        try:
            rel = src.resolve().relative_to(Path(root).resolve())
        except Exception:
            rel = Path(src.name)
        dest = qroot / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(src), str(dest))
            moved.append({"source": str(src), "quarantine": str(dest), "reason": row["reason"]})
        except OSError as exc:
            moved.append({"source": str(src), "error": f"{type(exc).__name__}:{exc}", "reason": row["reason"]})
    manifest = qroot / "quarantine_manifest.json"
    diagnostic_json(manifest, {"version": VERSION, "moved": moved}, domain="quarantine")
    return {"quarantine_root": str(qroot), "moved": moved, "count": len([x for x in moved if "quarantine" in x])}


# ============================================================================
# A1.9.4 - Writer Convergence Wave 1
# ============================================================================

def atomic_text_write(
    path: str | Path,
    text: str,
    *,
    domain: str = "text_state",
    critical: bool = False,
    encoding: str = "utf-8",
) -> Path:
    """
    Cross-session/process atomic text publisher.

    Unlike a fixed ``target.tmp`` protocol, every writer gets a unique
    staging file.  Publication is serialized by destination and retried with
    the Fabric's damped golden-ratio backoff.  Non-critical reports preserve
    a collision sidecar instead of taking down Streamlit.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = str(text).encode(encoding)
    key = "atomic_text:" + str(target.resolve()).casefold()
    started = time.perf_counter()

    try:
        with named_file_lock(
            key,
            timeout=10.0 if critical else 5.0,
            fail_soft=not critical,
        ) as acquired:
            if not acquired:
                raise AtomicStateBusy("text_writer_lock_deferred:" + str(target))

            temp = target.with_name(
                "."
                + target.name
                + ".tmp."
                + str(os.getpid())
                + "."
                + str(threading.get_ident())
                + "."
                + uuid.uuid4().hex
            )
            try:
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                fd = os.open(str(temp), flags, 0o600)
                try:
                    with os.fdopen(fd, "wb", closefd=False) as stream:
                        stream.write(payload)
                        stream.flush()
                        os.fsync(stream.fileno())
                finally:
                    try:
                        os.close(fd)
                    except OSError:
                        pass

                last = None
                for attempt in range(10):
                    try:
                        os.replace(str(temp), str(target))
                        last = None
                        break
                    except (PermissionError, OSError) as exc:
                        last = exc
                        _ewma(domain, 1.0)
                        time.sleep(adaptive_delay(attempt, domain=domain))
                if last is not None:
                    raise AtomicStateBusy(
                        "text_replace_exhausted:"
                        + str(target)
                        + ":"
                        + type(last).__name__
                        + ":"
                        + str(last)
                    )

                _ewma(domain, 0.0)
                sha = _sha256(target)
                revision = _next_revision(target, domain, sha)
                _record_event(
                    domain,
                    "text_write",
                    target,
                    revision,
                    {
                        "bytes": len(payload),
                        "sha256": sha,
                        "critical": bool(critical),
                    },
                )
                return target
            finally:
                if temp.exists():
                    try:
                        temp.unlink()
                    except OSError:
                        pass

    except Exception as exc:
        _ewma(domain, 1.0)
        _record_event(
            domain,
            "text_write_error",
            target,
            None,
            {
                "error": f"{type(exc).__name__}: {exc}",
                "critical": bool(critical),
            },
        )
        if critical:
            raise

        sidecar = target.with_name(
            target.stem
            + ".concurrent."
            + str(os.getpid())
            + "."
            + uuid.uuid4().hex[:12]
            + target.suffix
        )
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(str(sidecar), flags, 0o600)
        try:
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        return sidecar
    finally:
        elapsed = (time.perf_counter() - started) * 1000.0
        try:
            conn = _connect_ledger()
            conn.execute(
                """INSERT INTO contention_metrics(domain,ewma,last_elapsed_ms,updated_at)
                   VALUES(?,?,?,?)
                   ON CONFLICT(domain) DO UPDATE SET
                     ewma=excluded.ewma,
                     last_elapsed_ms=excluded.last_elapsed_ms,
                     updated_at=excluded.updated_at""",
                (
                    domain,
                    _CONTENTION_EWMA.get(domain, 0.0),
                    elapsed,
                    time.time(),
                ),
            )
            conn.close()
        except Exception:
            pass


def connect_sqlite_resilient(
    path: str | Path,
    *,
    timeout: float = policy_site_value('legacy.novelfinder.services.consistency_fabric.connect_sqlite_resilient.timeout.L756', 'site_3c100653e86e3d3fafc2742f'),
    factory: Any = sqlite3.Connection,
    uri: bool = False,
    row_factory: Any | None = None,
    wal: bool = True,
    synchronous: str = "NORMAL",
) -> sqlite3.Connection:
    """
    Compatibility connection for later SQLite convergence waves.

    A1.9.4 installs the primitive but does not mass-rewrite the 85 native
    connections.  Existing modules can migrate selectively after the refined
    audit proves which databases are multi-writer.
    """
    conn = sqlite3.connect(
        str(path),
        timeout=max(1.0, float(timeout)),
        factory=factory,
        uri=bool(uri),
    )
    if row_factory is not None:
        conn.row_factory = row_factory
    try:
        if wal and not uri:
            conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=" + str(synchronous))
        conn.execute(
            "PRAGMA busy_timeout="
            + str(int(max(1000.0, float(timeout) * 1000.0)))
        )
    except sqlite3.DatabaseError:
        # Some URI/read-only connections cannot change journal pragmas.
        pass
    return conn


def selftest() -> dict[str, Any]:
    from concurrent.futures import ThreadPoolExecutor
    import tempfile

    results: dict[str, Any] = {"version": VERSION}

    with tempfile.TemporaryDirectory(prefix="nf_a193_") as td:
        td = Path(td)
        jp = td / "state.json"

        errors = []
        def jw(i: int) -> None:
            try:
                write_state_json(jp, {"i": i}, domain="selftest_json", critical=True)
            except Exception as exc:
                errors.append(str(exc))

        with ThreadPoolExecutor(max_workers=16) as pool:
            list(pool.map(jw, range(160)))
        final = json.loads(jp.read_text(encoding="utf-8"))
        results["json_concurrency"] = not errors and isinstance(final, dict)
        results["json_errors"] = errors

        lp = td / "events.jsonl"
        def lw(i: int) -> None:
            append_jsonl(lp, {"i": i}, domain="selftest_jsonl", critical=True)
        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(lw, range(120)))
        lines = [json.loads(x) for x in lp.read_text(encoding="utf-8").splitlines() if x.strip()]
        results["jsonl_concurrency"] = len(lines) == 120 and len({x["i"] for x in lines}) == 120

        db = td / "state.sqlite"
        def sw(i: int) -> None:
            for attempt in range(8):
                try:
                    with sqlite_transaction(db, timeout=8.0, retries=8) as conn:
                        conn.execute("CREATE TABLE IF NOT EXISTS t(i INTEGER PRIMARY KEY, v TEXT)")
                        conn.execute("INSERT OR REPLACE INTO t(i,v) VALUES(?,?)", (i, str(i)))
                    return
                except sqlite3.OperationalError:
                    time.sleep(adaptive_delay(attempt, domain="selftest_sqlite"))
            raise RuntimeError("sqlite_selftest_exhausted")
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(sw, range(64)))
        conn = sqlite3.connect(db)
        count = conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        conn.close()
        results["sqlite_concurrency"] = count == 64
        results["sqlite_wal"] = str(mode).casefold() == "wal"

        artifact = td / "final.mp4"
        artifact.write_bytes(b"x" * 2048)
        complete = {
            "status": "complete",
            "video_path": str(artifact),
            "progress_percent": 100,
        }
        stale_running = {
            "status": "running",
            "progress_percent": 40,
        }
        rec = reconcile_snapshots([
            {"source": "final_mux", "data": complete, "mtime": time.time()-60},
            {"source": "old_checkpoint", "data": stale_running, "mtime": time.time()},
        ])
        results["terminal_inertia"] = rec.get("winner", {}).get("source") == "final_mux"

        tmp = td / "orphan.tmp.dead"
        tmp.write_text("x", encoding="utf-8")
        old = time.time() - 48 * 3600
        os.utime(tmp, (old, old))
        results["quarantine_plan"] = bool(plan_quarantine(td, older_than_hours=24))

    results["pass"] = all(
        bool(results.get(k))
        for k in (
            "json_concurrency",
            "jsonl_concurrency",
            "sqlite_concurrency",
            "sqlite_wal",
            "terminal_inertia",
            "quarantine_plan",
        )
    )
    return results


if __name__ == "__main__":
    print(json.dumps(selftest(), ensure_ascii=False, indent=2))

# BEGIN NOVELFINDER A1.9.16 ARTIFACT GROUP TRANSACTION PRIMITIVE
_NF_GROUP_TX_VERSION = "A1.9.16"
_NF_GROUP_TX_HARD_CRASH_CODE = 86
_NF_GROUP_TX_SYNC_FAILURE_CODE = 87
_NF_GROUP_TX_RESTORE_TIMEOUT = 30.0
_NF_GROUP_TX_TERMINAL_PHASES = {"COMMITTED", "ROLLED_BACK"}


class _NFArtifactGroupInjectedFailure(RuntimeError):
    pass


def _nf_group_tx_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def _nf_group_tx_sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _nf_group_tx_replace_with_retry(source: Path, target: Path, *, timeout: float = policy_site_value('legacy.novelfinder.services.consistency_fabric._nf_group_tx_replace_with_retry.timeout.L906', 'site_79f865fb717da7e6edad6f43')) -> None:
    deadline = time.monotonic() + max(0.25, float(timeout))
    delay = 0.015
    last: BaseException | None = None
    while True:
        try:
            os.replace(str(source), str(target))
            return
        except (PermissionError, OSError) as exc:
            last = exc
            if time.monotonic() >= deadline:
                raise AtomicStateBusy(
                    "artifact_group_replace_timeout:" + str(target)
                    + ":winerror=" + str(getattr(exc, "winerror", None))
                    + ":error=" + str(exc)
                ) from last
            time.sleep(delay)
            delay = min(0.35, delay * 1.7)


def _nf_group_tx_atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".nfgtmp." + uuid.uuid4().hex)
    raw = (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        with tmp.open("xb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        _nf_group_tx_replace_with_retry(tmp, path, timeout=8.0)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _nf_group_tx_stage_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())


def _nf_group_tx_restore_all(state: dict[str, Any]) -> None:
    for rec in state["artifacts"]:
        dest = Path(rec["destination"])
        if bool(rec["preexisting"]):
            backup = Path(rec["backup_path"])
            if not backup.is_file():
                raise RuntimeError("missing_backup:" + str(rec["key"]))
            # If rollback already restored this destination, avoid needlessly
            # replacing it again. Windows readers can deny a same-byte rename.
            expected = str(rec.get("preexisting_sha256") or "")
            if not expected or _nf_group_tx_sha256_file(backup) != expected:
                raise RuntimeError("backup_hash_mismatch:" + str(rec["key"]))
            if dest.is_file() and _nf_group_tx_sha256_file(dest) == expected:
                continue
            restore_tmp = dest.with_name(dest.name + ".nfrestore." + str(state["transaction_id"]))
            try:
                shutil.copy2(backup, restore_tmp)
                # Same window as the publish step: a reader that blocked the
                # publish is the one most likely to block the rollback too.
                _nf_group_tx_replace_with_retry(restore_tmp, dest, timeout=_NF_GROUP_TX_RESTORE_TIMEOUT)
            finally:
                # Recovery copies the backup again; a stale copy next to the live
                # artifact is only clutter (and was left behind for good before).
                try:
                    restore_tmp.unlink(missing_ok=True)
                except OSError:
                    pass
        elif dest.exists():
            dest.unlink()


def _nf_group_tx_restore_conflict_key(state: dict[str, Any]) -> str | None:
    for rec in state.get("artifacts", []):
        dest = Path(str(rec.get("destination") or ""))
        if not str(dest):
            return str(rec.get("key") or "unknown")
        if not dest.exists():
            continue
        if not dest.is_file():
            return str(rec.get("key") or "unknown")
        current = _nf_group_tx_sha256_file(dest)
        allowed = {str(rec.get("new_sha256") or "")}
        if bool(rec.get("preexisting")) and rec.get("preexisting_sha256"):
            allowed.add(str(rec.get("preexisting_sha256")))
        if current not in allowed:
            return str(rec.get("key") or "unknown")
    return None


def _nf_group_tx_cleanup_ephemeral(state: dict[str, Any]) -> None:
    # Path("") is Path("."): test the raw text, or a state without these fields
    # would be taken for the current directory (and rmtree would wipe it).
    for rec in state.get("artifacts", []):
        staged = str(rec.get("staged_path") or "").strip()
        try:
            if staged and Path(staged).is_file():
                Path(staged).unlink()
        except OSError:
            pass
        destination = str(rec.get("destination") or "").strip()
        if destination and state.get("transaction_id"):
            leftover = Path(destination)
            leftover = leftover.with_name(leftover.name + ".nfrestore." + str(state["transaction_id"]))
            try:
                leftover.unlink(missing_ok=True)
            except OSError:
                pass
    work_dir = str(state.get("work_dir") or "").strip()
    if work_dir and Path(work_dir).is_dir():
        shutil.rmtree(work_dir, ignore_errors=True)


def _nf_group_tx_new_generation_complete(state: dict[str, Any]) -> bool:
    artifacts = state.get("artifacts") or []
    if not artifacts:
        return False
    for rec in artifacts:
        dest = Path(str(rec["destination"]))
        if not dest.is_file():
            return False
        if _nf_group_tx_sha256_file(dest) != str(rec["new_sha256"]):
            return False
    marker = next((rec for rec in artifacts if str(rec.get("key")) == str(state.get("commit_marker"))), None)
    if not marker:
        return False
    marker_dest = Path(str(marker["destination"]))
    return marker_dest.is_file() and _nf_group_tx_sha256_file(marker_dest) == str(marker["new_sha256"])


def _nf_group_tx_lock_names(destinations: list[str]) -> list[str]:
    names = []
    for raw in sorted(set(str(x) for x in destinations), key=lambda x: x.casefold()):
        digest = hashlib.sha256(raw.casefold().encode("utf-8", errors="surrogatepass")).hexdigest()
        names.append("artifact-group-destination:" + digest)
    return names


def _nf_group_tx_lock_stack(destinations: list[str], *, timeout: float):
    stack = contextlib.ExitStack()
    try:
        for name in _nf_group_tx_lock_names(destinations):
            acquired = stack.enter_context(named_file_lock(name, timeout=max(1.0, float(timeout)), fail_soft=False))
            if acquired is False:
                raise AtomicStateBusy("artifact_group_lock_deferred")
        return stack
    except Exception:
        stack.close()
        raise


def _nf_group_tx_load_pending_overlap(
    journal_root: Path,
    destinations: list[str],
) -> list[tuple[Path, dict[str, Any]]]:
    wanted = {str(Path(x).resolve()).casefold() for x in destinations}
    out: list[tuple[Path, dict[str, Any]]] = []
    if not journal_root.is_dir():
        return out
    for journal_path in sorted(journal_root.glob("*.json"), key=lambda p: p.name.casefold()):
        try:
            state = json.loads(journal_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(state, dict) or str(state.get("primitive_version") or "") != _NF_GROUP_TX_VERSION:
            continue
        if str(state.get("phase") or "") in _NF_GROUP_TX_TERMINAL_PHASES:
            continue
        prior = {str(Path(str(x)).resolve()).casefold() for x in (state.get("destinations") or []) if str(x)}
        if wanted.intersection(prior):
            out.append((journal_path, state))
    return out


def _nf_group_tx_recover_state_locked(journal_path: Path, state: dict[str, Any]) -> dict[str, Any]:
    phase_before = str(state.get("phase") or "")
    if phase_before == "COMMITTED":
        _nf_group_tx_cleanup_ephemeral(state)
        return {"ok": True, "outcome": "COMMITTED", "phase_before": phase_before, "phase_after": "COMMITTED"}
    if phase_before == "ROLLED_BACK":
        _nf_group_tx_cleanup_ephemeral(state)
        return {"ok": True, "outcome": "ROLLED_BACK", "phase_before": phase_before, "phase_after": "ROLLED_BACK"}
    if _nf_group_tx_new_generation_complete(state):
        state["phase"] = "COMMITTED"
        state["recovery_result"] = "VALIDATED_COMPLETE_GENERATION"
        state["recovered_at"] = time.time()
        _nf_group_tx_atomic_json(journal_path, state)
        _nf_group_tx_cleanup_ephemeral(state)
        return {"ok": True, "outcome": "COMMITTED", "phase_before": phase_before, "phase_after": "COMMITTED"}
    conflict = _nf_group_tx_restore_conflict_key(state)
    if conflict is not None:
        raise RuntimeError("artifact_group_recovery_foreign_generation:" + conflict)
    _nf_group_tx_restore_all(state)
    state["phase"] = "ROLLED_BACK"
    state["recovery_result"] = "RESTORED_PRETRANSACTION_GENERATION"
    state["recovered_at"] = time.time()
    _nf_group_tx_atomic_json(journal_path, state)
    _nf_group_tx_cleanup_ephemeral(state)
    return {"ok": True, "outcome": "ROLLED_BACK", "phase_before": phase_before, "phase_after": "ROLLED_BACK"}


@contextlib.contextmanager
def _nf_group_tx_publish_lock_context(
    journal_root: Path,
    destinations: list[str],
    *,
    timeout: float,
):
    deadline = time.monotonic() + max(1.0, float(timeout))
    lock_destinations = list(destinations)
    for _attempt in range(6):
        pending = _nf_group_tx_load_pending_overlap(journal_root, destinations)
        for _jp, state in pending:
            lock_destinations.extend(str(x) for x in (state.get("destinations") or []) if str(x))
        lock_destinations = sorted(set(lock_destinations), key=lambda x: x.casefold())
        remaining = max(1.0, deadline - time.monotonic())
        stack = _nf_group_tx_lock_stack(lock_destinations, timeout=remaining)
        pending_locked = _nf_group_tx_load_pending_overlap(journal_root, destinations)
        required = set(lock_destinations)
        for _jp, state in pending_locked:
            required.update(str(x) for x in (state.get("destinations") or []) if str(x))
        if {x.casefold() for x in required}.issubset({x.casefold() for x in lock_destinations}):
            recovered: list[dict[str, Any]] = []
            try:
                for journal_path, state in pending_locked:
                    result = _nf_group_tx_recover_state_locked(journal_path, state)
                    recovered.append({"journal_path": str(journal_path), "outcome": result.get("outcome")})
                yield recovered
                return
            finally:
                stack.close()
        stack.close()
        lock_destinations = sorted(required, key=lambda x: x.casefold())
        if time.monotonic() >= deadline:
            break
    raise AtomicStateBusy("artifact_group_lock_set_did_not_stabilize")


def _nf_group_tx_inject(fault: str | None, point: str, *, test_mode: bool) -> None:
    if fault != point:
        return
    if not test_mode:
        raise ValueError("fault_injection_requires_test_mode")
    if point == "commit_marker_publish_failure":
        raise _NFArtifactGroupInjectedFailure(point)
    os._exit(_NF_GROUP_TX_HARD_CRASH_CODE)


def publish_artifact_group_transaction(
    *,
    group: str,
    artifacts: list[dict[str, Any]],
    commit_marker: str,
    journal_root: str | Path,
    transaction_id: str | None = None,
    lock_timeout: float = policy_site_value('legacy.novelfinder.services.consistency_fabric.publish_artifact_group_transaction.lock_timeout.L1139', 'site_92a6d2aff3622c9f116a57de'),
    _fault: str | None = None,
    _test_mode: bool = False,
) -> dict[str, Any]:
    """Publish a related artifact set as one recoverable generation.

    Each artifact is {"key", "destination", "content"}; content may be str/bytes.
    The commit marker is always published last. Journals persist metadata and hashes,
    never raw artifact content. Producers are responsible for choosing semantically
    compatible artifact bytes before entering this primitive.
    """
    if not artifacts:
        raise ValueError("artifacts_required")
    if _fault is not None and not _test_mode:
        raise ValueError("fault_injection_requires_test_mode")
    keys = [str(item["key"]) for item in artifacts]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate_artifact_key")
    if str(commit_marker) not in keys:
        raise ValueError("commit_marker_missing")

    destinations = [str(Path(item["destination"]).resolve()) for item in artifacts]
    if len(set(x.casefold() for x in destinations)) != len(destinations):
        raise ValueError("duplicate_destination")
    txid = transaction_id or ("nfgrp-" + uuid.uuid4().hex)
    if len(txid) > 120 or not txid or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for ch in txid):
        raise ValueError("invalid_transaction_id")
    jroot = Path(journal_root)
    jroot.mkdir(parents=True, exist_ok=True)

    with _nf_group_tx_publish_lock_context(jroot, destinations, timeout=lock_timeout) as recovered_pending:
        journal_path = jroot / (txid + ".json")
        work_dir = jroot / (txid + ".work")
        if journal_path.exists() or work_dir.exists():
            raise RuntimeError("transaction_id_collision:" + txid)
        backup_dir = work_dir / "backups"
        backup_dir.mkdir(parents=True, exist_ok=False)

        ordered_input = [dict(item) for item in artifacts]
        marker_key = str(commit_marker)
        ordered = [item for item in ordered_input if str(item["key"]) != marker_key]
        ordered.append(next(item for item in ordered_input if str(item["key"]) == marker_key))

        records: list[dict[str, Any]] = []
        payloads: dict[str, bytes] = {}
        for index, item in enumerate(ordered):
            key = str(item["key"])
            dest = Path(item["destination"]).resolve()
            raw = item.get("content", b"")
            if isinstance(raw, str):
                raw = raw.encode("utf-8")
            elif not isinstance(raw, (bytes, bytearray)):
                raise TypeError("unsupported_content_type:" + key)
            raw = bytes(raw)
            payloads[key] = raw
            dest.parent.mkdir(parents=True, exist_ok=True)
            stage = dest.with_name("." + dest.name + ".nfstage." + txid)
            if stage.exists():
                raise RuntimeError("stage_collision:" + str(stage))
            backup = backup_dir / (f"{index:02d}_" + dest.name + ".bak")
            preexisting = dest.is_file()
            pre_sha = _nf_group_tx_sha256_file(dest) if preexisting else None
            if preexisting:
                shutil.copy2(dest, backup)
            records.append({
                "key": key,
                "destination": str(dest),
                "staged_path": str(stage),
                "backup_path": str(backup) if preexisting else "",
                "preexisting": preexisting,
                "preexisting_sha256": pre_sha,
                "new_sha256": _nf_group_tx_sha256_bytes(raw),
                "size_bytes": len(raw),
            })

        state: dict[str, Any] = {
            "transaction_id": txid,
            "group": str(group),
            "phase": "PREPARE",
            "destinations": [rec["destination"] for rec in records],
            "staged_paths": [],
            "preexisting_sha256": {rec["key"]: rec["preexisting_sha256"] for rec in records},
            "published_destinations": [],
            "commit_marker": marker_key,
            "created_at": time.time(),
            "journal_path": str(journal_path),
            "work_dir": str(work_dir),
            "artifacts": records,
            "publish_order_keys": [rec["key"] for rec in records],
            "primitive_version": _NF_GROUP_TX_VERSION,
            "raw_content_persisted": False,
            "recovered_pending_before_publish": list(recovered_pending),
        }
        _nf_group_tx_atomic_json(journal_path, state)

        try:
            for index, rec in enumerate(records):
                _nf_group_tx_stage_bytes(Path(rec["staged_path"]), payloads[str(rec["key"])])
                state["staged_paths"].append(rec["staged_path"])
                _nf_group_tx_atomic_json(journal_path, state)
                if index == 0 and len(records) > 1:
                    _nf_group_tx_inject(_fault, "before_staging_complete", test_mode=_test_mode)

            state["phase"] = "STAGED"
            _nf_group_tx_atomic_json(journal_path, state)
            _nf_group_tx_inject(_fault, "after_staging_before_publish", test_mode=_test_mode)

            state["phase"] = "PUBLISHING"
            _nf_group_tx_atomic_json(journal_path, state)
            non_marker_published = policy_site_value('legacy.novelfinder.services.consistency_fabric.non_marker_published.L1248', 'site_6c86ba7168d2432ffbecb5c8')
            for rec in records:
                is_marker = str(rec["key"]) == marker_key
                if is_marker:
                    _nf_group_tx_inject(_fault, "commit_marker_publish_failure", test_mode=_test_mode)
                _nf_group_tx_replace_with_retry(Path(rec["staged_path"]), Path(rec["destination"]), timeout=max(2.0, lock_timeout))
                state["published_destinations"].append(rec["destination"])
                _nf_group_tx_atomic_json(journal_path, state)
                if not is_marker:
                    non_marker_published += 1
                    if non_marker_published == policy_site_value('legacy.novelfinder.services.consistency_fabric.non_marker_published.L1258', 'site_c09d9feaa80122a132c9e583'):
                        _nf_group_tx_inject(_fault, "mid_publish_before_commit_marker", test_mode=_test_mode)
                else:
                    state["phase"] = "COMMIT_MARKER_PUBLISHED"
                    _nf_group_tx_atomic_json(journal_path, state)
                    _nf_group_tx_inject(_fault, "after_commit_marker_before_journal_commit", test_mode=_test_mode)

            state["phase"] = "COMMITTED"
            state["committed_at"] = time.time()
            _nf_group_tx_atomic_json(journal_path, state)
            _nf_group_tx_inject(_fault, "after_committed", test_mode=_test_mode)
            _nf_group_tx_cleanup_ephemeral(state)
            return {
                "ok": True,
                "phase": "COMMITTED",
                "journal_path": str(journal_path),
                "transaction_id": txid,
                "publish_order_keys": list(state["publish_order_keys"]),
                "raw_content_persisted": False,
                "recovered_pending_before_publish": list(recovered_pending),
            }
        except Exception as exc:
            _nf_group_tx_restore_all(state)
            state["phase"] = "ROLLED_BACK"
            state["rollback_reason"] = type(exc).__name__ + ":" + str(exc)
            state["rolled_back_at"] = time.time()
            _nf_group_tx_atomic_json(journal_path, state)
            _nf_group_tx_cleanup_ephemeral(state)
            raise


def recover_artifact_group_transaction(
    journal_path: str | Path,
    *,
    lock_timeout: float = policy_site_value('legacy.novelfinder.services.consistency_fabric.recover_artifact_group_transaction.lock_timeout.L1292', 'site_d1a6153a27622fa429545139'),
) -> dict[str, Any]:
    journal_path = Path(journal_path)
    state = json.loads(journal_path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or not isinstance(state.get("artifacts"), list):
        raise RuntimeError("invalid_artifact_group_journal")
    destinations = [str(rec.get("destination") or "") for rec in state["artifacts"]]
    if not all(destinations):
        raise RuntimeError("invalid_artifact_group_destinations")

    with _nf_group_tx_lock_stack(destinations, timeout=lock_timeout):
        state = json.loads(journal_path.read_text(encoding="utf-8"))
        return _nf_group_tx_recover_state_locked(journal_path, state)
# END NOVELFINDER A1.9.16 ARTIFACT GROUP TRANSACTION PRIMITIVE

# BEGIN NOVELFINDER A1.9.19 JSON ARTIFACT POST-COMMIT BRIDGE
_NF_JSON_ARTIFACT_BRIDGE_VERSION = "A1.9.19"


def prepare_state_json_artifact_bytes(
    data: Any,
    *,
    envelope: bool = False,
) -> bytes:
    """Serialize JSON exactly like write_state_json without publishing it."""
    payload = data
    if envelope and isinstance(data, dict):
        payload = dict(data)
        payload.setdefault("_consistency", {})
        if isinstance(payload["_consistency"], dict):
            payload["_consistency"].update({
                "fabric_version": VERSION,
                "writer_pid": os.getpid(),
                "written_at": time.time(),
            })
    encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    json.loads(encoded.decode("utf-8"))
    return encoded


def record_artifact_group_json_commit(
    published_path: str | Path,
    *,
    domain: str = "state",
    critical: bool = True,
    requested_path: str | Path | None = None,
    expected_sha256: str | None = None,
    elapsed_ms: float | None = None,
) -> Path:
    """Record write_state_json-compatible revision/event telemetry after group commit.

    This function never writes the artifact itself. It validates the already-published
    JSON and records the revision/event lineage normally emitted by write_state_json.
    """
    published = policy_dynamic_value('dyn_e83fdb65f07d892f0cee8d81', Path(published_path))
    requested = Path(requested_path) if requested_path is not None else published
    started = time.perf_counter()
    try:
        if not published.is_file():
            raise FileNotFoundError("postcommit_json_missing:" + str(published))
        json.loads(published.read_text(encoding="utf-8"))
        sha = _sha256(published)
        if expected_sha256 is not None and sha.upper() != str(expected_sha256).upper():
            raise RuntimeError(
                "postcommit_json_sha_mismatch:expected=" + str(expected_sha256).upper()
                + ":actual=" + sha.upper()
            )
        revision = _next_revision(requested, domain, sha)
        sidecar = published.resolve() != policy_dynamic_value('dyn_260a551e5c7a7c69684ee65f', requested.resolve())
        _ewma(domain, 1.0 if sidecar else 0.0)
        _record_event(domain, "json_write", published, revision, {
            "requested_path": str(requested),
            "published_path": str(published),
            "sidecar": sidecar,
            "sha256": sha,
            "artifact_group_postcommit": True,
            "bridge_version": _NF_JSON_ARTIFACT_BRIDGE_VERSION,
        })
        return published
    except Exception as exc:
        _ewma(domain, 1.0)
        _record_event(domain, "json_write_error", requested, None, {
            "error": f"{type(exc).__name__}: {exc}",
            "critical": critical,
            "artifact_group_postcommit": True,
            "bridge_version": _NF_JSON_ARTIFACT_BRIDGE_VERSION,
        })
        if critical:
            raise
        return requested
    finally:
        measured = (time.perf_counter() - started) * 1000.0
        metric_elapsed = float(elapsed_ms) if elapsed_ms is not None else measured
        try:
            conn = _connect_ledger()
            conn.execute(
                """INSERT INTO contention_metrics(domain,ewma,last_elapsed_ms,updated_at)
                   VALUES(?,?,?,?)
                   ON CONFLICT(domain) DO UPDATE SET
                     ewma=excluded.ewma,last_elapsed_ms=excluded.last_elapsed_ms,updated_at=excluded.updated_at""",
                (domain, _CONTENTION_EWMA.get(domain, 0.0), metric_elapsed, time.time()),
            )
            conn.close()
        except Exception:
            pass
# END NOVELFINDER A1.9.19 JSON ARTIFACT POST-COMMIT BRIDGE
