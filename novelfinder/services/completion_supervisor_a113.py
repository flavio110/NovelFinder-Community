from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import argparse
import hashlib
import json
import ntpath
import os
import re
import signal
import traceback
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .completion_code_worker_a113 import FocusedCodeWorker
from .completion_discovery_a113 import CompletionDiscovery
from .completion_focus_a113 import clear_focus, load_focus, save_focus
from .completion_planner_a113 import CompletionPlanner
from .completion_native_binding_a113 import NativeExecutionBridge
from .completion_store_a113 import ACTIONABLE, DISCOVERY_TRIAGE, TRIAGE_ACTIONABLE, CompletionStore

VERSION = 'A1.13.12.9.2-producer-backed-windows-atomic-json-supervisor-1'


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def project_root(raw: str | None = None) -> Path:
    return derive_project_root(raw)


def db_path(root: Path) -> Path:
    return root / "data" / "work_control" / "a113_completion.sqlite"


A113129_GLOBAL_SWEEP_INTERVAL_SECONDS = 900.0


def a113129_global_sweep_state_path(root: Path) -> Path:
    return root / "data" / "diagnostics" / "a113_completion" / "a113129_global_sweep_last.json"


def a113129_run_global_sweep_if_due(root: Path) -> dict[str, Any]:
    """Periodically reconcile orphaned 'running' dubbing stages across ALL
    projects, not just whichever one this supervisor currently has focused.

    reconcile_orphan_dubbing() (fullcycle_producer_guard_a113129.py) already
    supports scanning every data/analyses/*/full_cycle.sqlite when called
    without a target_video_id/target_run_id -- but cycle()'s existing guard
    call only ever passes the focused work item's target, so a project that
    fell out of focus (or was never focused) could sit with an orphaned
    'running' dubbing stage indefinitely. Diagnosed 2026-09-16 against
    7ZTBRV-HpdY/NwtNJjn96JE, both stuck since 2026-08-26. Rate-limited via a
    persisted timestamp so this doesn't scan every analyses/ subfolder on
    every 5s supervisor cycle.

    Note: this only catches stages literally stuck at 'running' (the one
    scenario reconcile_orphan_dubbing/_validate_recovery is actually designed
    and safety-checked for). Stages already at 'blocked' or 'pending' are a
    different situation -- see dubbing_resume_visibility.py."""
    state_path = a113129_global_sweep_state_path(root)
    try:
        last = json.loads(state_path.read_text(encoding="utf-8-sig")) if state_path.is_file() else {}
    except Exception:
        last = {}
    last_at = float(last.get("at_epoch") or 0.0)
    elapsed = time.time() - last_at
    if elapsed < A113129_GLOBAL_SWEEP_INTERVAL_SECONDS:
        return {"status": "SWEEP_NOT_DUE", "next_due_in_seconds": max(0.0, A113129_GLOBAL_SWEEP_INTERVAL_SECONDS - elapsed)}
    try:
        from novelfinder.services.fullcycle_producer_guard_a113129 import reconcile_orphan_dubbing
        result = reconcile_orphan_dubbing(root, stale_seconds=300.0)
    except Exception as exc:
        result = {"status": "GLOBAL_SWEEP_ERROR", "error": f"{type(exc).__name__}:{exc}"}
    payload = {"at_epoch": time.time(), "at": utc_now(), "result_status": result.get("status")}
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        temp = state_path.with_name(state_path.name + f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, state_path)
    except OSError:
        pass
    return {"status": "SWEEP_RAN", "result": result}


def status_path(root: Path) -> Path:
    return root / "data" / "diagnostics" / "a113_completion" / "latest.json"


def heartbeat_path(root: Path) -> Path:
    return root / "data" / "diagnostics" / "a113_completion" / "supervisor_heartbeat.json"


def write_supervisor_heartbeat(root: Path, phase: str, **extra: Any) -> dict[str, Any]:
    payload = {
        "version": VERSION,
        "pid": os.getpid(),
        "root": str(root),
        "phase": str(phase or "UNKNOWN"),
        "heartbeat_at": utc_now(),
        "heartbeat_epoch": time.time(),
        "module": "novelfinder.services.completion_supervisor_a113",
    }
    payload.update({k: v for k, v in extra.items() if v is not None})
    atomic_json(heartbeat_path(root), payload)
    return payload


# WINDOWS_ATOMIC_JSON_SUPERVISOR_A1131292: Windows-safe canonical JSON publication.
def _replace_with_retry(temp_name: str, path: Path, attempts: int = 12) -> None:
    last: OSError | None = None
    for attempt in range(max(1, int(attempts))):
        try:
            os.replace(temp_name, path)
            return
        except OSError as exc:
            last = exc
            if attempt + 1 >= attempts:
                break
            time.sleep(min(0.6, 0.04 * (2 ** min(attempt, 5))))
    if last is not None:
        raise last


