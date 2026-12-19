from __future__ import annotations

from pathlib import Path
import json
import os
import socket
import threading
import time
import traceback
from typing import Any

from .sovereign_runtime_models_a11313a108 import WorkState, classify_failure, stable_hash
from .sovereign_runtime_math_a11313a108 import work_conservation
from .sovereign_runtime_store_a11313a108 import SovereignStore
from .sovereign_runtime_world_a11313a108 import discover_required_work, native_media_active


class SovereignController:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.store = SovereignStore(self.root)
        self.owner = f"{socket.gethostname()}:{os.getpid()}:{id(self)}"
        self.epoch: int | None = None
        self.stop_event = threading.Event()
        self.status_path = self.root / "data" / "work_control" / "sovereign_runtime" / "status.json"
        self.interval_seconds = 5.0

    def acquire(self) -> bool:
        self.epoch = self.store.acquire_controller(self.owner, stale_after=30.0)
        return self.epoch is not None

    def _write_status(self, data: dict[str, Any]) -> None:
        self.status_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.status_path.with_suffix(".json.tmp")
        payload = {"version": "A1.13.13A.11.3.2", "at": time.time(), "owner": self.owner, "epoch": self.epoch, **data}
        raw = json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True) + "\n"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, self.status_path)

    def reconcile_once(self) -> dict[str, Any]:
        if self.epoch is None and not self.acquire():
            return {"state": "standby", "reason": "another_controller_healthy"}
        if not self.store.heartbeat_controller(self.owner, int(self.epoch)):
            self.epoch = None
            return {"state": "lost_controller_fence"}

        required = discover_required_work(self.root)
        existing_by_id = {row["work_id"]: row for row in self.store.list_work()}
        for work in required:
            work.controller_epoch = int(self.epoch)
            existing = existing_by_id.get(work.work_id)
            if existing is None or str(existing.get("input_fingerprint") or "") != work.input_fingerprint:
                self.store.upsert_work(work)

        rows = self.store.list_work()
        required_ids = {w.work_id for w in required}
        active_required = [r for r in rows if r["work_id"] in required_ids]
        buckets = {k: 0 for k in ("pending", "queued", "running", "waiting_dependency", "waiting_resource", "recovering", "committed", "terminal_failed", "canceled")}
        required_units = 0
        for row in active_required:
            state = row["observed_state"]
            total = max(0, int(row.get("total_units") or 0))
            accounted = max(0, min(total, int(row.get("accounted_units") or 0)))
            required_units += total
            if state == WorkState.COMMITTED.value:
                buckets["committed"] += total
            elif state in buckets:
                # Until native per-segment commits are bridged, all uncommitted units remain conserved in the current state bucket.
                buckets[state] += max(0, total - accounted)
                buckets["committed"] += accounted

        conservation = work_conservation(required_units, buckets)
        # A newly discovered requirement must become materialized. Media uses the already-proven native wake contract.
        actions = []
        row_by_id = {r["work_id"]: r for r in active_required}
        ordered = sorted(required, key=lambda w: (-w.priority, float(row_by_id.get(w.work_id, {}).get("updated_at") or 0.0)))
        for work in ordered:
            row = row_by_id.get(work.work_id)
            state = WorkState(row["observed_state"]) if row else work.observed_state
            if state in {WorkState.COMMITTED, WorkState.RUNNING, WorkState.WAITING_RESOURCE, WorkState.RECOVERING} or (state == WorkState.QUEUED and not bool(work.metadata.get("selective_resume"))):
                continue
            if work.operation == "media.create_or_resume":
                active, active_reason = native_media_active(self.root, work.project_id)
                if active:
                    self.store.transition(work.work_id, state=WorkState.RUNNING, next_action="observe_native_progress", reason=active_reason, controller_epoch=int(self.epoch))
                    actions.append({"work_id": work.work_id, "action": "observe_existing_native_run", "result": active_reason})
                    continue
                if bool(work.metadata.get("selective_resume")):
                    from .sovereign_runtime_world_a11313a108 import write_native_wake
                    emitted, wake_reason = write_native_wake(self.root, work, controller_epoch=int(self.epoch), min_reemit_seconds=30.0)
                    actions.append({"work_id": work.work_id, "action": "emit_selective_resume_wake", "emitted": emitted, "reason": wake_reason})
                # The AuthorityReconciler owns the single native wake mailbox.
                # A second producer would overwrite a different unclaimed run.
                continue
            else:
                self.store.transition(work.work_id, state=WorkState.QUEUED, next_action="await_executor_binding", reason="required_work_accounted", controller_epoch=int(self.epoch))

        status = {
            "state": "active" if required else "idle_goals_satisfied",
            "required_work": len(required),
            "accounting": conservation,
            "actions": actions,
        }
        self._write_status(status)
        return status

    def record_failure(self, work_id: str, error: BaseException | str) -> dict[str, Any]:
        text = str(error)
        failure_class = classify_failure(text)
        fp = stable_hash({"class": failure_class.value, "text": text[:1200]})
        if failure_class.value == "resource":
            self.store.transition(work_id, state=WorkState.WAITING_RESOURCE, next_action="recheck_resources_then_resume", reason=text[:500], controller_epoch=int(self.epoch or 0))
        else:
            self.store.transition(work_id, state=WorkState.RECOVERING, next_action="diagnose_and_replan", reason=text[:500], controller_epoch=int(self.epoch or 0))
        return {"failure_class": failure_class.value, "fingerprint": fp}

    def run_forever(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.reconcile_once()
            except Exception as exc:
                try:
                    self._write_status({"state": "controller_error", "error": f"{type(exc).__name__}:{exc}", "traceback": traceback.format_exc()[-4000:]})
                except Exception:
                    pass
            self.stop_event.wait(self.interval_seconds)
