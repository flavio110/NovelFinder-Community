from __future__ import annotations
import json,time
from pathlib import Path
def report(root):
    root=Path(root); out={"version":"REV19.1","generated_at":time.time()}
    try:
        from novelfinder.services.system_safety_supervisor import current_state
        out["safety_supervisor"]=current_state(root)
    except Exception as e: out["safety_supervisor"]={"error":str(e)}
    try:
        from novelfinder.services.runtime_resource_governor import resource_guard_diagnostics
        out["resource_guard"]=resource_guard_diagnostics(root)
    except Exception as e: out["resource_guard"]={"error":str(e)}
    p = root / "diagnostics/rev19_safety_report.json"
    from novelfinder.services.consistency_fabric import diagnostic_json
    diagnostic_json(p, out, domain="rev19_safety")
    return out
