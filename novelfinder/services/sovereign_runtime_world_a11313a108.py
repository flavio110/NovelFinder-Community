from __future__ import annotations

from pathlib import Path
import hashlib
import json
import os
import sqlite3
import time
from typing import Any

from .sovereign_runtime_models_a11313a108 import WorkUnit, WorkState, stable_hash

TERMINAL_STATES = {"completed", "complete", "done", "pass", "passed", "success", "succeeded", "terminal"}
NONTERMINAL_STATES = {"pending", "blocked", "failed", "incomplete", "running", "waiting", "ready", "stalled", "retry"}


def _safe_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _file_fingerprint(path: Path) -> str:
    try:
        st = path.stat()
        return stable_hash({"path": path.name, "size": st.st_size, "mtime_ns": st.st_mtime_ns})
    except Exception:
        return stable_hash(str(path))


def _quote_identifier(name: str) -> str:
    """Quote a schema identifier; embedded double quotes are doubled so a
    hostile table/column name cannot inject another statement."""
    return '"' + str(name).replace('"', '""') + '"'


def inspect_full_cycle(db: Path) -> dict[str, Any]:
    result: dict[str, Any] = {"path": str(db), "stages": {}, "tables": []}
    if not db.exists():
        return result
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=3)
    conn.row_factory = sqlite3.Row
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        result["tables"] = tables
        # Discover a table with stage/state-like columns instead of hard-coding a historical schema.
        for table in tables:
            try:
                cols = [r[1] for r in conn.execute(
                    "PRAGMA table_info(" + _quote_identifier(table) + ")"
                ).fetchall()]
            except Exception:
                continue
            lower = {c.lower(): c for c in cols}
            stage_col = next((lower[k] for k in ("stage", "stage_name", "name", "step") if k in lower), None)
            state_col = next((lower[k] for k in ("state", "status", "stage_state") if k in lower), None)
            if not stage_col or not state_col:
                continue
            try:
                rows = conn.execute(
                    f"SELECT {_quote_identifier(stage_col)}, {_quote_identifier(state_col)}"
                    f" FROM {_quote_identifier(table)}"
                ).fetchall()
            except Exception:
                continue
            for row in rows:
                stage = str(row[0] or "").strip()
                state = str(row[1] or "").strip().lower()
                if stage:
                    result["stages"][stage] = state
        return result
    finally:
        conn.close()


def find_resume_state(root: Path, project_id: str) -> dict[str, Any]:
    candidates = [
        root / "data" / "analyses" / project_id / "optimization23_resume_state.json",
        root / "data" / "work_control" / "optimization23_resume_state.json",
        root / "data" / "diagnostics" / "optimization23_resume_state.json",
    ]
    candidates += list((root / "data" / "analyses" / project_id).glob("*resume*state*.json")) if (root / "data" / "analyses" / project_id).exists() else []
    for p in candidates:
        if p.exists():
            d = _safe_json(p)
            if d:
                d["_path"] = str(p)
                return d
    return {}


def source_video_for_project(root: Path, project_id: str) -> Path:
    """Return the canonical local source path used by the native FullCycle run."""
    return root / "data" / "downloads" / f"{project_id}.mp4"


def source_video_dependency_reason(root: Path, project_id: str, source_video: Path) -> str:
    """Describe a missing source without attempting any network recovery."""
    if source_video.is_file() and source_video.stat().st_size > 0:
        return "source_video_available"
    diagnostic = _safe_json(root / "data" / "downloads" / f"{project_id}.download_diagnostic.json")
    attempts = diagnostic.get("attempts") if isinstance(diagnostic.get("attempts"), list) else []
    errors = " ".join(str(item.get("error") or "") for item in attempts if isinstance(item, dict)).lower()
    if "removed by the uploader" in errors:
        return "source_video_removed_by_uploader"
    if str(diagnostic.get("selected_strategy") or "") == "cache_existing":
        return "source_video_missing_from_local_cache"
    return "source_video_missing"