def _direct_json_write_with_retry(path: Path, text: str, seconds: float = 8.0) -> None:
    deadline = time.monotonic() + max(0.5, float(seconds))
    last: OSError | None = None
    attempt = 0
    while time.monotonic() < deadline:
        try:
            with path.open("w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            return
        except OSError as exc:
            last = exc
            try:
                if path.exists():
                    os.chmod(path, 0o600)
            except OSError:
                pass
            time.sleep(min(0.6, 0.04 * (2 ** min(attempt, 5))))
            attempt += 1
    if last is not None:
        raise last
    raise OSError("A1131292_DIRECT_JSON_WRITE_FAILED")


def atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    replace_error: OSError | None = None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            _replace_with_retry(temp_name, path)
            return
        except OSError as exc:
            replace_error = exc
        try:
            _direct_json_write_with_retry(path, text, seconds=10.0)
            return
        except OSError:
            # latest.json is observability only. Never kill the supervisor solely
            # because a reader/AV temporarily owns this diagnostic target.
            if path.name == "latest.json":
                deferred = path.with_name(path.name + f".deferred.{os.getpid()}.{time.time_ns()}.json")
                try:
                    deferred.write_text(text, encoding="utf-8")
                    return
                except OSError:
                    pass
            if replace_error is not None:
                raise replace_error
            raise
    finally:
        try:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        except OSError:
            pass


class Supervisor:
    def __init__(self, root: Path | str, phase_callback: Any | None = None) -> None:
        self.root = Path(root).resolve()
        self.phase_callback = phase_callback
        self.store = CompletionStore(db_path(self.root))
        self.discovery = CompletionDiscovery(self.root, self.store)
        self.planner = CompletionPlanner(self.root, self.store)
        self.code_worker = policy_dynamic_value('dyn_0bce68673f0766ef528cdf3f', FocusedCodeWorker(self.root, self.store))
        self.native = NativeExecutionBridge(self.root, self.store)

    def _phase(self, phase: str, **extra: Any) -> None:
        callback = self.phase_callback
        if callback is None:
            return
        try:
            callback(phase, **extra)
        except Exception:
            pass

    def scan(self, *, write_status: bool = True) -> dict[str, Any]:
        result = self.discovery.scan()
        result = dict(result)
        result["delegation"] = self.store.refresh_delegations()
        if write_status:
            self._write_status({
                "cycle_phase": "SCAN_COMPLETE",
                "status": "SCAN_COMPLETE",
                "at": utc_now(),
                "last_scan": result,
            }, reset_cycle=True)
        return result

    def analyze(self, work_id: str, force: bool = False) -> dict[str, Any]:
        item = self.store.get(work_id)
        if not item:
            return {"status": "NOT_FOUND", "work_id": work_id}
        metadata = dict(item.get("metadata") or {})
        fingerprint = hashlib.sha256((str(item.get("input_fingerprint") or "") + "|" + str(item.get("error_hash") or "") + "|" + str(item.get("state") or "")).encode("utf-8", "replace")).hexdigest()
        if not force and metadata.get("ai_plan_fingerprint") == fingerprint and metadata.get("ai_next_action"):
            return {"status": "UNCHANGED_PLAN_REUSED", "work_id": work_id, "plan": {
                "diagnosis": metadata.get("ai_diagnosis"), "next_action": metadata.get("ai_next_action"),
                "action_kind": metadata.get("ai_action_kind"), "confidence": metadata.get("ai_confidence"),
            }, "provider": metadata.get("ai_provider") or {}}
        result = self.planner.analyze(work_id)
        self._write_status({"last_ai_analysis": result})
        return result

    def execute(self, work_id: str) -> dict[str, Any]:
        item = self.store.get(work_id)
        if not item:
            return {"status": "NOT_FOUND", "work_id": work_id}
        metadata = dict(item.get("metadata") or {})
        action = str(metadata.get("ai_action_kind") or "").casefold()
        if not action:
            self.analyze(work_id, force=False)
            item = self.store.get(work_id)
            metadata = dict(item.get("metadata") or {})
            action = str(metadata.get("ai_action_kind") or "").casefold()
        if action == "code_fix":
            result = self.code_worker.execute(work_id)
        elif action in {"verify", "close"}:
            before = self.store.get(work_id)
            scan = self.scan()
            after = self.store.get(work_id)
            self.store.patch_metadata(work_id, {"last_verification_at": utc_now()}, touch_action=True)
            result = {"status": "VERIFIED_BY_RESCAN", "work_id": work_id, "before": before.get("state"), "after": after.get("state"), "scan": scan}
        elif action == "wait_external":
            self.store.patch_metadata(
                work_id,
                {"dispatch_status": "WAIT_EXTERNAL", "dispatch_at": utc_now()},
                touch_action=True,
                state="wait_external",
            )
            result = {"status": "WAIT_EXTERNAL", "work_id": work_id, "next_action": metadata.get("ai_next_action")}
        else:
            native = self.native.execute(work_id, item, metadata)
            if native is not None and native.get("status") != "NATIVE_BINDING_UNAVAILABLE":
                result = native
                if native.get("status") == "NATIVE_LAUNCHER_COMPLETED":
                    result = dict(native)
                    result["post_scan"] = self.scan(write_status=False)
            else:
                result = self._dispatch_handoff(work_id, item, metadata, native_binding=(native or {}).get("binding"))
        self._write_status({"last_execution": result})
        return result

    def binding_info(self, work_id: str) -> dict[str, Any]:
        item = self.store.get(work_id)
        if not item:
            return {"bound": False, "executor_id": "not_found", "executor_name": "Não encontrado", "reason": "O trabalho não existe no índice atual."}
        return self.native.binding_for(item, dict(item.get("metadata") or {}))

    def _dispatch_handoff(
        self,
        work_id: str,
        item: dict[str, Any],
        metadata: dict[str, Any],
        native_binding: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a deduplicated machine-readable handoff for an existing worker."""
        path = self.root / "data" / "work_control" / "a113_dispatch_inbox" / f"{work_id}.json"
        payload = {
            "version": VERSION,
            "created_at": utc_now(),
            "work_id": work_id,
            "summary": item.get("summary"),
            "domain": item.get("domain"),
            "project_id": item.get("project_id"),
            "stage": item.get("stage"),
            "state": item.get("state"),
            "priority": item.get("priority"),
            "requested_action": metadata.get("ai_action_kind") or "resume",
            "next_action": metadata.get("ai_next_action") or "",
            "target_files": metadata.get("ai_target_files") or [],
            "validation": metadata.get("ai_validation") or [],
            "resource_policy": metadata.get("resource_policy") or {},
            "source": item.get("source"),
            "native_binding": native_binding or self.native.binding_for(item, metadata),
            "raw_ai_response_persisted": False,
        }
        fingerprint_data = dict(payload)
        fingerprint_data.pop("created_at", None)
        dispatch_fingerprint = hashlib.sha256(
            json.dumps(fingerprint_data, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8", "replace")
        ).hexdigest()
        previous = {}
        try:
            previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except Exception:
            previous = {}
        delegation_seconds = 1800.0
        lease_until = time.time() + delegation_seconds
        if isinstance(previous, dict) and previous.get("dispatch_fingerprint") == dispatch_fingerprint:
            self.store.patch_metadata(work_id, {
                "dispatch_status": "HANDOFF_ALREADY_PENDING",
                "dispatch_fingerprint": dispatch_fingerprint,
                "dispatch_path": str(path),
                "dispatch_lease_until_epoch": lease_until,
                "dispatch_lease_seconds": delegation_seconds,
                "native_executor": payload["native_binding"],
            }, touch_action=True, state="delegated")
            return {
                "status": "HANDOFF_ALREADY_PENDING", "work_id": work_id, "path": str(path),
                "requested_action": payload["requested_action"], "native_binding": payload["native_binding"],
            }
        payload["dispatch_fingerprint"] = dispatch_fingerprint
        atomic_json(path, payload)
        self.store.patch_metadata(work_id, {
            "dispatch_status": "HANDOFF_READY_FOR_EXISTING_WORKER",
            "dispatch_at": utc_now(),
            "dispatch_fingerprint": dispatch_fingerprint,
            "dispatch_path": str(path),
            "dispatch_lease_until_epoch": lease_until,
            "dispatch_lease_seconds": delegation_seconds,
            "native_executor": payload["native_binding"],
        }, touch_action=True, state="delegated")
        self.store.emit(work_id, "dispatch_handoff", {"path": str(path), "requested_action": payload["requested_action"]})
        return {
            "status": "HANDOFF_READY_FOR_EXISTING_WORKER", "work_id": work_id, "path": str(path),
            "requested_action": payload["requested_action"], "native_binding": payload["native_binding"],
        }

    def _retarget_fullcycle_focus(
        self,
        focus: dict[str, Any],
        focused: dict[str, Any],
        selectable_states: set[str],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Move focus to the next open stage of the same authoritative run.

        The UI focus is a user intent to finish the FullCycle run, not a promise to
        stay forever on one derived stage work_id.  Once a stage advances, discovery
        legitimately creates a new work_id for the next stage.  A1.13.12.3 follows
        that successor without allowing unrelated backlog to steal focus.
        """
        meta = dict(focused.get("metadata") or {})
        if str(meta.get("source_authority") or "") != "authoritative_full_cycle":
            return {}, {}
        source = str(focused.get("source") or "")
        run_id = str(meta.get("full_cycle_run_id") or "")
        if not source or not run_id:
            return {}, {}
        candidates: list[dict[str, Any]] = []
        for item in self.store.list_open(5000):
            item_meta = dict(item.get("metadata") or {})
            if str(item.get("source") or "") != source:
                continue
            if str(item_meta.get("source_authority") or "") != "authoritative_full_cycle":
                continue
            if str(item_meta.get("full_cycle_run_id") or "") != run_id:
                continue
            item_state = str(item.get("state") or "")
            # A1.13.12.4: a running authoritative FullCycle successor is not
            # "actionable" work, but it still owns the user's focus.  Excluding
            # it here made the supervisor fall through to unrelated backlog while
            # the media pipeline was already executing.
            if item_state not in (set(selectable_states) | {"running"}):
                continue
            candidates.append(item)
        if not candidates:
            return {}, {}
        candidates.sort(key=lambda row: float(row.get("priority") or 0.0), reverse=True)
        successor = candidates[0]
        successor_id = str(successor.get("work_id") or "")
        old_id = str(focus.get("work_id") or "")
        if not successor_id or successor_id == old_id:
            return successor, {}
        updated = save_focus(
            self.root,
            {
                "enabled": True,
                "work_id": successor_id,
                "updated_by": "a11312_3_fullcycle_stage_retarget",
            },
        )
        return successor, {
            "status": "FULLCYCLE_FOCUS_RETARGETED",
            "old_work_id": old_id,
            "new_work_id": successor_id,
            "run_id": run_id,
            "source": source,
            "stage": str(successor.get("stage") or ""),
            "focus_updated_at": str(updated.get("updated_at") or ""),
        }

    def cycle(self, auto_execute: bool = False) -> dict[str, Any]:
        # FULLCYCLE_PRODUCER_GUARD_A113129: reconcile only the focused producer-less dubbing before scan/barrier evaluation.
        try:
            _nf_a113129_focus = load_focus(self.root)
            _nf_a113129_focused = self.store.get(str(_nf_a113129_focus.get("work_id") or "")) if _nf_a113129_focus.get("enabled") else None
            _nf_a113129_meta = dict((_nf_a113129_focused or {}).get("metadata") or {})
            if (
                _nf_a113129_focused
                and str(_nf_a113129_focused.get("state") or "") == "running"
                and str(_nf_a113129_focused.get("stage") or "") == "dubbing"
                and str(_nf_a113129_meta.get("source_authority") or "") == "authoritative_full_cycle"
            ):
                from novelfinder.services.fullcycle_producer_guard_a113129 import reconcile_orphan_dubbing as _nf_a113129_reconcile_orphan_dubbing
                _nf_a113129_guard_result = _nf_a113129_reconcile_orphan_dubbing(
                    self.root, stale_seconds=300.0,
                    target_video_id=str(_nf_a113129_meta.get("full_cycle_video_id") or _nf_a113129_focused.get("project_id") or ""),
                    target_run_id=str(_nf_a113129_meta.get("full_cycle_run_id") or ""),
                )
            else:
                _nf_a113129_guard_result = {"status": "FOCUSED_GUARD_NOT_APPLICABLE"}
        except Exception as _nf_a113129_guard_exc:
            _nf_a113129_guard_result = {"status": "GUARD_ERROR", "error": f"{type(_nf_a113129_guard_exc).__name__}:{_nf_a113129_guard_exc}"}
        try:
            _nf_a113129_global_sweep_result = a113129_run_global_sweep_if_due(self.root)
        except Exception as _nf_a113129_sweep_exc:
            _nf_a113129_global_sweep_result = {"status": "SWEEP_ERROR", "error": f"{type(_nf_a113129_sweep_exc).__name__}:{_nf_a113129_sweep_exc}"}
        cycle_id = hashlib.sha256(f"{time.time_ns()}|{os.getpid()}".encode("ascii")).hexdigest()[:16]
        started = utc_now()
        self._phase("SCANNING", cycle_id=cycle_id, work_id="")
        self._write_status({
            "cycle_id": cycle_id, "cycle_phase": "SCANNING", "status": "CYCLE_RUNNING", "at": started,
        }, reset_cycle=True)
        scan = self.scan(write_status=False)
        self._phase("PLANNING", cycle_id=cycle_id, work_id="")
        self._write_status({"cycle_id": cycle_id, "cycle_phase": "PLANNING", "last_scan": scan})
        focus = load_focus(self.root)
        target: dict[str, Any] = {}
        focus_deferred: dict[str, Any] = {}
        focus_retargeted: dict[str, Any] = {}
        selectable_states = ACTIONABLE | TRIAGE_ACTIONABLE | DISCOVERY_TRIAGE
        if focus.get("enabled") and focus.get("work_id"):
            focused = self.store.get(str(focus["work_id"]))
            if focused and str(focused.get("state") or "") in selectable_states:
                target = focused
            elif focused:
                target, focus_retargeted = self._retarget_fullcycle_focus(
                    focus, focused, selectable_states
                )
                if target:
                    focus = load_focus(self.root)
                else:
                    focus_deferred = {
                        "work_id": str(focused.get("work_id") or ""),
                        "state": str(focused.get("state") or ""),
                        "reason": "focused_item_not_currently_actionable",
                    }
        if not target:
            target = self.store.next_actionable()
        if not target:
            result = {
                "version": VERSION, "status": "IDLE_REAL", "cycle_id": cycle_id, "cycle_phase": "COMPLETE",
                "scan": scan, "focus": focus, "focus_deferred": focus_deferred,
                "focus_retargeted": focus_retargeted, "at": started, "finished_at": utc_now(),
            }
            self._write_status(result)
            self._phase("COMPLETE", cycle_id=cycle_id, work_id="", last_cycle_status="IDLE_REAL")
            return result
        work_id = str(target["work_id"])
        target_state = str(target.get("state") or "")
        target_meta = dict(target.get("metadata") or {})
        if (
            target_state == "running"
            and str(target_meta.get("source_authority") or "") == "authoritative_full_cycle"
        ):
            # A1.13.12.4 ownership barrier: the authoritative pipeline already
            # has a live stage.  Do not run the planner, do not spend externally,
            # do not dispatch another worker, and do not recycle Streamlit.  The
            # next supervisor cycle rescans the SQLite and follows the next stage
            # when the running one transitions.
            execution = {
                "status": "NATIVE_FULLCYCLE_ACTIVE_STAGE_OBSERVED",
                "work_id": work_id,
                "run_id": str(target_meta.get("full_cycle_run_id") or ""),
                "video_id": str(target_meta.get("full_cycle_video_id") or target.get("project_id") or ""),
                "stage": str(target.get("stage") or ""),
                "state": target_state,
                "source": str(target.get("source") or ""),
                "planner_called": False,
                "external_inference_used": False,
                "dispatch_created": False,
            }
            try:
                self.store.patch_metadata(
                    work_id,
                    {
                        "fullcycle_active_runtime_observed_at": utc_now(),
                        "fullcycle_active_runtime_barrier": True,
                    },
                    touch_action=False,
                )
            except Exception:
                pass
            result = {
                "version": VERSION,
                "status": "FULLCYCLE_ACTIVE_RUNTIME",
                "cycle_id": cycle_id,
                "cycle_phase": "COMPLETE",
                "work_id": work_id,
                "target": target,
                "plan": {
                    "status": "BYPASSED_ACTIVE_FULLCYCLE_RUNTIME",
                    "reason": "authoritative_fullcycle_stage_already_running",
                },
                "execution": execution,
                "scan": scan,
                "focus": focus,
                "focus_deferred": focus_deferred,
                "focus_retargeted": focus_retargeted,
                "at": started,
                "finished_at": utc_now(),
            }
            self._write_status(result)
            self._phase(
                "COMPLETE",
                cycle_id=cycle_id,
                work_id=work_id,
                last_cycle_status="FULLCYCLE_ACTIVE_RUNTIME",
            )
            return result

        self._phase("ANALYZING", cycle_id=cycle_id, work_id=work_id)
        self._write_status({
            "cycle_id": cycle_id, "cycle_phase": "ANALYZING", "status": "CYCLE_RUNNING",
            "work_id": work_id, "target": target,
        })
        plan = self.analyze(work_id, force=False)
        execution: dict[str, Any] = {"status": "NOT_REQUESTED"}
        if auto_execute:
            self._phase("EXECUTING", cycle_id=cycle_id, work_id=work_id)
            self._write_status({"cycle_id": cycle_id, "cycle_phase": "EXECUTING", "plan": plan})
            execution = self.execute(work_id)
        execution_status = str(execution.get("status") or "")
        if execution_status in {
            "NATIVE_FULLCYCLE_WAKE_REQUESTED",
            "NATIVE_WAKE_PENDING_PROGRESS",
            "NATIVE_WAKE_STALE_NUDGE_COOLDOWN",
            "NATIVE_WAKE_UI_NUDGED",
            "NATIVE_WAKE_STALE_NUDGE_DISABLED",
            "NATIVE_WAKE_WAITING_STREAMLIT",
            "NATIVE_WAKE_UI_RECYCLED",
            "NATIVE_WAKE_RECYCLE_DEFERRED",
            "NATIVE_WAKE_BUSY_OTHER_RUN",
            "NATIVE_FULLCYCLE_PROGRESS_SETTLING",
        }:
            cycle_status = "WAITING_NATIVE_PROGRESS"
        elif execution_status == "NATIVE_FULLCYCLE_PROGRESS_OBSERVED":
            cycle_status = "NATIVE_PROGRESS_OBSERVED"
        elif execution_status in {"ALREADY_COMPLETE_OR_NOT_RECOVERABLE", "SUPERSEDED_BY_NEWER_FULLCYCLE_RUN"}:
            cycle_status = "NATIVE_TERMINAL_RECONCILED"
        else:
            cycle_status = "WORK_SELECTED"
        result = {
            "version": VERSION, "status": cycle_status, "cycle_id": cycle_id, "cycle_phase": "COMPLETE",
            "work_id": work_id, "target": target, "plan": plan, "execution": execution, "scan": scan,
            "focus": focus, "focus_deferred": focus_deferred, "focus_retargeted": focus_retargeted,
            "at": started, "finished_at": utc_now(),
        }
        self._write_status(result)
        self._phase("COMPLETE", cycle_id=cycle_id, work_id=work_id, last_cycle_status=cycle_status)
        return result

    def _write_status(self, update: dict[str, Any], *, reset_cycle: bool = False) -> None:
        path = status_path(self.root)
        current: dict[str, Any] = {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and str(raw.get("version") or "") == VERSION:
                current = raw
        except Exception:
            current = {}
        if reset_cycle:
            previous = {
                "cycle_id": current.get("cycle_id"),
                "status": current.get("status"),
                "cycle_phase": current.get("cycle_phase"),
                "work_id": current.get("work_id"),
                "finished_at": current.get("finished_at"),
            } if current else {}
            current = {"previous_cycle": previous} if any(previous.values()) else {}
        current.update(update)
        current.update({
            "version": VERSION,
            "updated_at": utc_now(),
            "counts": self.store.counts(),
            "open_count": self.store.open_count(),
            "focus": load_focus(self.root),
            "open_top": self.store.list_open(20),
            "db_path": str(db_path(self.root)),
        })
        atomic_json(path, current)


_ROOT_ARGUMENT_RE = re.compile(
    r"(?ix)(?:^|\s)--root(?:(?:\s*=\s*)|\s+)(?:\"([^\"]+)\"|'([^']+)'|([^\s]+))"
)


def _norm_path_text(value: str | Path) -> str:
    text = str(value or "").strip().strip("\"'").strip()
    if not text:
        return ""
    text = text.replace("/", "\\")
    try:
        text = ntpath.normpath(text)
    except Exception:
        pass
    if len(text) > 3:
        text = text.rstrip("\\")
    return text.casefold()


def _command_root_argument(command: str) -> str:
    match = _ROOT_ARGUMENT_RE.search(str(command or ""))
    if not match:
        return ""
    for value in match.groups():
        if value is not None:
            return _norm_path_text(value)
    return ""


def _snapshot_matches_supervisor(*, cmd: str, cwd: str, root: Path) -> bool:
    command = str(cmd or "")
    low = command.casefold()
    module_ok = (
        "novelfinder.services.completion_supervisor_a113" in low
        or "completion_supervisor_a113.py" in low
    )
    if not module_ok:
        return False
    expected = _norm_path_text(root)
    if not expected:
        return False
    explicit_root = _command_root_argument(command)
    if explicit_root:
        return explicit_root == expected
    return _norm_path_text(cwd) == expected


def _process_snapshot(pid: int) -> dict[str, Any]:
    if pid <= 0:
        return {"pid": pid, "exists": False, "cmd": "", "cwd": "", "name": "", "create_time": 0.0}
    try:
        import psutil  # type: ignore
        proc = psutil.Process(pid)
        try:
            cmd = " ".join(proc.cmdline())
        except Exception:
            cmd = ""
        try:
            cwd = proc.cwd() or ""
        except Exception:
            cwd = ""
        try:
            name = proc.name() or ""
        except Exception:
            name = ""
        try:
            create_time = float(proc.create_time())
        except Exception:
            create_time = 0.0
        return {"pid": pid, "exists": True, "cmd": cmd, "cwd": cwd, "name": name, "create_time": create_time}
    except Exception:
        pass
    if os.name != "nt":
        try:
            proc_dir = Path('/proc') / str(pid)
            raw_cmd = (proc_dir / 'cmdline').read_bytes()
            parts = [part.decode('utf-8', 'replace') for part in raw_cmd.split(b'\0') if part]
            cmd = ' '.join(parts)
            try:
                cwd = os.readlink(proc_dir / 'cwd')
            except Exception:
                cwd = ''
            try:
                name = (proc_dir / 'comm').read_text(encoding='utf-8', errors='replace').strip()
            except Exception:
                name = ''
            if cmd or name:
                return {'pid': pid, 'exists': True, 'cmd': cmd, 'cwd': cwd, 'name': name, 'create_time': 0.0}
        except Exception:
            pass
    if os.name == "nt":
        try:
            script = (
                "$p=Get-CimInstance Win32_Process -Filter 'ProcessId=" + str(pid) + "' -ErrorAction SilentlyContinue; "
                "if($p){[PSCustomObject]@{pid=$p.ProcessId;name=$p.Name;cmd=$p.CommandLine}|ConvertTo-Json -Compress}"
            )
            ps = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=8)
            raw = (ps.stdout or "").strip()
            if raw:
                data = json.loads(raw)
                return {"pid": pid, "exists": True, "cmd": str(data.get("cmd") or ""), "cwd": "", "name": str(data.get("name") or ""), "create_time": 0.0}
        except Exception:
            pass
    try:
        os.kill(pid, 0)
        return {"pid": pid, "exists": True, "cmd": "", "cwd": "", "name": "", "create_time": 0.0}
    except Exception:
        return {"pid": pid, "exists": False, "cmd": "", "cwd": "", "name": "", "create_time": 0.0}


def _python_process_snapshot(snap: dict[str, Any]) -> bool:
    name = str(snap.get("name") or "").casefold()
    if name:
        return name.startswith("python")
    cmd = str(snap.get("cmd") or "").strip().lstrip('\"')
    first = cmd.split(None, 1)[0].rstrip('\"').replace("\\", "/").rsplit("/", 1)[-1].casefold() if cmd else ""
    return first.startswith("python")


def _read_pid_lock(lock: Path) -> dict[str, Any]:
    if not lock.is_file():
        return {}
    try:
        raw = lock.read_text(encoding="utf-8-sig").strip()
    except Exception:
        return {}
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    try:
        return {"pid": int(raw), "legacy_plain_pid": True}
    except Exception:
        return {}


def _startup_token_sha256(token: str | None) -> str:
    raw = str(token or "").encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest() if raw else ""


def _live_lock_heartbeat_owner(root: Path, lock_data: dict[str, Any], max_age: float = 15.0) -> bool:
    pid = int(lock_data.get("pid") or 0)
    if pid <= 0:
        return False
    try:
        heartbeat = json.loads(heartbeat_path(root).read_text(encoding="utf-8-sig"))
    except Exception:
        return False
    if not isinstance(heartbeat, dict) or int(heartbeat.get("pid") or 0) != pid:
        return False
    if _norm_path_text(str(lock_data.get("root") or "")) != _norm_path_text(root):
        return False
    if _norm_path_text(str(heartbeat.get("root") or "")) != _norm_path_text(root):
        return False
    if str(lock_data.get("module") or "") != "novelfinder.services.completion_supervisor_a113":
        return False
    if str(heartbeat.get("module") or "") != "novelfinder.services.completion_supervisor_a113":
        return False
    lock_token = str(lock_data.get("startup_token_sha256") or "")
    heartbeat_token = str(heartbeat.get("startup_token_sha256") or "")
    if not lock_token or lock_token != heartbeat_token:
        return False
    epoch = float(heartbeat.get("heartbeat_epoch") or 0.0)
    freshness = time.time() - epoch if epoch > 0 else 1e9
    if freshness < 0 or freshness > float(max_age):
        return False
    if str(heartbeat.get("phase") or "") in {"", "STOPPED"}:
        return False
    return pid_alive(pid)


def _write_pid_lock(
    lock: Path, root: Path, pid: int, create_time: float = 0.0, startup_token_sha256: str = ""
) -> None:
    atomic_json(lock, {
        "version": "A1.13.7-pid-lock-v9",
        "pid": int(pid),
        "root": str(root),
        "module": "novelfinder.services.completion_supervisor_a113",
        "process_create_time": float(create_time or 0.0),
        "startup_token_sha256": str(startup_token_sha256 or ""),
        "started_at": utc_now(),
    })


def _lock_matches_snapshot(lock_data: dict[str, Any], snap: dict[str, Any], root: Path) -> bool:
    if not snap.get("exists"):
        return False
    if not _python_process_snapshot(snap):
        return False
    if not _snapshot_matches_supervisor(cmd=str(snap.get("cmd") or ""), cwd=str(snap.get("cwd") or ""), root=root):
        return False
    expected_ct = float(lock_data.get("process_create_time") or 0.0)
    actual_ct = float(snap.get("create_time") or 0.0)
    if expected_ct > 0 and actual_ct > 0 and abs(expected_ct - actual_ct) > 2.0:
        return False
    lock_root = str(lock_data.get("root") or "").strip()
    if lock_root and _norm_path_text(lock_root) != _norm_path_text(root):
        return False
    return True


def _find_running_supervisors(root: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        import psutil  # type: ignore
        for proc in psutil.process_iter(["pid", "name", "cmdline", "cwd", "create_time"]):
            try:
                cmd = " ".join(proc.info.get("cmdline") or [])
                cwd = str(proc.info.get("cwd") or "")
                snap = {
                    "pid": int(proc.info.get("pid") or 0),
                    "exists": True,
                    "cmd": cmd,
                    "cwd": cwd,
                    "name": str(proc.info.get("name") or ""),
                    "create_time": float(proc.info.get("create_time") or 0.0),
                }
                if _python_process_snapshot(snap) and _snapshot_matches_supervisor(cmd=cmd, cwd=cwd, root=root):
                    out.append(snap)
            except Exception:
                continue
    except Exception:
        pass
    if out or os.name != "nt":
        return out
    try:
        script = (
            "Get-CimInstance Win32_Process | Where-Object {$_.CommandLine -match 'completion_supervisor_a113'} | "
            "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"
        )
        ps = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=12)
        raw = (ps.stdout or "").strip()
        if raw:
            decoded = json.loads(raw)
            rows = decoded if isinstance(decoded, list) else [decoded]
            for row in rows:
                cmd = str(row.get("CommandLine") or "")
                snap = {"pid": int(row.get("ProcessId") or 0), "exists": True, "cmd": cmd, "cwd": "", "name": str(row.get("Name") or ""), "create_time": 0.0}
                if _python_process_snapshot(snap) and _snapshot_matches_supervisor(cmd=cmd, cwd="", root=root):
                    out.append(snap)
    except Exception:
        pass
    return out


def pid_alive(pid: int) -> bool:
    return bool(_process_snapshot(pid).get("exists"))


def run_loop(
    root: Path, interval: float, auto_execute: bool, startup_token: str = "", startup_timeout: float = 2.0
) -> int:
    lock = root / "data" / "work_control" / "a113_supervisor.pid"
    lock.parent.mkdir(parents=True, exist_ok=True)
    startup_token = str(startup_token or os.getenv("NOVELFINDER_A113_STARTUP_CHALLENGE") or "")
    token_sha256 = _startup_token_sha256(startup_token)
    if os.getenv("NOVELFINDER_A113_REQUIRE_CHALLENGE", "").strip() == "1" and not token_sha256:
        print("A113_STARTUP_CHALLENGE_MISSING", flush=True)
        return 4
    lock_data = _read_pid_lock(lock)
    old = int(lock_data.get("pid") or 0)
    if old > 0:
        if _live_lock_heartbeat_owner(root, lock_data):
            print(f"A113_ALREADY_RUNNING_PID={old}")
            return 0
        snap = _process_snapshot(old)
        if _lock_matches_snapshot(lock_data, snap, root):
            print(f"A113_ALREADY_RUNNING_PID={old}")
            return 0

    existing = _find_running_supervisors(root)
    existing = [x for x in existing if int(x.get("pid") or 0) != os.getpid()]
    if existing:
        owner = sorted(existing, key=lambda x: int(x.get("pid") or 0))[0]
        owner_pid = int(owner.get("pid") or 0)
        _write_pid_lock(lock, root, owner_pid, float(owner.get("create_time") or 0.0))
        print(f"A113_ALREADY_RUNNING_PID={owner_pid}")
        return 0

    if lock.exists():
        try:
            lock.unlink()
            if old > 0:
                print(f"A113_STALE_OR_REUSED_PID_LOCK_REMOVED={old}")
        except OSError as exc:
            print(f"A113_PID_LOCK_REMOVE_FAILED={type(exc).__name__}:{exc}")
            return 2

    own = _process_snapshot(os.getpid())
    _write_pid_lock(
        lock, root, os.getpid(), float(own.get("create_time") or 0.0), startup_token_sha256=token_sha256
    )
    stop = {"value": False}
    heartbeat_stop = threading.Event()
    heartbeat_guard = threading.Lock()
    heartbeat_state: dict[str, Any] = {
        "phase": "STARTING",
        "auto_execute": bool(auto_execute),
        "interval_seconds": max(30.0, float(interval)),
        "cycle_count": 0,
        "last_cycle_status": "",
        "work_id": "",
        "startup_token_sha256": token_sha256,
        "startup_ready": False,
    }

    def _pulse(phase: str | None = None, **extra: Any) -> None:
        with heartbeat_guard:
            if phase:
                heartbeat_state["phase"] = phase
            heartbeat_state.update({k: v for k, v in extra.items() if v is not None})
            snapshot = dict(heartbeat_state)
        write_supervisor_heartbeat(root, str(snapshot.pop("phase", "UNKNOWN")), **snapshot)

    def _heartbeat_worker() -> None:
        # Do not set a phase here: the main thread owns state transitions. This
        # avoids a race where a late STARTING pulse overwrites READY.
        while not heartbeat_stop.wait(5.0):
            try:
                _pulse()
            except Exception:
                pass

    def _stop(*_: Any) -> None:
        stop["value"] = True

    for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
        if sig is not None:
            try:
                signal.signal(sig, _stop)
            except Exception:
                pass

    # Write the first heartbeat synchronously before constructing SQLite-backed
    # services. If startup later fails, the installer can distinguish a live
    # child from a missing/foreign PID without relying on CIM timing.
    _pulse("STARTING", startup_ready=False)
    heartbeat_thread = threading.Thread(target=_heartbeat_worker, name="a113-heartbeat", daemon=True)
    heartbeat_thread.start()

    sup: Supervisor | None = None
    startup_deadline = time.time() + max(5.0, float(startup_timeout))
    last_startup_error_type = ""
    last_startup_error_sha256 = ""
    while not stop["value"] and time.time() < startup_deadline:
        try:
            sup = Supervisor(root, phase_callback=lambda phase, **extra: _pulse(phase, **extra))
            break
        except Exception as exc:
            last_startup_error_type = type(exc).__name__
            last_startup_error_sha256 = hashlib.sha256(
                f"{type(exc).__name__}:{exc}".encode("utf-8", "replace")
            ).hexdigest()
            try:
                _pulse(
                    "STARTUP_RETRY", startup_ready=False,
                    startup_error_type=last_startup_error_type,
                    startup_error_sha256=last_startup_error_sha256,
                )
            except Exception:
                pass
            print(
                f"A113_STARTUP_RETRY={last_startup_error_type}:{last_startup_error_sha256}",
                flush=True,
            )
            time.sleep(1.0)

    if sup is None:
        try:
            _pulse(
                "STARTUP_ERROR", startup_ready=False,
                startup_error_type=last_startup_error_type or "StartupTimeout",
                startup_error_sha256=last_startup_error_sha256,
            )
        except Exception:
            pass
        print(
            f"A113_STARTUP_ERROR={last_startup_error_type or 'StartupTimeout'}:{last_startup_error_sha256}",
            flush=True,
        )
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=2.0)
        try:
            current = _read_pid_lock(lock)
            if int(current.get("pid") or 0) == os.getpid():
                lock.unlink()
        except Exception:
            pass
        return 3

    _pulse(
        "READY", startup_ready=True, startup_error_type="", startup_error_sha256=""
    )
    print(f"A113_SUPERVISOR=STARTED PID={os.getpid()} INTERVAL={interval}", flush=True)
    try:
        while not stop["value"]:
            try:
                _pulse("CYCLE_START")
                out = sup.cycle(auto_execute=auto_execute)
                with heartbeat_guard:
                    heartbeat_state["cycle_count"] = int(heartbeat_state.get("cycle_count") or 0) + 1
                _pulse(
                    "CYCLE_COMPLETE",
                    last_cycle_status=out.get("status"),
                    work_id=out.get("work_id") or "",
                    cycle_id=out.get("cycle_id") or "",
                )
                print(json.dumps({"status": out.get("status"), "work_id": out.get("work_id"), "at": out.get("at")}, ensure_ascii=False), flush=True)
            except Exception as exc:
                _pulse("CYCLE_ERROR", last_cycle_status=f"{type(exc).__name__}:{exc}")
                print(f"A113_CYCLE_ERROR={type(exc).__name__}:{exc}", flush=True)
                traceback.print_exc()
            deadline = time.time() + max(30.0, float(interval))
            _pulse("IDLE_SLEEP")
            while not stop["value"] and time.time() < deadline:
                time.sleep(min(1.0, deadline - time.time()))
    finally:
        try:
            _pulse("STOPPING")
        except Exception:
            pass
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=2.0)
        try:
            write_supervisor_heartbeat(
                root, "STOPPED", cycle_count=heartbeat_state.get("cycle_count", 0),
                startup_token_sha256=token_sha256, startup_ready=False,
            )
        except Exception:
            pass
        try:
            current = _read_pid_lock(lock)
            if int(current.get("pid") or 0) == os.getpid():
                lock.unlink()
        except Exception:
            pass
    return 0

