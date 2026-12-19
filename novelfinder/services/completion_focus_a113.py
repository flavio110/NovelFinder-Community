from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "A1.13.5-focus-policy-live-queue-1"

DEFAULT_FOCUS: dict[str, Any] = {
    "enabled": False,
    "work_id": "",
    "intensity": 3,
    "allow_paid_external": False,
    "automatic_paid": False,
    "max_cost_per_task_usd": 0.0,
    "max_cost_per_hour_usd": 0.0,
    "max_cost_per_day_usd": 0.0,
    "max_identical_paid_retry": 2,
    "prefer_external_when_faster": True,
    "auto_apply_validated_code": True,
    "auto_apply_requires_tests_when_available": True,
    "reduce_background_priority": True,
    "planner_rounds": 3,
    "notes": "",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def focus_path(root: Path | str) -> Path:
    return Path(root) / "data" / "work_control" / "a113_focus.json"


def load_focus(root: Path | str) -> dict[str, Any]:
    path = focus_path(root)
    data: dict[str, Any] = {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data = raw
    except Exception:
        data = {}
    merged = dict(DEFAULT_FOCUS)
    merged.update(data)
    merged["intensity"] = max(1, min(5, int(merged.get("intensity") or 3)))
    for key in ("max_cost_per_task_usd", "max_cost_per_hour_usd", "max_cost_per_day_usd"):
        try:
            merged[key] = max(0.0, float(merged.get(key) or 0.0))
        except Exception:
            merged[key] = float(DEFAULT_FOCUS[key])
    return merged


def save_focus(root: Path | str, updates: dict[str, Any]) -> dict[str, Any]:
    root = Path(root)
    path = focus_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = load_focus(root)
    for key, value in dict(updates or {}).items():
        if key in DEFAULT_FOCUS or key in {"updated_at", "updated_by"}:
            data[key] = value
    data["intensity"] = max(1, min(5, int(data.get("intensity") or 3)))
    data["updated_at"] = utc_now()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp_name, path)
    finally:
        try:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        except OSError:
            pass
    return data


def clear_focus(root: Path | str) -> dict[str, Any]:
    return save_focus(root, {"enabled": False, "work_id": "", "notes": "",
                            "allow_paid_external": False, "automatic_paid": False,
                            "max_cost_per_task_usd": 0.0, "max_cost_per_hour_usd": 0.0,
                            "max_cost_per_day_usd": 0.0})


def focus_multiplier(focus: dict[str, Any], work_id: str) -> float:
    if not focus.get("enabled"):
        return 1.0
    if str(focus.get("work_id") or "") != str(work_id or ""):
        return 0.55 if focus.get("reduce_background_priority", True) else 1.0
    return {1: 1.5, 2: 2.5, 3: 4.0, 4: 6.5, 5: 10.0}.get(int(focus.get("intensity") or 3), 4.0)


def resource_policy(focus: dict[str, Any], work_id: str) -> dict[str, Any]:
    selected = bool(focus.get("enabled") and str(focus.get("work_id") or "") == str(work_id or ""))
    intensity = int(focus.get("intensity") or 3)
    return {
        "focused": selected,
        "intensity": intensity if selected else 0,
        "priority_multiplier": focus_multiplier(focus, work_id),
        "allow_paid_external": bool(focus.get("allow_paid_external", False)) if selected else False,
        "automatic_paid": bool(focus.get("automatic_paid", False)) if selected else False,
        "max_cost_per_task_usd": float(focus.get("max_cost_per_task_usd") or 0.0) if selected else 0.0,
        "max_cost_per_hour_usd": float(focus.get("max_cost_per_hour_usd") or 0.0) if selected else 0.0,
        "max_cost_per_day_usd": float(focus.get("max_cost_per_day_usd") or 0.0) if selected else 0.0,
        "max_identical_paid_retry": int(focus.get("max_identical_paid_retry") or 2),
        "planner_rounds": int(focus.get("planner_rounds") or 3) if selected else 1,
        "prefer_external_when_faster": bool(focus.get("prefer_external_when_faster", True)),
        "auto_apply_validated_code": bool(focus.get("auto_apply_validated_code", True)) if selected else False,
        "cpu_weight": 1.0 + (0.30 * intensity if selected else 0.0),
        "gpu_weight": 1.0 + (0.40 * intensity if selected else 0.0),
        "external_weight": 1.0 + (0.50 * intensity if selected else 0.0),
    }
