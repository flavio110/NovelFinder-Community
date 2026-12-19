"""Native source revision authority: bounded file proof and short SQLite commits.

No model, scheduler, network access, human approval or production activation.
The same project lease is used by transcription, translation, dubbing and the
native stage catalog. SQLite triggers also fence legacy writers outside it.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack, closing
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from functools import wraps
import inspect
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid
from typing import Any

from filelock import FileLock, Timeout
from . import caption_source_auto_repair as repair

_LEASES = ContextVar("caption_source_project_leases", default={})
_PROOFS = ContextVar("caption_source_stage_proofs", default={})
_MAINTENANCE = ContextVar("caption_source_maintenance", default=None)
_STAGE_BINDINGS = ContextVar("caption_source_stage_bindings", default={})
_STATE = "caption_source_revision_state"
_BINDINGS = "caption_source_stage_bindings"
_TRIGGERS = ("caption_source_stage_update", "caption_source_stage_insert", "caption_source_stage_invalidate")


def _key(root):
    return str(Path(root).resolve()).casefold()


@contextmanager
def project_lease(root, *, timeout=0):
    """One real interprocess lease, shared by every patched source consumer."""
    root = Path(root).resolve(); key = _key(root)
    if key in _LEASES.get():
        yield
        return
    lock = FileLock(str(root / ".caption_source_revision.lock"), timeout=timeout)
    try:
        lock.acquire()
    except Timeout as exc:
        raise repair.SourceRepairError("PROJECT_WRITER_BUSY") from exc
    token = _LEASES.set({**_LEASES.get(), key: lock})
    try:
        yield
    finally:
        _LEASES.reset(token); lock.release()


def _identity(path):
    stat = Path(path).stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


@contextmanager
def protected_read(path, *, allow_move=False):
    """Windows handle denies content writes; never infer a hash from mtime.

    POSIX fixtures use the shared native lease, then verify file identity. The
    production Windows path additionally denies nonparticipating file writes.
    """
    path = Path(path)
    repair._need(path.is_file() and not path.is_symlink(), "PROOF_FILE_MISSING")
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes
        create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
        create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                           wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        create.restype = wintypes.HANDLE
        handle = create(str(path), 0x80000000, 1 | (4 if allow_move else 0), None, 3, 0x80, None)
        if handle == ctypes.c_void_p(-1).value:
            raise repair.SourceRepairError("PROOF_FILE_BUSY")
        stream = os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")
    else:
        stream = path.open("rb")
    before = os.fstat(stream.fileno())
    try:
        yield stream
        after = os.fstat(stream.fileno())
        repair._need((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) ==
                     (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns), "PROTECTED_FILE_CHANGED")
        if not allow_move:
            repair._need(path.exists() and path.stat().st_ino == before.st_ino, "PROTECTED_PATH_REPLACED")
    finally:
        stream.close()


@dataclass
class StageProof:
    root: Path
    stage: str
    stack: ExitStack
    revision: str = ""
    paths: dict[str, tuple] = field(default_factory=dict)
    digests: dict[str, str] = field(default_factory=dict)
    active: bool = True

    def protect(self, path, *, allow_move=False):
        path = Path(path).resolve(); key = str(path)
        if key not in self.paths:
            self.stack.enter_context(protected_read(path, allow_move=allow_move))
            self.paths[key] = _identity(path)

    def digest(self, path):
        path = Path(path).resolve(); key = str(path)
        repair._need(self.active and key in self.paths, "UNHELD_FILE_PROOF")
        repair._need(_identity(path) == self.paths[key], "HELD_FILE_CHANGED")
        if key not in self.digests:
            self.digests[key] = repair._file_sha(path)
        return self.digests[key]


def _proof_files(root, state):
    archive = root / repair.ARCHIVE / state["revision"]
    evidence = archive / "evidence" / "evidence.json"
    files = [root / "source.mp4", root / repair.RECEIPT,
             archive / "plan.json", archive / "commit.json", archive / "transaction.json", archive / "prepared.json", evidence]
    files += [root / name for name in repair.FILES]
    files += [archive / "original" / name for name in repair.FILES if (archive / "original" / name).is_file()]
    files += [repair._path(evidence.parent, name) for name in repair._object(evidence).get("artifacts", {})]
    return files


@contextmanager
def verified_source_stage(root, stage):
    """One full source proof per held stage, with cheap repeated guards."""
    root = Path(root).resolve(); key = _key(root)
    if key in _PROOFS.get():
        yield _PROOFS.get()[key]
        return
    with project_lease(root), ExitStack() as stack:
        from .project_pause import pause_requested
        repair._need(not pause_requested(root), "PROJECT_PAUSED")
        state = repair.source_revision_guard(root)
        proof = StageProof(root, stage, stack, state.get("revision", ""))
        if state.get("applicable"):
            assert_catalog_revision(root, state)
            for path in _proof_files(root, state):
                proof.protect(path)
            strong = repair._strong_source_revision_guard(root)
            repair._need(strong["revision"] == state["revision"], "SOURCE_REVISION_CHANGED")
            # The full guard just read these exact held bytes. No mtime-only
            # claim or long-lived process cache is used for media identity.
            proof.digests[str((root / "source.mp4").resolve())] = state["media_sha256_at_commit"]
        token = _PROOFS.set({**_PROOFS.get(), key: proof})
        try:
            yield proof
            if state.get("applicable"):
                require_verified_source(root, repair.source_revision_guard(root))
        finally:
            proof.active = False; _PROOFS.reset(token)


def require_verified_source(root, state):
    proof = _PROOFS.get().get(_key(root))
    repair._need(proof is not None and proof.active and proof.revision == state["revision"],
                 "VERIFIED_SOURCE_STAGE_REQUIRED")
    assert_catalog_revision(root, state)
    for path, identity in proof.paths.items():
        repair._need(_identity(path) == identity, "HELD_FILE_CHANGED")
    return proof


def source_root(path):
    path = Path(path)
    parent = path if path.is_dir() else path.parent
    for candidate in (parent, *list(parent.parents)[:7]):
        if any((candidate / name).is_file() for name in ("transcript.segments.json", repair.RECEIPT, repair.PENDING, "full_cycle.sqlite")):
            return candidate
    return None


def guarded_producer(stage, argument=None):
    """Wrap the whole real writer; failed admission is outside its fallbacks."""
    def decorate(function):
        signature = inspect.signature(function)
        @wraps(function)
        def wrapped(*args, **kwargs):
            values = dict(signature.bind_partial(*args, **kwargs).arguments)
            values.update(values.get("kwargs") or {})
            raw = values.get(argument) if argument else None
            if stage == "dubbing":
                gate = values.get("_translation_review_gate")
                if not isinstance(gate, dict):
                    raise RuntimeError("DUBBING_REQUIRES_SEMANTIC_REVIEW_GATE")
                review_path = gate.get("json_path")
                if review_path is not None and not isinstance(review_path, (str, os.PathLike)):
                    raise RuntimeError("DUBBING_BLOCKED_BY_SEMANTIC_REVIEW: invalid review path")
                raw = review_path or values.get("video_path")
                if raw is not None and not isinstance(raw, (str, os.PathLike)):
                    raise RuntimeError("DUBBING_BLOCKED_BY_SEMANTIC_REVIEW: invalid source path")
            root = Path(raw).parent if stage == "transcription" and raw else source_root(raw) if raw else None
            if root is None:
                return function(*args, **kwargs)
            if stage == "transcription":
                state = repair.source_revision_guard(root)
                if state.get("applicable"):
                    repair._need(not values.get("force", False), "SOURCE_REVISION_REQUIRES_REPAIR_WRITER")
                    repair._need(Path(raw).resolve() == (root / "transcript.txt").resolve()
                                 and values.get("media_path")
                                 and Path(values["media_path"]).resolve() == (root / "source.mp4").resolve(),
                                 "REPAIRED_SOURCE_REUSE_IDENTITY_MISMATCH")
                    with verified_source_stage(root, "transcription_reuse"):
                        progress = values.get("progress")
                        if callable(progress): progress("Usando a transcrição revisada salva.", .35)
                        return Path(raw).read_text(encoding="utf-8")
                with canonical_write(root):
                    return function(*args, **kwargs)
            with verified_source_stage(root, stage):
                return function(*args, **kwargs)
        return wrapped
    return decorate


@contextmanager
def canonical_write(root):
    with project_lease(root):
        from .project_pause import pause_requested
        repair._need(not pause_requested(root), "PROJECT_PAUSED")
        state = repair.source_revision_guard(root)
        repair._need(not state.get("applicable"), "SOURCE_REVISION_REQUIRES_REPAIR_WRITER")
        yield


def preflight_source_producer(root):
    """Cheap prewarm/submission check; it is not a stage media proof."""
    state = repair.source_revision_guard(root)
    from .project_pause import pause_requested
    repair._need(not pause_requested(Path(root)), "PROJECT_PAUSED")
    if state.get("applicable"):
        assert_catalog_revision(root, state)
    return state


def guard_atomic_destination(function):
    @wraps(function)
    def wrapped(source, destination, *args, **kwargs):
        path = Path(destination)
        if path.name in repair.FILES:
            with canonical_write(path.parent):
                return function(source, destination, *args, **kwargs)
        return function(source, destination, *args, **kwargs)
    return wrapped


def _connect(root, *, write=False):
    db = Path(root) / "full_cycle.sqlite"
    repair._need(db.is_file(), "NATIVE_CATALOG_MISSING")
    conn = sqlite3.connect(str(db) if write else db.resolve().as_uri() + "?mode=ro",
                           uri=not write, timeout=.5)
    conn.row_factory = sqlite3.Row
    if not write:
        conn.execute("PRAGMA query_only=ON")
    return conn


def _current(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (_STATE,)).fetchone():
        return None
    row = conn.execute("SELECT * FROM " + _STATE + " WHERE singleton=1").fetchone()
    return dict(row) if row else None


def has_native_revision(root):
    if not (Path(root) / "full_cycle.sqlite").is_file(): return False
    with closing(_connect(root)) as conn:
        return _current(conn) is not None


def assert_catalog_revision(root, state):
    with closing(_connect(root)) as conn:
        current = _current(conn)
    repair._need(current and current["revision"] == state["revision"] and current["phase"] == "active"
                 and current["source_fingerprint"] == state["source_transcript_fingerprint"],
                 "NATIVE_SOURCE_REVISION_NOT_ACTIVE")


def _catalog_snapshot(conn):
    runs = [dict(row) for row in conn.execute("SELECT * FROM full_cycle_runs ORDER BY run_id")]
    rows = [dict(row) for row in conn.execute("SELECT * FROM full_cycle_stages ORDER BY run_id,stage_order")]
    return {"runs": runs, "stages": rows, "current": _current(conn)}


def _artifact_paths(root, value):
    """Only explicit native paths; never traverse a project or private drive."""
    found = {}
    def visit(item, key=""):
        if isinstance(item, dict):
            for k, v in item.items(): visit(v, str(k))
        elif isinstance(item, (list, tuple)):
            for v in item: visit(v, key)
        elif isinstance(item, (str, Path)) and str(item) and (
                any(word in key.lower() for word in ("path", "file", "artifact"))):
            if "checkpoint" in key.lower() or key.lower() == "memory_path":
                return  # Mutable reusable caches are retained, never accepted outputs.
            path = Path(item)
            # Reject external refs without probing them (including N:).
            if not path.is_absolute(): path = root / path
            try: relative = path.relative_to(root)
            except ValueError: return
            if not relative.parts or relative.parts[0] in (repair.ARCHIVE,) or path.name in (*repair.FILES, "source.mp4", repair.RECEIPT):
                return
            path = repair._path(root, str(relative))
            if path.is_file(): found[str(relative)] = path
    visit(value)
    return found


def native_dependencies(root, snapshot):
    result = {stage: [] for stage in repair.STAGES}; seen = set()
    for row in snapshot["stages"]:
        stage = row["stage"]
        if stage not in result: continue
        for rel, path in _artifact_paths(root, json.loads(row["artifacts_json"] or "{}")).items():
            if rel not in seen:
                result[stage].append({"path": rel, "sha256": repair._file_sha(path)})
                seen.add(rel)
    return result


def prepare_native_plan(app_root, root, evidence_path, changes):
    root = Path(root).resolve()
    with project_lease(root), closing(_connect(root)) as conn:
        snapshot = _catalog_snapshot(conn)
        repair._need(snapshot["current"] is None, "EXISTING_SOURCE_REVISION")
        return repair.prepare_plan(root, evidence_path, changes, native_dependencies(root, snapshot), native_catalog=snapshot)


@dataclass
class MaintenanceAdmission:
    root: Path
    proof: StageProof
    active: bool = True

    def media_digest(self, path):
        repair._need(self.active and _MAINTENANCE.get() is self, "MAINTENANCE_AUTHORITY_REQUIRED")
        return self.proof.digest(path)


def require_maintenance_admission(root, admission):
    repair._need(isinstance(admission, MaintenanceAdmission) and admission.active
                 and admission is _MAINTENANCE.get() and _key(root) == _key(admission.root)
                 and _key(root) in _LEASES.get(), "MAINTENANCE_AUTHORITY_REQUIRED")


@contextmanager
def maintenance_admission(app_root, root, evidence_path=None, dependencies=None):
    from .background_task_guard import shared_inference_lease, pipeline_activity
    from .project_pause import pause_requested
    root = Path(root).resolve()
    repair._need(pause_requested(root), "NATIVE_PAUSE_REQUIRED")
    with project_lease(root), shared_inference_lease(app_root) as held, ExitStack() as stack:
        repair._need(held, "NATIVE_DISPATCH_BUSY")
        activity = pipeline_activity(app_root)
        repair._need(activity["known"] and not activity["busy"], "NATIVE_ACTIVITY_NOT_IDLE")
        proof = StageProof(root, "source_maintenance", stack)
        proof.protect(root / "source.mp4")
        if evidence_path:
            evidence_path = Path(evidence_path)
            proof.protect(evidence_path)
            for rel in repair._object(evidence_path).get("artifacts", {}):
                proof.protect(repair._path(evidence_path.parent, rel))
        for entries in (dependencies or {}).values():
            for entry in entries:
                proof.protect(repair._path(root, entry["path"]), allow_move=True)
        admission = MaintenanceAdmission(root, proof)
        token = _MAINTENANCE.set(admission)
        try:
            yield admission
        finally:
            admission.active = proof.active = False; _MAINTENANCE.reset(token)


def _install_fence(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS " + _STATE + " (singleton INTEGER PRIMARY KEY CHECK(singleton=1),revision TEXT,source_fingerprint TEXT,phase TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS " + _BINDINGS + " (run_id TEXT,stage TEXT,revision TEXT,attempt INTEGER,artifacts_json TEXT,details_json TEXT,binding_json TEXT,PRIMARY KEY(run_id,stage))")
    stages = ",".join("'" + stage + "'" for stage in repair.STAGES)
    for name, action in zip(_TRIGGERS, ("UPDATE", "INSERT")):
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS {name} BEFORE {action} ON full_cycle_stages
        WHEN NEW.stage IN ({stages}) AND NEW.status='complete'
        AND EXISTS(SELECT 1 FROM {_STATE} WHERE singleton=1)
        AND NOT EXISTS(SELECT 1 FROM {_STATE} s JOIN {_BINDINGS} b
          ON b.revision=s.revision WHERE s.singleton=1 AND s.phase='active'
          AND b.run_id=NEW.run_id AND b.stage=NEW.stage AND b.attempt=NEW.attempts
          AND b.artifacts_json=NEW.artifacts_json AND b.details_json=NEW.details_json)
        BEGIN SELECT RAISE(ABORT,'SOURCE_REVISION_BINDING_REQUIRED'); END""")
    conn.execute(f"""CREATE TRIGGER IF NOT EXISTS {_TRIGGERS[2]} AFTER UPDATE ON full_cycle_stages
        WHEN OLD.status='complete' AND NEW.status!='complete'
        BEGIN DELETE FROM {_BINDINGS} WHERE run_id=NEW.run_id AND stage=NEW.stage; END""")