def derive_project_work(root: Path, project_dir: Path) -> list[WorkUnit]:
    project_id = project_dir.name
    db = project_dir / "full_cycle.sqlite"
    full = inspect_full_cycle(db)
    resume = find_resume_state(root, project_id)
    source_video = source_video_for_project(root, project_id)
    source_reason = source_video_dependency_reason(root, project_id, source_video)
    stages = dict(full.get("stages") or {})

    resume_stage = str(resume.get("stage") or resume.get("resume_stage") or resume.get("next_stage") or "").strip()
    if resume_stage and resume_stage not in stages:
        stages[resume_stage] = "pending"

    work: list[WorkUnit] = []
    for stage, state in stages.items():
        s = str(state).lower()
        if s in TERMINAL_STATES:
            continue
        if s not in NONTERMINAL_STATES and stage != resume_stage:
            continue
        input_fp = stable_hash({
            "project": project_id,
            "stage": stage,
            "db": _file_fingerprint(db) if db.exists() else "missing",
            "resume": resume.get("input_fingerprint") or _file_fingerprint(Path(resume.get("_path"))) if resume.get("_path") else "",
            "source_video": _file_fingerprint(source_video) if source_video.is_file() else "missing",
        })
        operation = "project.resume_stage"
        effects = ("read_disk", "write_disk")
        total_units = 1
        observed_state = WorkState.PENDING
        next_action = "queue"
        reason = f"derived_from_authoritative_state:{s or 'unknown'}"
        if stage in {"dubbing", "multilingual_media"}:
            operation = "media.create_or_resume"
            effects = ("read_disk", "write_disk", "spawn_process")
            if source_reason != "source_video_available":
                observed_state = WorkState.WAITING_DEPENDENCY
                next_action = "await_authorized_source_video"
                reason = f"{source_reason}:provide_authorized_local_source"
            # Preserve known segment counts only if a trustworthy state file exposes them.
            for key in ("total_units", "segments_total", "segment_count"):
                val = resume.get(key)
                if isinstance(val, int) and val > 0:
                    total_units = val
                    break
        # Materialize the bounded native resume plan only for the audited project.
        resume_next_action = "materialize_native_resume"
        if project_id == "Go6jmDIQEYs" and operation == "media.create_or_resume" and observed_state != WorkState.WAITING_DEPENDENCY:
            from novelfinder.services.native_resume_materializer import materialize_resume_plan
            _plan = materialize_resume_plan(project_id=project_id, stage=stage, input_fingerprint=input_fp or "go6-unfingerprinted", total_units=total_units)
            resume_next_action = _plan["next_action"]
        # Work identity must survive telemetry and SQLite mtime updates during an active run.
        # input_fingerprint remains available for reconciliation, while this key prevents duplicate work rows.
        wid = stable_hash({"project": project_id, "stage": stage, "operation": operation})[:32]
        work.append(WorkUnit(
            work_id=wid,
            goal_id=f"project:{project_id}:complete",
            project_id=project_id,
            stage=stage,
            operation=operation,
            input_fingerprint=input_fp,
            observed_state=observed_state,
            next_action=next_action if observed_state == WorkState.WAITING_DEPENDENCY else (resume_next_action if operation == "media.create_or_resume" else next_action),
            reason=reason,
            effects=effects,
            total_units=total_units,
            accounted_units=0,
            priority=0.95 if stage in {"dubbing", "multilingual_media"} else 0.6,
            metadata={"full_cycle": str(db), "resume_state": resume.get("_path", ""), "source_state": s, "source_video": str(source_video), "source_video_available": source_reason == "source_video_available", "source_video_dependency_reason": source_reason},
        ))
    return work


