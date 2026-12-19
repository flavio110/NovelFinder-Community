from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "A1.13.12.9-producer-backed-dubbing-guard-2"
STAGE = "dubbing"
TERMINAL = {
    "complete", "complete_with_warning", "completed", "done", "success",
    "passed", "skipped", "cancelled", "obsolete",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    for attempt in range(7):
        try:
            os.replace(temp, path)
            return
        except OSError:
            if attempt == 6:
                raise
            time.sleep(min(0.25, 0.025 * (2 ** attempt)))


def _parse_sqlite_time(value: Any) -> float:
    text = str(value or "").strip()
    if not text:
        return 0.0
    for item in (text, text.replace(" ", "T", 1)):
        try:
            dt = datetime.fromisoformat(item.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except Exception:
            pass
    return 0.0


def _ro_state(db: Path) -> dict[str, Any]:
    uri = "file:" + db.as_posix() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=3.0)
    conn.row_factory = sqlite3.Row
    try:
        tables = {str(x[0]) for x in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if not {"full_cycle_runs", "full_cycle_stages"}.issubset(tables):
            return {}
        run = conn.execute(
            """
            SELECT * FROM full_cycle_runs
            WHERE lower(COALESCE(status,'')) NOT IN
              ('complete','completed','done','success','passed','cancelled','obsolete')
            ORDER BY updated_at DESC, created_at DESC LIMIT 1
            """
        ).fetchone()
        if run is None:
            return {}
        run_id = str(run["run_id"] or "")
        stages = [dict(x) for x in conn.execute(
            "SELECT * FROM full_cycle_stages WHERE run_id=? ORDER BY stage_order", (run_id,)
        ).fetchall()]
        return {"run": dict(run), "stages": stages}
    finally:
        conn.close()


def _snapshot_exact(db: Path, run_id: str) -> dict[str, Any]:
    uri = "file:" + db.as_posix() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=3.0)
    conn.row_factory = sqlite3.Row
    try:
        run = conn.execute("SELECT * FROM full_cycle_runs WHERE run_id=? LIMIT 1", (run_id,)).fetchone()
        stages = [dict(x) for x in conn.execute(
            "SELECT * FROM full_cycle_stages WHERE run_id=? ORDER BY stage_order", (run_id,)
        ).fetchall()]
        latest = None
        if run is not None:
            latest = conn.execute(
                """
                SELECT * FROM full_cycle_runs
                WHERE video_id=? AND lower(COALESCE(status,'')) NOT IN
                  ('complete','completed','done','success','passed','cancelled','obsolete')
                ORDER BY updated_at DESC, created_at DESC LIMIT 1
                """,
                (str(run["video_id"] or ""),),
            ).fetchone()
        return {
            "run": dict(run) if run is not None else {},
            "stages": stages,
            "latest_recoverable": dict(latest) if latest is not None else {},
        }
    finally:
        conn.close()


def _stage_map(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(row.get("stage") or ""): dict(row) for row in snapshot.get("stages") or []}


def _sqlite_backup(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(source), timeout=5.0)
    dst = sqlite3.connect(str(destination), timeout=5.0)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    if not destination.is_file() or destination.stat().st_size <= 0:
        raise RuntimeError("SQLITE_BACKUP_INVALID")


def _restore_sqlite(backup: Path, target: Path) -> None:
    src = sqlite3.connect(str(backup), timeout=5.0)
    dst = sqlite3.connect(str(target), timeout=5.0)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _select_checkpoint(root: Path, video_id: str) -> dict[str, Any]:
    folder = root / "data" / "checkpoints" / "dubbing"
    best: dict[str, Any] = {}
    if not folder.is_dir():
        return best
    for path in folder.glob("*.json"):
        data = _read_json(path)
        source = str(data.get("source") or "")
        if video_id.casefold() not in source.casefold():
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        item = {
            "path": str(path),
            "mtime": stat.st_mtime,
            "mtime_ns": stat.st_mtime_ns,
            "age_seconds": max(0.0, time.time() - stat.st_mtime),
            "sha256": sha256(path),
            "size": stat.st_size,
            "source": source,
            "status": str((((data.get("stages") or {}).get("pipeline") or {}).get("status") or data.get("status") or "")),
        }
        if not best or float(item["mtime"]) > float(best.get("mtime") or 0.0):
            best = item
    return best


def _latest_artifact(project_dir: Path) -> dict[str, Any]:
    """Observe compact progress surfaces instead of walking the full TTS cache.

    The project can contain tens of thousands of WAV files.  The guard runs every
    supervisor cycle, so it deliberately watches durable progress/transaction
    files and final outputs only.  Checkpoint movement remains an independent
    signal.
    """
    root = project_dir / "multimedia_v090"
    if not root.is_dir():
        return {"exists": False, "age_seconds": 10**9, "latest_path": "", "count": 0, "latest_mtime": 0.0}
    candidates: list[Path] = []
    fixed = [
        root / "dubbing_progress.json",
        root / "final_mux_state.json",
        root / "turbo_dubbing_report.json",
        root / "progressive_mix" / "progressive_mix_state.json",
    ]
    candidates.extend(path for path in fixed if path.is_file())
    for folder, pattern in (
        (root / ".novelfinder_artifact_transactions", "*.json"),
        (root / "progressive_mix", "*.json"),
    ):
        if folder.is_dir():
            try:
                candidates.extend(path for path in folder.glob(pattern) if path.is_file())
            except OSError:
                pass
    try:
        for pattern in ("*dubbed*.mp4", "*dubbed*.wav", "*dubbed*.mp3", "*dublad*.mp4", "*dublad*.wav"):
            candidates.extend(path for path in root.glob(pattern) if path.is_file())
    except OSError:
        pass
    latest_mtime = 0.0
    latest_path = ""
    seen: set[str] = set()
    count = 0
    for path in candidates:
        key = str(path).casefold()
        if key in seen:
            continue
        seen.add(key)
        count += 1
        try:
            mt = path.stat().st_mtime
        except OSError:
            continue
        if mt > latest_mtime:
            latest_mtime = mt
            latest_path = str(path)
    age = max(0.0, time.time() - latest_mtime) if latest_mtime else 10**9
    return {
        "exists": bool(latest_mtime), "age_seconds": age, "latest_mtime": latest_mtime,
        "latest_path": latest_path, "count": count,
    }


def _runtime(root: Path, video_id: str, checkpoint: dict[str, Any]) -> dict[str, Any]:
    source = str(checkpoint.get("source") or "")
    if not source:
        source = str(root / "data" / "downloads" / (video_id + ".mp4"))
    try:
        from novelfinder.services.dubbing import dubbing_runtime_status
        value = dubbing_runtime_status(
            Path(source),
            output_dir=root / "data" / "analyses" / video_id / "multimedia_v090",
        )
        return value if isinstance(value, dict) else {"active": False}
    except Exception as exc:
        # Fail closed: an unavailable runtime detector is not authority to mutate.
        return {"active": False, "detector_error": f"{type(exc).__name__}:{exc}", "detector_ok": False}


def inspect_db(root: Path, db: Path, *, stale_seconds: float = 300.0) -> dict[str, Any]:
    state = _ro_state(db)
    if not state:
        return {"db": str(db), "eligible": False, "reason": "no_recoverable_run"}
    run = state["run"]
    stages = state["stages"]
    run_id = str(run.get("run_id") or "")
    video_id = str(run.get("video_id") or db.parent.name)
    running = [x for x in stages if str(x.get("status") or "").casefold() == "running"]
    if len(running) != 1 or str(running[0].get("stage") or "") != STAGE:
        return {
            "db": str(db), "run_id": run_id, "video_id": video_id,
            "eligible": False, "reason": "running_set_not_exact_dubbing",
            "running_stages": [str(x.get("stage") or "") for x in running],
        }
    dubbing = running[0]
    stage_epoch = _parse_sqlite_time(dubbing.get("updated_at") or dubbing.get("started_at"))
    stage_age = max(0.0, time.time() - stage_epoch) if stage_epoch else 10**9
    checkpoint = _select_checkpoint(root, video_id)
    artifact = _latest_artifact(db.parent)
    runtime = _runtime(root, video_id, checkpoint)
    detector_ok = not bool(runtime.get("detector_error"))
    cp_age = float(checkpoint.get("age_seconds") or 10**9)
    artifact_age = float(artifact.get("age_seconds") or 10**9)
    active = bool(runtime.get("active"))
    checkpoint_match = bool(checkpoint and video_id.casefold() in str(checkpoint.get("source") or "").casefold())
    eligible = bool(
        detector_ok
        and stage_age >= stale_seconds
        and cp_age >= stale_seconds
        and artifact_age >= stale_seconds
        and not active
        and checkpoint_match
    )
    reasons: list[str] = []
    if stage_age >= stale_seconds:
        reasons.append("running_stage_stale")
    if cp_age >= stale_seconds:
        reasons.append("checkpoint_stale")
    if artifact_age >= stale_seconds:
        reasons.append("artifacts_stale")
    if not active:
        reasons.append("no_runtime_or_live_lock")
    if not detector_ok:
        reasons.append("runtime_detector_failed_fail_closed")
    if not checkpoint_match:
        reasons.append("checkpoint_identity_not_proven")
    return {
        "db": str(db),
        "run_id": run_id,
        "video_id": video_id,
        "eligible": eligible,
        "reason": "orphan_proven" if eligible else "producer_recent_or_authority_unproven",
        "reasons": reasons,
        "stage": {
            "status": dubbing.get("status"), "attempts": dubbing.get("attempts"),
            "started_at": dubbing.get("started_at"), "updated_at": dubbing.get("updated_at"),
            "age_seconds": stage_age,
        },
        "checkpoint": checkpoint,
        "artifact": artifact,
        "runtime": runtime,
        "stale_seconds": stale_seconds,
    }


def _validate_recovery(
    before: dict[str, Any],
    after: dict[str, Any],
    checkpoint_sha_before: str,
    checkpoint_sha_after: str,
    run_id: str,
) -> dict[str, Any]:
    bmap = _stage_map(before)
    amap = _stage_map(after)
    failures: list[str] = []
    if set(bmap) != set(amap):
        failures.append("stage_set_changed")
    bd = bmap.get(STAGE) or {}
    ad = amap.get(STAGE) or {}
    if str(bd.get("status") or "").casefold() != "running":
        failures.append("before_dubbing_not_running")
    if str(ad.get("status") or "").casefold() != "pending":
        failures.append("after_dubbing_not_pending")
    if int(ad.get("attempts") or 0) != int(bd.get("attempts") or 0):
        failures.append("attempts_changed")
    if str(ad.get("artifacts_json") or "") != str(bd.get("artifacts_json") or ""):
        failures.append("dubbing_artifacts_changed")
    if str(ad.get("details_json") or "") != str(bd.get("details_json") or ""):
        failures.append("dubbing_details_changed")
    for name, brow in bmap.items():
        if name == STAGE:
            continue
        if brow != (amap.get(name) or {}):
            failures.append("non_target_stage_changed:" + name)
    if checkpoint_sha_before != checkpoint_sha_after:
        failures.append("checkpoint_changed")
    latest = after.get("latest_recoverable") or {}
    if str(latest.get("run_id") or "") != run_id:
        failures.append("latest_recoverable_changed")
    run_after = after.get("run") or {}
    if str(run_after.get("run_id") or "") != run_id or str(run_after.get("status") or "").casefold() != "running":
        failures.append("run_state_invalid")
    return {"ok": not failures, "failures": failures, "before_dubbing": bd, "after_dubbing": ad}


def _recover_one(root: Path, db: Path, evidence: dict[str, Any]) -> dict[str, Any]:
    run_id = str(evidence.get("run_id") or "")
    video_id = str(evidence.get("video_id") or "")
    checkpoint_path = Path(str((evidence.get("checkpoint") or {}).get("path") or ""))
    if not checkpoint_path.is_file():
        raise RuntimeError("CHECKPOINT_MISSING_BEFORE_RECOVERY")
    before = _snapshot_exact(db, run_id)
    latest = before.get("latest_recoverable") or {}
    if str(latest.get("run_id") or "") != run_id:
        raise RuntimeError("TARGET_NOT_LATEST_RECOVERABLE")
    bmap = _stage_map(before)
    running = [name for name, row in bmap.items() if str(row.get("status") or "").casefold() == "running"]
    if running != [STAGE]:
        raise RuntimeError("RUNNING_SET_CHANGED:" + json.dumps(running))
    checkpoint_sha_before = sha256(checkpoint_path)
    artifact_before = _latest_artifact(db.parent)

    # Last race gate immediately before the transaction.
    fresh = inspect_db(root, db, stale_seconds=float(evidence.get("stale_seconds") or 300.0))
    if not fresh.get("eligible"):
        return {"status": "RACE_ABORT_NO_MUTATION", "fresh": fresh}
    if sha256(checkpoint_path) != checkpoint_sha_before:
        return {"status": "CHECKPOINT_MOVED_NO_MUTATION"}

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    backup_db = (
        root / "data" / "diagnostics" / "a113_completion" / "a113129_guard_backups"
        / f"{video_id}_{run_id[:12]}_{stamp}.sqlite"
    )
    _sqlite_backup(db, backup_db)

    # Backup itself takes time. Revalidate both checkpoint and rows before mutation.
    if sha256(checkpoint_path) != checkpoint_sha_before:
        return {"status": "CHECKPOINT_MOVED_AFTER_BACKUP_NO_MUTATION", "backup_db": str(backup_db)}
    after_backup = _snapshot_exact(db, run_id)
    if _stage_map(after_backup) != _stage_map(before):
        return {"status": "FULLCYCLE_MOVED_AFTER_BACKUP_NO_MUTATION", "backup_db": str(backup_db)}
    runtime_now = _runtime(root, video_id, evidence.get("checkpoint") or {})
    if bool(runtime_now.get("active")) or bool(runtime_now.get("detector_error")):
        return {"status": "PRODUCER_REVIVED_OR_DETECTOR_FAILED_NO_MUTATION", "runtime": runtime_now, "backup_db": str(backup_db)}

    from novelfinder.services.full_cycle import FullCycleStore
    from novelfinder.services.pipeline_state_authority_v2 import recover_interrupted_cycle

    store = FullCycleStore(db)
    dead_activity = {
        "app_alive": False, "state": "stopped", "display_state": "stopped",
        "heartbeat_age_seconds": 999999.0, "stage": STAGE, "kind": STAGE,
    }
    recovery: dict[str, Any] = {}
    try:
        recovery = recover_interrupted_cycle(store, run_id, dead_activity)
        reopened = [str(x) for x in recovery.get("reopened_stages") or []]
        if reopened != [STAGE] or str(recovery.get("resumed_from") or "") != STAGE:
            raise RuntimeError("CANONICAL_RECOVERY_UNEXPECTED:" + json.dumps(recovery, default=str))
        try:
            store.write_report(run_id)
        except TypeError:
            store.write_report(run_id, db.parent / "full_cycle_report.json")
        after = _snapshot_exact(db, run_id)
        validation = _validate_recovery(before, after, checkpoint_sha_before, sha256(checkpoint_path), run_id)
        if not validation.get("ok"):
            raise RuntimeError("RECOVERY_INVARIANT_FAILED:" + json.dumps(validation.get("failures") or []))
        # Artifact movement during the tiny transaction is not an error by itself,
        # but it is recorded. Checkpoint immutability is the hard invariant.
        artifact_after = _latest_artifact(db.parent)
        return {
            "status": "RECOVERED_ORPHAN",
            "db": str(db), "run_id": run_id, "video_id": video_id,
            "backup_db": str(backup_db), "backup_sha256": sha256(backup_db),
            "checkpoint": str(checkpoint_path), "checkpoint_sha256": checkpoint_sha_before,
            "artifact_before": artifact_before, "artifact_after": artifact_after,
            "recovery": recovery, "validation": validation,
        }
    except Exception:
        _restore_sqlite(backup_db, db)
        restored = _snapshot_exact(db, run_id)
        if _stage_map(restored) != _stage_map(before):
            raise RuntimeError("ROLLBACK_SQLITE_VERIFICATION_FAILED")
        if sha256(checkpoint_path) != checkpoint_sha_before:
            raise RuntimeError("CHECKPOINT_CHANGED_DURING_FAILED_RECOVERY")
        raise


def reconcile_orphan_dubbing(
    root: Path | str,
    *,
    stale_seconds: float = 300.0,
    dry_run: bool = False,
    target_video_id: str = "",
    target_run_id: str = "",
) -> dict[str, Any]:
    root = Path(root).resolve()
    analyses = root / "data" / "analyses"
    report_path = root / "data" / "diagnostics" / "a113_completion" / "a113129_producer_guard_latest.json"
    result: dict[str, Any] = {
        "version": VERSION, "at": utc_now(), "root": str(root), "dry_run": bool(dry_run),
        "stale_seconds": float(stale_seconds), "checked": [], "recovered": [],
        "target_video_id": str(target_video_id or ""), "target_run_id": str(target_run_id or ""),
        "safety": {
            "direct_dubbing_call": False, "reset_from_stage": False,
            "checkpoint_reset": False, "tts_cache_deleted": False,
            "sqlite_backup_before_recovery": True,
        },
    }
    if not analyses.is_dir():
        result["status"] = "NO_ANALYSES"
        _atomic_json(report_path, result)
        return result

    dbs = list(analyses.glob("*/full_cycle.sqlite"))
    if target_video_id:
        dbs = [db for db in dbs if db.parent.name == str(target_video_id)]
    for db in dbs:
        evidence = inspect_db(root, db, stale_seconds=stale_seconds)
        result["checked"].append(evidence)
        if target_run_id and str(evidence.get("run_id") or "") != str(target_run_id):
            continue
        if not evidence.get("eligible") or dry_run:
            continue
        try:
            recovered = _recover_one(root, db, evidence)
            if recovered.get("status") == "RECOVERED_ORPHAN":
                result["recovered"].append(recovered)
            else:
                result.setdefault("deferred", []).append(recovered)
        except Exception as exc:
            result.setdefault("errors", []).append({
                "db": str(db), "run_id": str(evidence.get("run_id") or ""),
                "error": f"{type(exc).__name__}:{exc}",
            })
    if result.get("errors"):
        result["status"] = "GUARD_ERROR"
    elif result["recovered"]:
        result["status"] = "RECOVERED_ORPHAN"
    else:
        result["status"] = "NO_ORPHAN_RECOVERED"
    _atomic_json(report_path, result)
    return result
