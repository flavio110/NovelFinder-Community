from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import importlib,json,os,time
from pathlib import Path
from typing import Any

VERSION="1.1-foundation-14-control-plane-v2"
ROOT=Path(__file__).resolve().parents[2]

MODULES={
 "state":"novelfinder.services.project_state_v2",
 "segments":"novelfinder.services.segment_checkpoint",
 "resources":"novelfinder.services.resource_budget_manager",
 "observability":"novelfinder.services.unified_observability",
 "quality":"novelfinder.services.quality_gate_engine",
 "translation_dubbing":"novelfinder.services.translation_dubbing_engine_v2",
 "audio":"novelfinder.services.audio_engine_v2",
 "video":"novelfinder.services.video_engine_v2",
 "recovery":"novelfinder.services.pipeline_recovery_v2",
 "supervisor":"novelfinder.services.autonomous_supervisor_v2",
 "publication":"novelfinder.services.publication_monetization_engine_v2",
 "ingest":"novelfinder.services.multiplatform_ingest_v2",
 "connectors":"novelfinder.services.connector_health_router_v2",
}

def module_health()->dict[str,Any]:
    rows={}
    for name,mod in MODULES.items():
        try:
            importlib.import_module(mod)
            rows[name]={"ok":True,"module":mod}
        except Exception as exc:
            rows[name]={"ok":False,"module":mod,"error":f"{type(exc).__name__}: {exc}"}
    return {"version":VERSION,"ok":all(x["ok"] for x in rows.values()),"modules":rows}

def resource_health(root=None)->dict[str,Any]:
    try:
        from novelfinder.services.resource_budget_manager import snapshot,budget
        snap=snapshot(root)
        return {"ok":True,"snapshot":snap,
                "cpu":budget("cpu",2,root),"gpu":budget("gpu",1,root),
                "network":budget("network",2,root),"ffmpeg":budget("ffmpeg",1,root)}
    except Exception as exc:
        return {"ok":False,"error":str(exc)}

def quality_health()->dict[str,Any]:
    return {"ok":True,
            "translation_policy":"quality_gate_engine",
            "dubbing_policy":"quality_gate_engine",
            "audio_guard":"audio_engine_v2",
            "render_guard":"video_engine_v2"}

def connector_health(connectors:dict[str,dict[str,Any]]|None=None)->dict[str,Any]:
    try:
        from novelfinder.services.connector_health_router_v2 import health_matrix
        matrix=health_matrix(connectors or {})
        return {"ok":True,"matrix":matrix}
    except Exception as exc:
        return {"ok":False,"error":str(exc)}

def production_gate(*,root=None,connectors:dict[str,dict[str,Any]]|None=None,
                    require_publish:bool=False)->dict[str,Any]:
    modules=module_health()
    resources=policy_dynamic_value('dyn_51fed88bbd2baba351fe8e90', resource_health(root))
    blockers=[]
    warnings=[]
    if not modules["ok"]: blockers.append("module_import_failure")
    if not resources.get("ok"): blockers.append("resource_guard_unavailable")
    else:
        snap=resources.get("snapshot") or {}
        if str(snap.get("level") or "")=="emergency": blockers.append("resource_emergency")
        if bool(snap.get("cpu_pressure")): warnings.append("cpu_pressure")
        gpu=(policy_dynamic_value('dyn_64023c9b266f5734b530cc9f', snap.get("gpu") or {}))
        if gpu.get("available") and float(gpu.get("temp_c") or 0)>=78: warnings.append("gpu_hot")
    c=connector_health(connectors)
    if require_publish:
        healthy=int(((c.get("matrix") or {}).get("healthy") or 0))
        if healthy<=0: blockers.append("no_healthy_connector")
    return {"version":VERSION,"ready":not blockers,"blockers":blockers,"warnings":warnings,
            "modules":modules,"resources":resources,"connectors":c,"quality":quality_health()}

def dry_run_plan(*,source_kind:str="local_file",target_languages:list[str]|None=None,
                 publish_platforms:list[str]|None=None)->dict[str,Any]:
    langs=target_languages or ["pt-BR"]
    pubs=publish_platforms or []
    stages=["ingest","analysis","translation","tts","audio_mix","render"]
    if pubs: stages.append("publish")
    return {"version":VERSION,"source_kind":source_kind,"target_languages":langs,
            "publish_platforms":pubs,"stages":stages,
            "heavy_work":False,
            "note":"Planejamento somente; não baixa, traduz, dubla, renderiza nem publica."}

def readiness_score(gate:dict[str,Any])->dict[str,Any]:
    score=100
    score-=25*len(gate.get("blockers") or [])
    score-=5*len(gate.get("warnings") or [])
    score=max(0,min(100,score))
    return {"score":score,"grade":"A" if score>=90 else "B" if score>=75 else "C" if score>=60 else "D"}

def full_report(*,root=None,connectors:dict[str,dict[str,Any]]|None=None)->dict[str,Any]:
    gate=production_gate(root=root,connectors=connectors)
    return {"version":VERSION,"timestamp":time.time(),"gate":gate,
            "readiness":readiness_score(gate),
            "dry_run":dry_run_plan(source_kind="local_file",target_languages=["pt-BR","en-US"],
                                   publish_platforms=["youtube"])}

def save_report(root=None,data:dict[str,Any]|None=None)->Path:
    r=Path(root).resolve() if root else ROOT
    out=r/"diagnostics/foundation14_control_plane.json";out.parent.mkdir(parents=True,exist_ok=True)
    tmp=out.with_suffix(".tmp");payload=data or full_report(root=r)
    tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"));os.replace(tmp,out);return out
