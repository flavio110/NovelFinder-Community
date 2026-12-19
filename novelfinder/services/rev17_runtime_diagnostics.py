from __future__ import annotations

import json
import platform
import time
from pathlib import Path
from typing import Any

from novelfinder.services.runtime_resource_governor import resource_guard_diagnostics
from novelfinder.services.global_worker_policy import diagnostics as worker_diagnostics
from novelfinder.services.gpu_lock_recovery import gpu_lock_status

VERSION = "0.9.11.4-r7.2.3.33+REV18"


def rev17_runtime_report(root: Path | str) -> dict[str, Any]:
    root = Path(root)
    report = {
        "version": VERSION,
        "generated_at": time.time(),
        "python": platform.python_version(),
        "resource_guard": resource_guard_diagnostics(root),
        "workers": worker_diagnostics(root),
        "gpu_locks": gpu_lock_status(),
    }
    out = root / "diagnostics" / "rev18_runtime_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out)
    return report
