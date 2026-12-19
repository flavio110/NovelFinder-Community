"""Authoritative reconciliation between full-cycle SQLite state and runtime activity."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

_ACTIVE_STATES = frozenset({"active", "running", "processing", "working", "starting", "resuming"})
_TERMINAL_STAGE_STATUSES = frozenset({"complete", "cancelled"})


def authoritative_stage(cycle_summary: dict, activity_snapshot: Optional[dict] = None) -> str:
    """Return the live activity stage when a producer is active, otherwise the
    durable FullCycleStore next stage.

    Runtime activity never rewrites durable state by itself; it only prevents a
    live producer from being mistaken for an interrupted one.
    """
    activity = dict(activity_snapshot or {})
    state = str(activity.get("state") or activity.get("display_state") or "").casefold()
    app_alive = bool(activity.get("app_alive"))
    live_stage = str(activity.get("stage") or activity.get("kind") or "").strip()
    if live_stage and (app_alive or state in _ACTIVE_STATES):
        return live_stage
    return str((cycle_summary or {}).get("next_stage") or "")


def _runtime_active(activity_snapshot: Optional[dict]) -> bool:
    activity = dict(activity_snapshot or {})
    if bool(activity.get("app_alive")):
        return True
    state = str(activity.get("state") or "").casefold()
    display = str(activity.get("display_state") or "").casefold()
    return state in _ACTIVE_STATES or display in _ACTIVE_STATES


def recover_interrupted_cycle(cycle_store: Any, run_id: str, activity_snapshot: dict) -> dict[str, Any]:
    """Reopen orphaned ``running`` stages after an interrupted process.

    Safety contract:
    - if runtime activity is live, mutate nothing;
    - only stages currently marked ``running`` are reopened;
    - reopening uses ``FullCycleStore.reset_stage`` so attempts, details and
      artifacts stay intact while status becomes ``pending``;
    - completed/blocked/failed stages are never changed by this recovery pass.
    """
    summary_before = cycle_store.summary(run_id)
    running = [
        str(item.get("stage") or "")
        for item in summary_before.get("stages") or []
        if str(item.get("status") or "").casefold() == "running" and str(item.get("stage") or "")
    ]
    activity = dict(activity_snapshot or {})
    if _runtime_active(activity):
        return {
            "run_id": run_id,
            "reopened_stages": [],
            "resumed_from": "",
            "runtime_active": True,
            "activity_at_recovery": activity,
            "summary_before": summary_before,
            "summary": summary_before,
        }

    reopened: list[str] = []
    for stage in running:
        cycle_store.reset_stage(run_id, stage)
        reopened.append(stage)

    summary_after = cycle_store.summary(run_id)
    resumed_from = reopened[0] if reopened else str(summary_after.get("next_stage") or "")
    return {
        "run_id": run_id,
        "reopened_stages": reopened,
        "resumed_from": resumed_from,
        "runtime_active": False,
        "activity_at_recovery": activity,
        "summary_before": summary_before,
        "summary": summary_after,
    }


def save_report(path: Path, result: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    from novelfinder.services.safe_io import atomic_write_text
    atomic_write_text(path, json.dumps(result, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def weighted_progress(cycle_summary: dict, activity_snapshot: Optional[dict] = None) -> dict[str, Any]:
    """Return progress using the same durable statuses as ``FullCycleStore``."""
    summary = dict(cycle_summary or {})
    stages = list(summary.get("stages") or [])
    if not stages:
        return {"stage": "", "percent": 0.0}
    if "progress_percent" in summary:
        try:
            percent = float(summary.get("progress_percent") or 0.0)
        except (TypeError, ValueError):
            percent = 0.0
    else:
        terminal = sum(1 for item in stages if str(item.get("status") or "").casefold() in _TERMINAL_STAGE_STATUSES)
        percent = (terminal / len(stages)) * 100.0
    stage = authoritative_stage(summary, activity_snapshot)
    return {"stage": stage, "percent": round(max(0.0, min(100.0, percent)), 1)}