def _catalog_after(snapshot, revision, fingerprint, *, at=None):
    after = deepcopy(snapshot); now = time.time() if at is None else at
    for row in after["stages"]:
        if row["stage"] in repair.STAGES:
            row.update(status="pending", error="SOURCE_REVISION_CHANGED", details_json="{}", artifacts_json="{}", updated_at=now)
    for row in after["runs"]:
        if row["status"] not in ("cancelled", "obsolete"):
            row.update(status="running", updated_at=now)
    after["current"] = {"singleton": 1, "revision": revision, "source_fingerprint": fingerprint, "phase": "invalidating"}
    return after


def validate_catalog_intent(plan, intent, fingerprint):
    repair._need(isinstance(intent, dict) and intent.get("before") == plan.get("native_catalog"), "CATALOG_ROLLBACK_JOURNAL_CHANGED")
    at = repair._number(intent.get("at"))
    repair._need(at > 0 and intent == {"at": at, "before": plan["native_catalog"],
        "after": _catalog_after(plan["native_catalog"], plan["revision"], fingerprint, at=at)}, "CATALOG_ROLLBACK_JOURNAL_CHANGED")


def _write_rows(conn, snapshot):
    for table, rows, keys in (("full_cycle_runs", snapshot["runs"], ("run_id",)),
                               ("full_cycle_stages", snapshot["stages"], ("run_id", "stage"))):
        for row in rows:
            columns = [k for k in row if k not in keys]
            sql = "UPDATE " + table + " SET " + ",".join(k + "=?" for k in columns) + " WHERE " + " AND ".join(k + "=?" for k in keys)
            conn.execute(sql, [row[k] for k in columns] + [row[k] for k in keys])


