from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

VERSION = "0.9.11.4-r7.2.3.33+REV18.5"


def runtime_report(root: Path | str) -> dict[str, Any]:
    root = Path(root)
    report: dict[str, Any] = {
        "version": VERSION,
        "generated_at": time.time(),
    }

    try:
        from novelfinder.services.runtime_resource_governor import resource_guard_diagnostics
        report["resource_guard"] = resource_guard_diagnostics(root)
    except Exception as exc:
        report["resource_guard"] = {
            "error": f"{type(exc).__name__}: {exc}"[:1200]
        }

    try:
        from novelfinder.services.global_worker_policy import diagnostics as worker_diagnostics
        report["workers"] = worker_diagnostics(root)
    except Exception as exc:
        report["workers"] = {
            "error": f"{type(exc).__name__}: {exc}"[:1200]
        }

    try:
        from novelfinder.services.universal_checkpoint import recovery_inventory
        report["checkpoints"] = recovery_inventory(root)
    except Exception as exc:
        report["checkpoints"] = {
            "error": f"{type(exc).__name__}: {exc}"[:1200]
        }

    stall = root / "diagnostics" / "dubbing_stall_state_rev18.json"
    if stall.is_file():
        try:
            report["dubbing_stall"] = json.loads(stall.read_text(encoding="utf-8"))
        except Exception as exc:
            report["dubbing_stall"] = {"error": str(exc)[:800]}

    out = root / "diagnostics" / "rev18_runtime_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(out)
    return report