def self_test() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="novelfinder_a113_selftest_", ignore_cleanup_errors=True) as td:
        root = Path(td)
        (root / "data" / "diagnostics").mkdir(parents=True)
        (root / "data" / "diagnostics" / "failure.json").write_text(json.dumps({
            "version": "T1", "status": "failed", "stage": "unit_test_stage", "project_id": "fixture", "error": "RuntimeError fixture"
        }), encoding="utf-8")
        sup = Supervisor(root)
        scan = sup.scan()
        items = sup.store.list_open(20)
        assert items, "scanner did not discover fixture"
        work_id = str(items[0]["work_id"])
        save_focus(root, {"enabled": True, "work_id": work_id, "intensity": 5, "allow_paid_external": True, "auto_apply_validated_code": True})
        focus = load_focus(root)
        assert focus["work_id"] == work_id and focus["intensity"] == 5
        handoff = sup._dispatch_handoff(work_id, sup.store.get(work_id), dict(sup.store.get(work_id).get("metadata") or {}))
        assert Path(handoff["path"]).exists()
        return {"version": VERSION, "status": "PASS", "discovered": len(items), "focus": focus, "handoff": handoff, "scan": scan}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NovelFinder A1.13 Autonomous Completion Supervisor")
    parser.add_argument("--root", default=None)
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--analyze", metavar="WORK_ID")
    parser.add_argument("--execute", metavar="WORK_ID")
    parser.add_argument("--cycle", action="store_true")
    parser.add_argument("--loop", type=float, metavar="SECONDS")
    parser.add_argument("--auto", action="store_true")
    parser.add_argument("--focus", metavar="WORK_ID")
    parser.add_argument("--clear-focus", action="store_true")
    parser.add_argument("--intensity", type=int, default=3)
    parser.add_argument("--max-task-usd", type=float, default=0.0)
    parser.add_argument("--max-day-usd", type=float, default=0.0)
    parser.add_argument("--allow-paid", action="store_true",
                        help="explicit opt-in to automatic paid spend within the USD caps")
    parser.add_argument("--no-paid", action="store_true")
    parser.add_argument("--no-auto-apply", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--startup-token", default="", help=argparse.SUPPRESS)
    parser.add_argument("--rebuild-index", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        print(json.dumps(self_test(), ensure_ascii=False, indent=2, default=str))
        return 0
    root = project_root(args.root)
    if args.clear_focus:
        print(json.dumps(clear_focus(root), ensure_ascii=False, indent=2))
        return 0
    if args.focus:
        focus = save_focus(root, {
            "enabled": True, "work_id": args.focus, "intensity": args.intensity,
            "allow_paid_external": bool(args.allow_paid and not args.no_paid),
            "automatic_paid": bool(args.allow_paid and not args.no_paid),
            "max_cost_per_task_usd": max(0.0, args.max_task_usd), "max_cost_per_day_usd": max(0.0, args.max_day_usd),
            "auto_apply_validated_code": not args.no_auto_apply,
        })
        print(json.dumps(focus, ensure_ascii=False, indent=2))
        return 0
    if args.loop is not None:
        return run_loop(root, args.loop, args.auto, startup_token=args.startup_token)
    sup = Supervisor(root)
    if args.rebuild_index:
        out = sup.store.rebuild_coordination_index()
    elif args.scan:
        out = sup.scan()
    elif args.analyze:
        out = sup.analyze(args.analyze, force=True)
    elif args.execute:
        out = sup.execute(args.execute)
    elif args.cycle:
        out = sup.cycle(auto_execute=args.auto)
    elif args.status:
        out = {
            "version": VERSION,
            "counts": sup.store.counts(),
            "focus": load_focus(root),
            "open": sup.store.list_open(100),
            "latest": str(status_path(root)),
            "heartbeat": str(heartbeat_path(root)),
        }
    else:
        out = sup.cycle(auto_execute=False)
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# BEGIN NOVELFINDER A1.13.14.3.2 COMPUTER USE BINDING
try:
    from novelfinder.services.computer_use_authority_a1131432 import (
        broker_capability as computer_use_broker_capability_a1131432,
        execute as computer_use_execute_a1131432,
        status as computer_use_status_a1131432,
        supervisor_capability as computer_use_supervisor_capability_a1131432,
    )
    COMPUTER_USE_A1131432_AVAILABLE = True
except Exception:
    COMPUTER_USE_A1131432_AVAILABLE = False

    def computer_use_status_a1131432():
        return {
            "version": "A1.13.14.3.2",
            "ready": False,
        }

    def computer_use_execute_a1131432(request):
        raise RuntimeError(
            "A1.13.14.3.2 Computer Use authority unavailable"
        )

    def computer_use_broker_capability_a1131432():
        return {
            "kind": "computer_use",
            "available": False,
        }

    def computer_use_supervisor_capability_a1131432():
        return {
            "capability": "computer_use",
            "ready": False,
        }
# END NOVELFINDER A1.13.14.3.2 COMPUTER USE BINDING


# BEGIN NOVELFINDER A1.13.14.3.3 INTENT ROUTER
try:
    from novelfinder.services.computer_use_intent_router_a1131433 import (
        capability as computer_use_intent_capability_a1131433,
        classify as computer_use_classify_a1131433,
        route_task as computer_use_route_task_a1131433,
    )
    COMPUTER_USE_INTENT_ROUTER_A1131433_AVAILABLE = True
except Exception:
    COMPUTER_USE_INTENT_ROUTER_A1131433_AVAILABLE = False

    def computer_use_classify_a1131433(task, **kwargs):
        return {
            "version": "A1.13.14.3.3",
            "route": "general",
            "needs_computer": False,
            "automatic_paid": False,
        }

    def computer_use_route_task_a1131433(task, **kwargs):
        return computer_use_classify_a1131433(
            task,
            **kwargs,
        )

    def computer_use_intent_capability_a1131433():
        return {
            "capability": "computer_use_intent_router",
            "ready": False,
            "automatic_paid": False,
        }
# END NOVELFINDER A1.13.14.3.3 INTENT ROUTER


# BEGIN NOVELFINDER A1.13.14.3.4 GUARDED EXECUTION LOOP
try:
    from novelfinder.services.computer_use_execution_loop_a1131434 import (
        capability as computer_use_execution_capability_a1131434,
        dry_run as computer_use_dry_run_a1131434,
        execute_plan as computer_use_execute_plan_a1131434,
        snapshot as computer_use_snapshot_a1131434,
    )
    COMPUTER_USE_EXECUTION_LOOP_A1131434_AVAILABLE = True
except Exception:
    COMPUTER_USE_EXECUTION_LOOP_A1131434_AVAILABLE = False

    def computer_use_execution_capability_a1131434():
        return {
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_dry_run_a1131434(plan):
        return {
            "valid": False,
        }

    def computer_use_execute_plan_a1131434(plan):
        raise RuntimeError(
            "Computer Use execution loop unavailable"
        )

    def computer_use_snapshot_a1131434(**kwargs):
        return {
            "ok": False,
        }
# END NOVELFINDER A1.13.14.3.4 GUARDED EXECUTION LOOP


# BEGIN NOVELFINDER A1.13.14.3.5 LOCAL ACTION PLANNER
try:
    from novelfinder.services.computer_use_local_action_planner_a1131435 import (
        capability as computer_use_local_planner_capability_a1131435,
        plan_task as computer_use_plan_task_a1131435,
        select_model as computer_use_select_model_a1131435,
    )
    COMPUTER_USE_LOCAL_ACTION_PLANNER_A1131435_AVAILABLE = True
except Exception:
    COMPUTER_USE_LOCAL_ACTION_PLANNER_A1131435_AVAILABLE = False

    def computer_use_plan_task_a1131435(task, **kwargs):
        return {
            "version": "A1.13.14.3.5",
            "status": "UNAVAILABLE",
            "task": task,
            "automatic_paid": False,
            "plan": None,
        }

    def computer_use_local_planner_capability_a1131435():
        return {
            "capability": "local_action_planner",
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_select_model_a1131435(models=None):
        return None
# END NOVELFINDER A1.13.14.3.5 LOCAL ACTION PLANNER


# BEGIN NOVELFINDER A1.13.14.3.6 PLAN EXECUTION POLICY
try:
    from novelfinder.services.computer_use_plan_execution_policy_a1131436 import (
        authorize_plan as computer_use_authorize_plan_a1131436,
        capability as computer_use_execution_policy_capability_a1131436,
        classify_plan as computer_use_classify_plan_a1131436,
        plan_and_execute as computer_use_plan_and_execute_a1131436,
    )
    COMPUTER_USE_EXECUTION_POLICY_A1131436_AVAILABLE = True
except Exception:
    COMPUTER_USE_EXECUTION_POLICY_A1131436_AVAILABLE = False

    def computer_use_execution_policy_capability_a1131436():
        return {
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_classify_plan_a1131436(plan):
        return {
            "valid": False,
            "automatic_paid": False,
        }

    def computer_use_authorize_plan_a1131436(plan, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "automatic_paid": False,
        }

    def computer_use_plan_and_execute_a1131436(task, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "executed": False,
            "automatic_paid": False,
        }
# END NOVELFINDER A1.13.14.3.6 PLAN EXECUTION POLICY


# BEGIN NOVELFINDER A1.13.14.3.7 CLOSED LOOP AGENT
try:
    from novelfinder.services.computer_use_closed_loop_agent_a1131437 import (
        capability as computer_use_closed_loop_capability_a1131437,
        evaluate_goal as computer_use_evaluate_goal_a1131437,
        run_closed_loop as computer_use_run_closed_loop_a1131437,
    )
    COMPUTER_USE_CLOSED_LOOP_A1131437_AVAILABLE = True
except Exception:
    COMPUTER_USE_CLOSED_LOOP_A1131437_AVAILABLE = False

    def computer_use_closed_loop_capability_a1131437():
        return {
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_run_closed_loop_a1131437(task, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "task": task,
            "automatic_paid": False,
        }

    def computer_use_evaluate_goal_a1131437(*args, **kwargs):
        return {
            "done": False,
            "confidence": 0.0,
        }
# END NOVELFINDER A1.13.14.3.7 CLOSED LOOP AGENT


# BEGIN NOVELFINDER A1.13.14.3.8 VISUAL GROUNDING
try:
    from novelfinder.services.computer_use_visual_grounding_a1131438 import (
        accessible_controls as computer_use_accessible_controls_a1131438,
        capability as computer_use_visual_grounding_capability_a1131438,
        discover_vision_models as computer_use_discover_vision_models_a1131438,
        ground_accessibility as computer_use_ground_accessibility_a1131438,
        ground_target as computer_use_ground_target_a1131438,
    )
    COMPUTER_USE_VISUAL_GROUNDING_A1131438_AVAILABLE = True
except Exception:
    COMPUTER_USE_VISUAL_GROUNDING_A1131438_AVAILABLE = False

    def computer_use_visual_grounding_capability_a1131438():
        return {
            "ready": False,
            "automatic_click": False,
            "automatic_paid": False,
        }

    def computer_use_discover_vision_models_a1131438():
        return {
            "vision_models": [],
            "selected_vision_model": None,
        }

    def computer_use_ground_accessibility_a1131438(target):
        return {
            "ok": False,
            "target": target,
        }

    def computer_use_ground_target_a1131438(target):
        return {
            "ok": False,
            "target": target,
            "automatic_paid": False,
        }

    def computer_use_accessible_controls_a1131438(**kwargs):
        return {
            "ok": False,
            "items": [],
        }
# END NOVELFINDER A1.13.14.3.8 VISUAL GROUNDING
