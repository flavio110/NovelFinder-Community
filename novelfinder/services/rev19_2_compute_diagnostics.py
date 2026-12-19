from __future__ import annotations
import json,time
from pathlib import Path
def report(root):
    root=Path(root); result={"version":"REV19.2","generated_at":time.time()}
    try:
        from novelfinder.services.adaptive_compute_router import diagnostics
        result["adaptive_compute"]=diagnostics()
    except Exception as e: result["adaptive_compute"]={"error":str(e)}
    try:
        from novelfinder.services.system_safety_supervisor import current_state
        result["safety"]=current_state(root)
    except Exception as e: result["safety"]={"error":str(e)}
    out=root/"diagnostics/rev19_2_compute_report.json"; out.parent.mkdir(parents=True,exist_ok=True)
    tmp=out.with_suffix(".tmp"); tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8"); tmp.replace(out); return result