def _restore_catalog(root, archive, plan):
    journal_path = archive / "native_catalog.json"
    pending = repair._object(Path(root) / repair.PENDING)
    repair._validate_transaction_intent(pending, plan)
    journal = pending["native_catalog_intent"]
    expected = repair._json_bytes(journal)
    repair._need(not journal_path.is_symlink(), "CATALOG_ROLLBACK_JOURNAL_CHANGED")
    raw = journal_path.read_bytes() if journal_path.exists() else None
    complete = raw == expected
    repair._need(raw is None or expected.startswith(raw), "CATALOG_ROLLBACK_JOURNAL_CHANGED")
    if not complete:
        # An intended missing/prefix write can predate SQLite mutation only.
        # Prove the real catalog is still baseline before preserving it.
        with closing(_connect(root)) as conn:
            repair._need(_catalog_snapshot(conn) == journal["before"], "CATALOG_ROLLBACK_CONFLICT")
        repair.preserve_interrupted_output("catalog")
    with closing(_connect(root, write=True)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            current = _catalog_snapshot(conn)
            if current == journal["before"]:
                conn.rollback(); return
            repair._need(complete, "CATALOG_ROLLBACK_CONFLICT")
            active = deepcopy(journal["after"]); active["current"]["phase"] = "active"
            repair._need(current in (journal["after"], active), "CATALOG_ROLLBACK_CONFLICT")
            for trigger in _TRIGGERS: conn.execute("DROP TRIGGER IF EXISTS " + trigger)
            conn.execute("DELETE FROM " + _STATE); conn.execute("DELETE FROM " + _BINDINGS)
            _write_rows(conn, journal["before"])
            conn.commit()
        except BaseException:
            conn.rollback(); raise


def apply_native_plan(app_root, root, evidence_path, plan, *, fault_hook=None):
    root = Path(root).resolve()
    with maintenance_admission(app_root, root, evidence_path, plan["dependent_artifacts"]) as admission:
        archive = root / repair.ARCHIVE / plan["revision"]
        if archive.exists() and not (root / repair.PENDING).exists():
            # Only an incomplete owned preparation or a fully verified ended
            # rollback can be rotated. The plan/revision never changes.
            quarantine_preparation(root, archive, plan, Path(evidence_path), admission)
        before = plan["native_catalog"]
        repair._need(isinstance(before, dict), "NATIVE_CATALOG_PLAN_REQUIRED")
        fingerprint = repair._fingerprint(repair._outputs(plan, repair._files(root)))
        at = time.time()
        catalog_intent = {"at": at, "before": before,
                          "after": _catalog_after(before, plan["revision"], fingerprint, at=at)}
        def finalize(archive, receipt):
            journal = repair._object(root / repair.PENDING)
            repair._validate_transaction_intent(journal, plan)
            repair._need(journal["native_catalog_intent"] == catalog_intent, "CATALOG_ROLLBACK_JOURNAL_CHANGED")
            after = catalog_intent["after"]
            # Complete immutable intent+hash is durable before this write.
            repair._atomic(archive / "native_catalog.json", repair._json_bytes(catalog_intent))
            with closing(_connect(root, write=True)) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    repair._need(_catalog_snapshot(conn) == before, "NATIVE_CATALOG_CHANGED")
                    _install_fence(conn)
                    conn.execute("INSERT INTO " + _STATE + " VALUES (1,?,?,?)", (plan["revision"], receipt["new_source_fingerprint"], "invalidating"))
                    _write_rows(conn, after)
                    conn.commit()
                except BaseException:
                    conn.rollback(); raise
            return {"revision": plan["revision"], "journal_sha256": repair._file_sha(archive / "native_catalog.json"),
                    "invalidated_stages": list(repair.STAGES), "database": "full_cycle.sqlite"}
        def finish(archive, receipt):
            journal = repair._object(archive / "native_catalog.json")
            repair._need(repair._file_sha(archive / "native_catalog.json") == receipt["native_catalog_invalidation"]["journal_sha256"], "CATALOG_JOURNAL_CHANGED")
            with closing(_connect(root, write=True)) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    repair._need(_catalog_snapshot(conn) == journal["after"], "NATIVE_CATALOG_CHANGED")
                    conn.execute("UPDATE " + _STATE + " SET phase='active' WHERE singleton=1 AND revision=?", (plan["revision"],))
                    conn.commit()
                except BaseException:
                    conn.rollback(); raise
        return repair.apply_plan(root, evidence_path, plan, admission=admission,
            finalize_catalog=finalize, finish_catalog=finish,
            catalog_intent=catalog_intent,
            restore_catalog=lambda archive: _restore_catalog(root, archive, plan), fault_hook=fault_hook)


def recover_native_source_repair(app_root, root):
    root = Path(root).resolve()
    with maintenance_admission(app_root, root) as admission:
        journal = repair._object(root / repair.PENDING)
        repair._validate_transaction_intent(journal, journal.get("preparing_plan") or {})
        if not repair._prepared(root, journal):
            return recover_preparing_archive(root, admission=admission)
        archive = repair._path(root, repair.ARCHIVE + "/" + str(journal.get("revision")))
        plan = repair._object(archive / "plan.json")
        repair._need(repair._sha(repair._json_bytes({k: v for k, v in plan.items() if k != "revision"})) == plan["revision"], "PLAN_TAMPERED")
        repair._need(admission.media_digest(root / "source.mp4") == plan["baseline"]["media_sha256"], "ROLLBACK_MEDIA_CHANGED")
        original = {name: ((archive / "original" / name).read_bytes() if (archive / "original" / name).is_file() else None) for name in repair.FILES}
        repair._need((archive / "transaction.json").read_bytes() == repair._json_bytes(journal), "TRANSACTION_INTENT_CHANGED")
        with repair.transaction_io(root, journal, original):
            _restore_catalog(root, archive, plan)
            return repair.rollback_pending(root, admission=admission)


def quarantine_preparation(root, archive, plan, evidence_path, admission, *, target=None, journal=None):
    """Preserve owned preparation/ended rollback against an intact baseline."""
    require_maintenance_admission(root, admission)
    repair._need(not (root / repair.RECEIPT).exists(), "PREPARATION_RECEIPT_CONFLICT")
    repair._need(repair._sha(repair._json_bytes({k: v for k, v in plan.items() if k != "revision"})) == plan["revision"], "PLAN_TAMPERED")
    original = repair._files(root)
    repair._need(repair._snapshot(root, original, admission.media_digest) == plan["baseline"], "PREPARATION_SOURCE_CHANGED")
    with closing(_connect(root)) as conn:
        repair._need(_catalog_snapshot(conn) == plan["native_catalog"], "PREPARATION_CATALOG_CHANGED")
    repair._dependency_manifest(root, plan["dependent_artifacts"])
    admission.proof.protect(evidence_path)
    repair._need(admission.proof.digest(evidence_path) == plan["evidence_sha256"], "PREPARATION_EVIDENCE_CHANGED")
    evidence = repair._object(evidence_path)
    expected = {"original/" + name: value for name, value in original.items() if value is not None}
    expected["plan.json"] = repair._json_bytes(plan)
    expected["evidence/evidence.json"] = evidence_path.read_bytes()
    for rel, digest in evidence.get("artifacts", {}).items():
        source = repair._path(evidence_path.parent, rel)
        admission.proof.protect(source)
        repair._need(admission.proof.digest(source) == digest, "PREPARATION_EVIDENCE_CHANGED")
        expected["evidence/" + str(Path(rel).as_posix())] = source.read_bytes()
    selected = archive if archive.exists() else target
    ended_rollback = bool(selected and (selected / "rollback.json").exists())
    expected_hashes = None
    if ended_rollback:
        repair._need(not (root / repair.PENDING).exists(), "SOURCE_TRANSACTION_PENDING")
        journal = repair._object(selected / "transaction.json")
        repair._validate_transaction_intent(journal, plan)
        record = repair._object(selected / "rollback.json")
        catalog_digest = (record.get("archive_files_sha256") or {}).get("native_catalog.json")
        repair._need(record == repair._rollback_record(selected, plan, original, journal), "ROLLBACK_RECORD_CHANGED")
        if catalog_digest:
            repair._need(repair._object(selected / "native_catalog.json").get("before") == plan["native_catalog"], "CATALOG_ROLLBACK_JOURNAL_CHANGED")
        expected_hashes = {**record["archive_files_sha256"], "rollback.json": repair._sha(repair._json_bytes(record))}
        expected_hashes.update(repair._owned_io_files(root, selected, journal, original, rollback_record=record))
    elif journal is not None:
        repair._validate_transaction_intent(journal, plan)
        expected["transaction.json"] = repair._json_bytes(journal)
        expected["prepared.json"] = repair._json_bytes(repair._prepared_marker(journal))
        if selected and selected.exists():
            io_files = repair._owned_io_files(root, selected, journal, original, allowed_operations={"prepared"})
            expected.update({name: repair._path(selected, name).read_bytes() for name in io_files})
    allowed_dirs = {"original", "evidence", "derived"}
    if journal is not None: allowed_dirs.update({".io", ".io/" + journal["transaction_id"]})
    for name in (expected_hashes or expected):
        allowed_dirs.update(str(p.as_posix()) for p in Path(name).parents if str(p) != ".")
    if ended_rollback:
        for entries in plan["dependent_artifacts"].values():
            for entry in entries:
                allowed_dirs.update(p.as_posix() for p in (Path("derived") / entry["path"]).parents if str(p) != ".")
    if selected is not None and selected.exists():
        repair._need(not selected.is_symlink(), "PREPARATION_UNKNOWN_ENTRY")
        pending = [selected]
        seen = 0
        while pending:
            directory = pending.pop()
            for entry in directory.iterdir():
                seen += 1
                repair._need(seen <= len(expected_hashes or expected) + len(allowed_dirs), "PREPARATION_UNKNOWN_ENTRY")
                relative = entry.relative_to(selected).as_posix()
                repair._need(not entry.is_symlink(), "PREPARATION_UNKNOWN_ENTRY")
                if entry.is_dir():
                    repair._need(relative in allowed_dirs, "PREPARATION_UNKNOWN_ENTRY"); pending.append(entry)
                else:
                    repair._need(relative in (expected_hashes or expected), "PREPARATION_UNKNOWN_ENTRY")
                    if ended_rollback:
                        repair._need(repair._file_sha(entry) == expected_hashes[relative], "ROLLBACK_ARCHIVE_CHANGED")
                    else:
                        raw = entry.read_bytes()
                        repair._need(expected[relative].startswith(raw), "PREPARATION_UNKNOWN_BYTES")
    if archive.exists():
        label = ".rolledback." if ended_rollback else ".preparing."
        target = target or archive.with_name(archive.name + label + (journal["transaction_id"] if journal is not None else uuid.uuid4().hex))
        repair._need(not target.exists(), "PREPARATION_QUARANTINE_CONFLICT")
        os.replace(archive, target)
    return target if target is not None and target.exists() else None


def recover_preparing_archive(root, *, admission):
    root = Path(root)
    require_maintenance_admission(root, admission)
    journal = repair._object(root / repair.PENDING)
    repair._need(not repair._prepared(root, journal), "PREPARATION_PHASE_INVALID")
    plan = journal.get("preparing_plan")
    repair._need(isinstance(plan, dict) and plan.get("revision") == journal.get("revision")
                 and plan.get("baseline") == journal.get("baseline"), "JOURNAL_INVALID")
    archive = repair._path(root, repair.ARCHIVE + "/" + plan["revision"])
    target = archive.with_name(archive.name + ".preparing." + journal["transaction_id"])
    target = quarantine_preparation(root, archive, plan, Path(journal["evidence_source"]), admission, target=target, journal=journal)
    (root / repair.PENDING).unlink()
    return {"status": "preparation_quarantined", "originals_unchanged": True,
            "quarantine_path": str(target) if target else ""}


def catalog_stage_start(store, run_id, stage, details):
    if stage not in repair.STAGES: return details
    state = repair.source_revision_guard(store.path.parent)
    if not state.get("applicable"): return details
    from .project_pause import pause_requested
    repair._need(not pause_requested(store.path.parent), "PROJECT_PAUSED")
    assert_catalog_revision(store.path.parent, state)
    return {**dict(details or {}), "source_repair_revision": state["revision"],
            "source_transcript_fingerprint": state["source_transcript_fingerprint"]}


@contextmanager
def catalog_stage_acceptance(store, run_id, stage, artifacts, details):
    root = store.path.parent
    state = repair.source_revision_guard(root)
    if stage not in repair.STAGES or not state.get("applicable"):
        yield None; return
    with verified_source_stage(root, stage + "_acceptance") as proof:
        row = store._conn.execute("SELECT * FROM full_cycle_stages WHERE run_id=? AND stage=?", (run_id, stage)).fetchone()
        repair._need(row is not None, "NATIVE_STAGE_MISSING")
        started = json.loads(row["details_json"] or "{}")
        repair._need(started.get("source_repair_revision") == state["revision"] and row["status"] == "running",
                     "STAGE_SOURCE_REVISION_STALE")
        from .autonomous_accept_reject import checked_receipt
        receipt = checked_receipt(details.get("validation_receipt") or {})
        repair._need(receipt["passed"] is True, "STAGE_VALIDATOR_RECEIPT_REQUIRED")
        files = {}
        for rel, path in _artifact_paths(root, artifacts).items():
            proof.protect(path); files[rel] = proof.digest(path)
        binding = {"revision": state["revision"], "source_transcript_fingerprint": state["source_transcript_fingerprint"],
                   "run_id": run_id, "stage": stage, "attempt": int(row["attempts"]), "files": files,
                   "validator_receipt": receipt, "started_details_json": row["details_json"]}
        details["source_repair_revision"] = state["revision"]
        details["source_revision_binding_sha256"] = repair._sha(repair._json_bytes(binding))
        yield binding


def commit_stage_binding(conn, binding, artifacts, details):
    if binding is None: return
    current = _current(conn)
    repair._need(current and current["phase"] == "active" and current["revision"] == binding["revision"], "STAGE_SOURCE_REVISION_STALE")
    row = conn.execute("SELECT attempts,details_json,status FROM full_cycle_stages WHERE run_id=? AND stage=?", (binding["run_id"], binding["stage"])).fetchone()
    repair._need(row and row["attempts"] == binding["attempt"] and row["details_json"] == binding["started_details_json"] and row["status"] == "running", "NATIVE_STAGE_ATTEMPT_CHANGED")
    conn.execute("INSERT OR REPLACE INTO " + _BINDINGS + " VALUES (?,?,?,?,?,?,?)", (
        binding["run_id"], binding["stage"], binding["revision"], binding["attempt"],
        json.dumps(artifacts or {}, default=str), json.dumps(details or {}, default=str),
        repair._json_bytes(binding).decode()))


def current_bindings(root):
    state = repair.source_revision_guard(root)
    if not state.get("applicable"): return state, []
    assert_catalog_revision(root, state)
    with closing(_connect(root)) as conn:
        rows = conn.execute("SELECT b.binding_json FROM " + _BINDINGS + " b JOIN full_cycle_stages s ON s.run_id=b.run_id AND s.stage=b.stage WHERE b.revision=? AND s.status='complete' AND b.attempt=s.attempts AND b.artifacts_json=s.artifacts_json AND b.details_json=s.details_json", (state["revision"],)).fetchall()
    return state, [json.loads(row[0]) for row in rows]


def require_current_artifact(root, path, *, stages=None, strong=True):
    root = Path(root).resolve(); path = Path(path).resolve()
    state, bindings = current_bindings(root)
    if not state.get("applicable"): return
    repair._need(path.is_relative_to(root), "ARTIFACT_OUTSIDE_PROJECT")
    relative = str(path.relative_to(root))
    candidates = [b for b in bindings if relative in b["files"] and (stages is None or b["stage"] in stages)]
    repair._need(bool(candidates), "CURRENT_REVISION_ARTIFACT_BINDING_MISSING")
    if strong:
        proof = require_verified_source(root, state); proof.protect(path)
        repair._need(any(b["files"][relative] == proof.digest(path) for b in candidates), "CURRENT_ARTIFACT_HASH_CHANGED")


def catalog_artifacts_visible(store, run_id, stage, value):
    state, bindings = current_bindings(store.path.parent)
    if not state.get("applicable") or stage not in repair.STAGES: return value
    return value if any(b["run_id"] == run_id and b["stage"] == stage for b in bindings) else {}


def filter_recovered(root, value):
    if root is None: return value
    for path in _artifact_paths(Path(root), value).values():
        try: require_current_artifact(root, path, strong=False)
        except repair.SourceRepairError: return {}
    return value


def bind_payload_source(payload):
    """Bind a new native job at submission, never upgrade an old job on read."""
    if not isinstance(payload, dict):
        raise ValueError("DURABLE_JOB_PAYLOAD_INVALID")
    raw_kwargs = payload.get("kwargs")
    if raw_kwargs is not None and not isinstance(raw_kwargs, dict):
        raise ValueError("DURABLE_JOB_PAYLOAD_KWARGS_INVALID")
    result = deepcopy(payload); kwargs = result.get("kwargs") or {}
    candidates = (result.get("transcript_path"), kwargs.get("transcript_path"),
                  result.get("video_path"), kwargs.get("video_path"),
                  result.get("project_dir"), kwargs.get("output_dir"))
    if any(raw is not None and not isinstance(raw, (str, os.PathLike)) for raw in candidates):
        raise ValueError("DURABLE_JOB_PAYLOAD_SOURCE_PATH_INVALID")
    root = next((found for raw in candidates if raw and (found := source_root(raw))), None)
    if root is None: return result
    state = repair.source_revision_guard(root)
    if state.get("applicable"):
        assert_catalog_revision(root, state)
        result["source_revision_binding"] = {"revision": state["revision"],
            "source_transcript_fingerprint": state["source_transcript_fingerprint"]}
    return result


def reconciliation_details(root, payload, details):
    state = repair.source_revision_guard(root)
    if not state.get("applicable"): return details
    assert_catalog_revision(root, state)
    expected = {"revision": state["revision"], "source_transcript_fingerprint": state["source_transcript_fingerprint"]}
    repair._need(payload.get("source_revision_binding") == expected, "DURABLE_JOB_SOURCE_REVISION_STALE")
    return {**dict(details or {}), "source_repair_revision": state["revision"],
            "source_transcript_fingerprint": state["source_transcript_fingerprint"]}


def learning_export_receipt(root, artifacts, details):
    """Validate the actual native export schema/counts; do not claim training."""
    from .autonomous_accept_reject import validator_receipt
    raw = (artifacts or {}).get("memory_export_path")
    repair._need(bool(raw), "LEARNING_EXPORT_MISSING")
    path = Path(raw).resolve(); root = Path(root).resolve()
    repair._need(path.is_relative_to(root), "LEARNING_EXPORT_OUTSIDE_PROJECT")
    export = repair._object(path)
    repair._need(all(isinstance(export.get(k), list) for k in ("translations", "facts", "corrections")), "LEARNING_EXPORT_SCHEMA_INVALID")
    counts = {"translations": len(export["translations"]), "facts": len(export["facts"]),
              "user_corrections": len(export["corrections"]),
              "verified_translations": sum(row.get("verified") == 1 for row in export["translations"])}
    counts["training_examples"] = counts["verified_translations"]
    repair._need(all((export.get("summary") or {}).get(k) == v and details.get(k) == v for k, v in counts.items()), "LEARNING_EXPORT_COUNT_MISMATCH")
    return validator_receipt("native_learning_export_integrity", passed=True,
        evidence={"export_sha256": repair._file_sha(path), "counts": counts,
                  "scope": "export_integrity_only", "training_performed": False})


def complete_reconciled_stage(connection, project, run_id, stage, *, artifacts, details, result=None):
    """Reconcile through actual native validators and a current revision binding."""
    state = repair.source_revision_guard(project)
    repair._need(state.get("applicable") and details.get("source_repair_revision") == state["revision"], "DURABLE_JOB_SOURCE_REVISION_STALE")
    repair._need(not connection.in_transaction, "CATALOG_HASH_INSIDE_TRANSACTION")
    from .full_cycle import FullCycleStore
    store = FullCycleStore(Path(project) / "full_cycle.sqlite")
    try:
        status = store.stage_status(run_id, stage)
        if status == "complete":
            # Only metadata/binding queries on idempotent polls. This is not a
            # fresh assertion about media bytes; consumers verify on admission.
            _, bindings = current_bindings(project)
            repair._need(any(b["run_id"] == run_id and b["stage"] == stage for b in bindings), "CURRENT_REVISION_ARTIFACT_BINDING_MISSING")
            return store.stage_artifacts(run_id, stage)
        with verified_source_stage(project, stage + "_reconciliation") as proof:
            for path in _artifact_paths(Path(project), {"result": result, "artifacts": artifacts}).values():
                proof.protect(path)
            from .autonomous_accept_reject import artifact_receipt
            if stage in ("dubbing", "multilingual_media", "final_validation"):
                kind = "dubbing" if stage == "dubbing" else "multilingual"
                receipt = artifact_receipt(kind, result)
                repair._need(receipt is not None, "NATIVE_RECONCILIATION_VALIDATION_FAILED")
            elif stage == "learning":
                receipt = learning_export_receipt(project, artifacts, details)
            else:
                raise repair.SourceRepairError("NATIVE_RECONCILIATION_STAGE_UNSUPPORTED")
            # A legitimate current job/result creates a fresh native attempt;
            # terminal old jobs are rejected by payload revision before here.
            store.stage_start(run_id, stage, details)
            store.stage_complete(run_id, stage, artifacts=artifacts, details=details, receipt=receipt)
            return store.stage_artifacts(run_id, stage)
    finally:
        store._conn.close()


def native_catalog_method(function):
    signature = inspect.signature(function)
    @wraps(function)
    def wrapped(self, *args, **kwargs):
        # Streamlit reopens the existing run on renders/history navigation.
        # These exact existing-run/complete-schema cases perform no write.
        values = signature.bind_partial(self, *args, **kwargs).arguments
        if function.__name__ in {"create_or_resume", "ensure_stages"}:
            from .full_cycle import _STAGE_ORDER
            run_id = values.get("run_id")
            found = None
            if run_id:
                found = self._conn.execute("SELECT run_id FROM full_cycle_runs WHERE run_id=?", (run_id,)).fetchone()
            if found is None and function.__name__ == "create_or_resume":
                found = self._conn.execute("SELECT run_id FROM full_cycle_runs WHERE video_id=? AND status NOT IN ('complete','cancelled','obsolete') ORDER BY created_at DESC LIMIT 1", (values.get("video_id"),)).fetchone()
            if found is not None:
                present = {row[0] for row in self._conn.execute("SELECT stage FROM full_cycle_stages WHERE run_id=?", (found[0],))}
                if set(_STAGE_ORDER).issubset(present):
                    return str(found[0]) if function.__name__ == "create_or_resume" else None
        # An unsuccessful nonblocking claim is not a failed stage. Only
        # contention while entering the lease is mapped to False; exceptions
        # raised by the real catalog operation still propagate.
        with ExitStack() as stack:
            try:
                # Initial catalog creation is short and idempotent. Give a
                # concurrent creator a bounded chance to finish; media writers
                # and try_stage_start retain their nonblocking behavior.
                lifecycle = function.__name__ in {"create_or_resume", "ensure_stages"}
                stack.enter_context(project_lease(self.path.parent, timeout=1.0 if lifecycle else 0))
            except repair.SourceRepairError as exc:
                if function.__name__ == "try_stage_start" and str(exc) == "PROJECT_WRITER_BUSY":
                    return False
                raise
            return function(self, *args, **kwargs)
    return wrapped


def guarded_recovery(function):
    signature = inspect.signature(function)
    @wraps(function)
    def wrapped(*args, **kwargs):
        values = dict(signature.bind_partial(*args, **kwargs).arguments)
        raw = values.get("transcript_path") or values.get("video_path")
        root = source_root(raw) if raw else None
        result = function(*args, **kwargs)
        return filter_recovered(root, result)
    return wrapped


def _publication_asset(proof, root, path, *, thumbnail=False):
    path = Path(path).resolve()
    if path == (Path(root) / "source.mp4").resolve():
        # The original-language source is an input, not a derived artifact.
        state = repair.source_revision_guard(root, require_stage=True)
        repair._need(proof.digest(path) == state["media_sha256_at_commit"], "SOURCE_MEDIA_CHANGED")
    elif thumbnail:
        # A newly selected cover need not pretend it was generated by a source
        # dependent stage. Preserve the uploader's existing cover policy and
        # hold its bytes fixed during the request.
        if path.is_file(): proof.protect(path)
    else:
        require_current_artifact(root, path, stages=repair.STAGES)


@contextmanager
def publication_package_stage(package):
    manifest = dict((package or {}).get("manifest") or {})
    raw_source = manifest.get("source_video_path")
    root = source_root(raw_source) if raw_source else None
    if root is None:
        yield; return
    state = repair.source_revision_guard(root)
    if not state.get("applicable"):
        yield; return
    with verified_source_stage(root, "publication_package") as proof:
        manifest_path = Path(package["manifest_path"])
        proof.protect(manifest_path)
        repair._need(repair._object(manifest_path) == manifest, "PUBLICATION_MANIFEST_CHANGED")
        for key, value in manifest.items():
            if key.endswith("_path") and value:
                _publication_asset(proof, root, value, thumbnail=key == "thumbnail_path")
        for candidate in (package.get("thumbnail_report") or {}).get("candidates") or []:
            if candidate.get("path") and Path(candidate["path"]).is_file():
                _publication_asset(proof, root, candidate["path"], thumbnail=True)
        yield


def guarded_publication_request(function):
    @wraps(function)
    def wrapped(self, request):
        root = source_root(request.video_path)
        if root is None and request.manifest_path:
            manifest = repair._object(Path(request.manifest_path))
            raw = manifest.get("source_video_path")
            root = source_root(raw) if raw else None
        if root is None or not repair.source_revision_guard(root).get("applicable"):
            return function(self, request)
        with verified_source_stage(root, "youtube_upload") as proof:
            _publication_asset(proof, root, request.video_path)
            for path in (request.portuguese_subtitle_path, request.english_subtitle_path, request.chinese_subtitle_path):
                if path: _publication_asset(proof, root, path)
            if request.thumbnail_path:
                _publication_asset(proof, root, request.thumbnail_path, thumbnail=True)
            return function(self, request)
    return wrapped
