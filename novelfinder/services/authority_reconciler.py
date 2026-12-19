from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any
import json
import os
import sqlite3
import tempfile
import time
import datetime as dt

from novelfinder.services.execution_semantics import liveness_classification
from novelfinder.services.execution_truth_store import TruthStore
from novelfinder.services.semantic_work_compiler import TERMINAL, compile_stage_work


WAKE_RELATIVE = Path("data") / "diagnostics" / "boot_guardian" / "autoresume_wake.json"


def _safe_json(raw: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if raw in (None, ""):
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def read_full_cycle(db_path: Path) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    if not db_path.is_file():
        return None, []
    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        run = conn.execute(
            "SELECT * FROM full_cycle_runs ORDER BY COALESCE(updated_at,created_at) DESC LIMIT 1"
        ).fetchone()
        if not run:
            return None, []
        run_dict = dict(run)
        stages = [dict(row) for row in conn.execute(
            "SELECT * FROM full_cycle_stages WHERE run_id=? ORDER BY stage_order",
            (str(run_dict.get('run_id') or ''),),
        ).fetchall()]
        return run_dict, stages
    finally:
        conn.close()


def discover_full_cycle_dbs(root: Path) -> list[Path]:
    base = root / "data" / "analyses"
    if not base.is_dir():
        return []
    return sorted(base.glob("*/full_cycle.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)


def explicit_dubbing_pause(root: Path, run: dict[str, Any], stage: dict[str, Any]) -> dict[str, Any] | None:
    """Return the durable user pause that forbids a boot-time dubbing wake.

    A stage with ``blocked`` status can mean a crash or an intentional pause.
    Only the latter is a user authority boundary, and it must be respected by
    the native reconciler before it emits the app's autoresume mailbox.
    """
    if str(stage.get("stage") or "").casefold() != "dubbing":
        return None
    video_id = str(run.get("video_id") or "").strip()
    if not video_id or any(part in {"", ".", ".."} for part in Path(video_id).parts):
        return None
    analyses_root = (Path(root) / "data" / "analyses").resolve()
    project = (analyses_root / video_id).resolve()
    if not project.is_relative_to(analyses_root):
        return None
    if not project.is_dir():
        return None
    try:
        candidates = sorted(project.rglob(".novelfinder_dubbing_pause.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for path in candidates[:12]:
        try:
            payload = _safe_json(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if isinstance(payload, dict) and payload.get("pause_requested") is True:
            return {"path": str(path), "reason": str(payload.get("reason") or "Pausa solicitada pelo usuário."), "requested_at": payload.get("requested_at")}
    return None


def _parse_wall_time(value: Any) -> float | None:
    if value in (None, ""):
        return None
    text = str(value).strip().replace("Z", "+00:00")
    for parser in (
        lambda x: dt.datetime.fromisoformat(x).timestamp(),
        lambda x: dt.datetime.strptime(x, "%Y-%m-%d %H:%M:%S").timestamp(),
    ):
        try:
            return float(parser(text))
        except Exception:
            pass
    return None


def stage_requires_materialization(stage: dict[str, Any], *, stale_after_seconds: float = 120.0) -> bool:
    status = str(stage.get("status") or "").casefold()
    if status in TERMINAL:
        return False
    if status in {"pending", "retry", "failed", "blocked"}:
        return True
    if status == "running":
        updated = _parse_wall_time(stage.get("updated_at") or stage.get("started_at"))
        return updated is None or (time.time() - updated) > max(30.0, float(stale_after_seconds))
    return True


def choose_required_stage(run: dict[str, Any], stages: list[dict[str, Any]]) -> dict[str, Any] | None:
    if str(run.get("status") or "").casefold() in {"complete", "completed", "canceled", "cancelled"}:
        return None
    for stage in stages:
        if str(stage.get("status") or "").casefold() not in TERMINAL:
            return stage if stage_requires_materialization(stage) else None
    return None


def _wake_payload(work: dict[str, Any]) -> dict[str, Any]:
    source = ((work.get("metadata") or {}).get("source") or {})
    return {
        "version": "A1.13.13A.11.3.2",
        "action": "wake_existing_full_cycle",
        "wake_action": "wake_existing_full_cycle",
        "run_id": str(work.get("run_id") or ""),
        "video_id": str((work.get("metadata") or {}).get("video_id") or source.get("video_id") or ""),
        "stage": str(work.get("stage") or ""),
        "reason": "universal_truth_reconciler_missing_execution_materialization",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "checkpoint_reset": False,
        "preserve_existing_artifacts": True,
        "selective_resume": True,
        "work_id": str(work.get("work_id") or ""),
        "input_fingerprint": str(work.get("input_fingerprint") or ""),
    }


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError:
            pass


class AuthorityReconciler:
    def __init__(self, root: Path | str, store: TruthStore, controller_epoch: int) -> None:
        self.root = Path(root)
        self.store = store
        self.controller_epoch = int(controller_epoch)
        self.wake_path = self.root / WAKE_RELATIVE

    def _suppress_user_paused_wakes(self, *, run_id: str, video_id: str) -> int:
        """Quarantine only wake requests for a deliberately paused dubbing run."""
        suppressed = 0
        if self.wake_path.is_file():
            try:
                current = _safe_json(self.wake_path.read_text(encoding="utf-8"))
            except OSError:
                current = {}
            matches = (
                isinstance(current, dict)
                and current.get("action") == "wake_existing_full_cycle"
                and str(current.get("run_id") or "") == run_id
                and str(current.get("video_id") or "") == video_id
                and str(current.get("stage") or "").casefold() == "dubbing"
            )
            if matches:
                archive = self.wake_path.with_name(
                    f"autoresume_wake_paused_{int(time.time())}_{run_id[:12]}.json"
                )
                try:
                    os.replace(self.wake_path, archive)
                    suppressed += 1
                except OSError:
                    pass
        for row in self.store.pending_outbox("native_autoresume_wake"):
            payload = _safe_json(row.get("payload_json"))
            matches = (
                isinstance(payload, dict)
                and payload.get("action") == "wake_existing_full_cycle"
                and str(payload.get("run_id") or "") == run_id
                and str(payload.get("video_id") or "") == video_id
                and str(payload.get("stage") or "").casefold() == "dubbing"
            )
            if matches:
                self.store.mark_outbox_delivered(int(row["id"]))
                suppressed += 1
        return suppressed

    def reconcile_once(self) -> dict[str, Any]:
        report: dict[str, Any] = {
            "version": "A1.13.13A.10.7.2-authority-reconciler-v1",
            "at": time.time(),
            "dbs_seen": 0,
            "materialized": 0,
            "wake_enqueued": 0,
            "wake_delivered": 0,
            "inconsistent": 0,
            "details": [],
        }
        for db_path in discover_full_cycle_dbs(self.root):
            report["dbs_seen"] += 1
            try:
                run, stages = read_full_cycle(db_path)
            except Exception as exc:
                report["details"].append({"db": str(db_path), "error": f"{type(exc).__name__}:{exc}"})
                continue
            if not run:
                continue
            required = choose_required_stage(run, stages)
            if not required:
                continue
            pause = explicit_dubbing_pause(self.root, run, required)
            if pause:
                suppressed = self._suppress_user_paused_wakes(
                    run_id=str(run.get("run_id") or ""),
                    video_id=str(run.get("video_id") or ""),
                )
                report["details"].append({
                    "db": str(db_path), "run_id": str(run.get("run_id") or ""),
                    "stage": str(required.get("stage") or ""),
                    "status": "USER_PAUSE_RESPECTED", "pause": pause,
                    "wake_suppressed": suppressed,
                })
                # This is the earliest incomplete stage.  Later stages must
                # not advance while its user-authorized pause is in force.
                break
            work = compile_stage_work(run=run, stage=required, db_path=db_path, controller_epoch=self.controller_epoch)
            existing = self.store.get_work(work.work_id)
            same_generation = bool(existing and existing.get("input_fingerprint") == work.input_fingerprint)
            if same_generation and existing.get("observed_state") not in {"completed", "canceled"}:
                work_dict = existing
            else:
                self.store.upsert_work(work, event_type="reconcile_materialize")
                report["materialized"] += 1
                work_dict = self.store.get_work(work.work_id) or asdict(work)
            state = liveness_classification(
                desired_nonterminal=True,
                progress_delta=0.0,
                waiting_reason="",
                recovery_active=False,
                terminal=False,
            )
            if state == "inconsistent":
                report["inconsistent"] += 1
            payload = _wake_payload(work_dict)
            # One durable wake per immutable work generation. Recovery must advance
            # state or change the input fingerprint; elapsed time alone is not work.
            dedupe_key = TruthStore.stable_id("wake_runtime_contract_v2", work.work_id, work.input_fingerprint)
            if self.store.enqueue_outbox("native_autoresume_wake", payload, dedupe_key):
                report["wake_enqueued"] += 1
            report["details"].append({
                "db": str(db_path),
                "run_id": work.run_id,
                "stage": work.stage,
                "work_id": work.work_id,
                "liveness": state,
            })
            # Only one latest active full-cycle run is acted on per reconciliation pass.
            break
        report["wake_delivered"] += self.deliver_outbox()
        return report

    def deliver_outbox(self) -> int:
        delivered = 0
        for row in self.store.pending_outbox("native_autoresume_wake"):
            payload = _safe_json(row.get("payload_json"))
            if not isinstance(payload, dict) or payload.get("action") != "wake_existing_full_cycle":
                self.store.mark_outbox_delivered(int(row["id"]))
                continue
            # Do not overwrite a newer/different valid wake. If the same work is already present, mark delivered.
            existing = None
            if self.wake_path.is_file():
                try:
                    existing = json.loads(self.wake_path.read_text(encoding="utf-8"))
                except Exception:
                    existing = None
            if isinstance(existing, dict) and existing.get("action") == "wake_existing_full_cycle":
                same = existing.get("work_id") == payload.get("work_id") and existing.get("input_fingerprint") == payload.get("input_fingerprint")
                if same:
                    self.store.mark_outbox_delivered(int(row["id"]))
                    delivered += 1
                    continue
                # Never clobber a different fresh native wake. It may belong to another project/stage.
                created = _parse_wall_time(existing.get("created_at"))
                fresh = created is not None and (time.time() - created) <= 300.0
                if fresh:
                    continue
            atomic_write_json(self.wake_path, payload)
            self.store.mark_outbox_delivered(int(row["id"]))
            delivered += 1
        return delivered
