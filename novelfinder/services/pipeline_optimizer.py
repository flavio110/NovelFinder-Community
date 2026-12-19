from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
import json, os, time
from pathlib import Path
from typing import Any

VERSION="1.1-foundation-5-optimizer"
ROOT=Path(__file__).resolve().parents[2]

def _root(root=None)->Path: return Path(root).resolve() if root else ROOT

def recommend(root=None)->dict[str,Any]:
    r=_root(root)
    try:
        from novelfinder.services.unified_observability import build_summary
        summary=build_summary(r)
    except Exception as exc:
        summary={"operations":{},"error":str(exc)}
    try:
        from novelfinder.services.resource_budget_manager import diagnostics
        resources=policy_dynamic_value('dyn_f99b8ee93c270256982cdb41', diagnostics(r))
    except Exception as exc:
        resources=policy_dynamic_value('dyn_4d2cd87785f7b231488f4202', {"error":str(exc)})
    rec=[]
    for name,data in (summary.get("operations") or {}).items():
        avg=float(data.get("average_elapsed_seconds") or 0)
        err=float(data.get("error_rate") or 0)
        if err>=0.10:
            rec.append({"priority":"high","module":name,"action":"corrigir falhas antes de aumentar paralelismo","error_rate":err})
        elif avg>=30:
            rec.append({"priority":"medium","module":name,"action":"medir cache/checkpoint e backend alternativo","average_seconds":avg})
    snap=((resources.get("snapshot") or {}))
    if snap.get("cpu_pressure"):
        rec.append({"priority":"high","module":"resource_guardian","action":"manter CPU em 1 worker sob pressao; preferir GPU apenas em tarefas CUDA compativeis"})
    return {"version":VERSION,"timestamp":time.time(),"recommendations":rec,
            "observability":summary,"resources":resources}

def persist(root=None)->Path:
    r=_root(root); out=r/"diagnostics/optimization/foundation5_recommendations.json"
    out.parent.mkdir(parents=True,exist_ok=True); tmp=out.with_suffix(".tmp")
    tmp.write_text(json.dumps(recommend(r),ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8")); os.replace(tmp,out); return out