def discover_required_work(root: Path) -> list[WorkUnit]:
    analyses = root / "data" / "analyses"
    if not analyses.exists():
        return []
    out: list[WorkUnit] = []
    for project_dir in sorted(p for p in analyses.iterdir() if p.is_dir()):
        if (project_dir / "full_cycle.sqlite").exists():
            out.extend(derive_project_work(root, project_dir))
        # Selective resume requests are durable inputs. Materialize them into
        # the canonical SQLite queue so the controller can claim them; the
        # request hash keeps repeated scans idempotent.
        request_paths = list(project_dir.rglob("*_resume_request.json"))
        for request_path in request_paths:
            request = _safe_json(request_path)
            if str(request.get("mode") or "") != "selective_resume":
                continue
            project_id = str(request.get("work_id") or project_dir.name)
            batch_hash = str(request.get("batch_sha256") or stable_hash(request))
            work_id = stable_hash({"project": project_id, "stage": request.get("stage", "dubbing"), "batch": batch_hash})[:32]
            out.append(WorkUnit(
                work_id=work_id,
                goal_id=f"project:{project_id}:complete",
                project_id=project_id,
                stage=str(request.get("stage") or "dubbing"),
                # Reuse the registered native media executor; selective mode
                # remains explicit in metadata and keeps the missing batch.
                operation="media.create_or_resume",
                input_fingerprint=batch_hash,
                observed_state=WorkState.QUEUED,
                next_action="claim_selective_resume",
                reason="durable_resume_request_discovered",
                effects=("read_disk", "write_disk", "spawn_process"),
                total_units=int(request.get("missing_segment_count") or 0),
                accounted_units=0,
                priority=0.99,
                metadata={"request_path": str(request_path), "batch_path": str(request.get("missing_batch_path") or ""), "target_language": str(request.get("target_language") or ""), "selective_resume": True, "resume_operation": "dubbing_selective_resume"},
            ))
    return out



def native_media_active(root: Path, project_id: str, freshness_seconds: float = 120.0) -> tuple[bool, str]:
    # Reuse existing runtime evidence to avoid issuing duplicate resume wakes while media is physically active.
    snapshot = root / "data" / "diagnostics" / "a11313a_codex_solo" / "status_snapshot.json"
    data = _safe_json(snapshot) if snapshot.exists() else {}
    if data.get("media_execution") is True:
        return True, "status_snapshot_media_execution"
    project = root / "data" / "analyses" / project_id
    now = time.time()
    if project.exists():
        for p in project.rglob("longform_streaming_a151_runtime.json"):
            try:
                if now - p.stat().st_mtime <= freshness_seconds:
                    return True, f"recent_streaming_telemetry:{p.name}"
            except OSError:
                pass
    return False, "no_recent_media_activity"

def native_wake_path(root: Path) -> Path:
    return root / "data" / "work_control" / "autoresume_wake.json"


def write_native_wake(root: Path, work: WorkUnit, *, controller_epoch: int, min_reemit_seconds: float = 30.0) -> tuple[bool, str]:
    path = native_wake_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    existing = _safe_json(path) if path.exists() else {}
    if existing:
        existing_project = str(existing.get("video_id") or existing.get("project_id") or "")
        existing_created = existing.get("created_at_unix") or existing.get("created_at_epoch")
        try:
            age = now - float(existing_created)
        except Exception:
            age = 999999.0
        if existing_project and existing_project != work.project_id and age < min_reemit_seconds:
            return False, "fresh_wake_for_other_project"
        if existing.get("work_id") == work.work_id and age < min_reemit_seconds:
            return False, "fresh_duplicate_wake"

    payload = {
        "version": "A1.13.13A.10.8",
        "action": "create_or_resume",
        "wake_action": "create_or_resume",
        "project_id": work.project_id,
        "video_id": work.project_id,
        "run_id": work.metadata.get("run_id", ""),
        "stage": work.stage,
        "work_id": work.work_id,
        "input_fingerprint": work.input_fingerprint,
        "checkpoint_reset": False,
        "preserve_existing_artifacts": True,
        "selective_resume": True,
        "reason": "sovereign_runtime_required_work_materialization",
        "controller_epoch": controller_epoch,
        "created_at_unix": now,
    }
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    raw = json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True) + "\n"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return True, "wake_written"
