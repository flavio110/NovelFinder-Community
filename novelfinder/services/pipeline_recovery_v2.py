from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import uuid

import threading

import os

from novelfinder.services.consistency_fabric import named_file_lock

import json,time
from pathlib import Path
from typing import Any

VERSION="1.1-foundation-9-pipeline-recovery-v2"

STAGES=("download","analysis","translation","tts","audio_mix","render","publish")

def stage_state(name:str,ready:bool=False,fingerprint:str="",details:dict[str,Any]|None=None)->dict[str,Any]:
    return {"stage":name,"ready":bool(ready),"fingerprint":str(fingerprint or ""),"details":details or {}}

def recovery_plan(states:dict[str,dict[str,Any]],failed_stage:str)->dict[str,Any]:
    failed=str(failed_stage)
    if failed not in STAGES: return {"version":VERSION,"failed_stage":failed,"redo":[failed],"preserve":[]}
    idx=STAGES.index(failed); preserve=[]; redo=[]
    for i,name in enumerate(STAGES):
        ready=bool((states.get(name) or {}).get("ready"))
        if i<idx and ready: preserve.append(name)
        elif i==idx or (i>idx and not ready): redo.append(name)
        elif ready: preserve.append(name)
    return {"version":VERSION,"failed_stage":failed,"preserve":preserve,"redo":redo,
            "resume_from":redo[0] if redo else None}

def resource_lane(kind:str,cpu_percent:float=95.0,gpu_percent:float=95.0,vram_free_mb:float=0.0)->dict[str,Any]:
    kind=str(kind or "cpu").casefold()
    if kind=="network": return {"allowed":True,"workers":2,"reason":"rede independente de pressão moderada de CPU"}
    if kind=="gpu":
        allowed=bool(gpu_percent<80.0 and (vram_free_mb<=0.0 or vram_free_mb>=512.0))
        return {"allowed":allowed,"workers":1 if allowed else 0,"reason":"GPU segura" if allowed else "GPU/VRAM sob pressão"}
    allowed=cpu_percent<90.0
    return {"allowed":allowed,"workers":1 if allowed else 0,"reason":"CPU segura" if allowed else "CPU sob pressão"}

def system_plan(cpu_percent:float,gpu_percent:float=95.0,vram_free_mb:float=0.0)->dict[str,Any]:
    return {"version":VERSION,
      "network":resource_lane("network",cpu_percent,gpu_percent,vram_free_mb),
      "cpu":resource_lane("cpu",cpu_percent,gpu_percent,vram_free_mb),
      "gpu":resource_lane("gpu",cpu_percent,gpu_percent,vram_free_mb)}

def save_pipeline_checkpoint(path:Path|str,states:dict[str,dict[str,Any]])->Path:
    p=Path(path)
    with named_file_lock(
        "a1952:pipeline_recovery:" + str(p),
        timeout=12.0,
        fail_soft=False,
    ):
        p.parent.mkdir(parents=True,exist_ok=True);tmp = (p).with_name((p).name + f".a1952.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}.tmp")
        data={"version":VERSION,"updated_at":time.time(),"stages":states}
        tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        json.loads(tmp.read_text(encoding="utf-8"));tmp.replace(p);return p

def load_pipeline_checkpoint(path:Path|str)->dict[str,Any]:
    p=Path(path)
    if not p.is_file():return {"version":VERSION,"stages":{}}
    try:
        d=json.loads(p.read_text(encoding="utf-8"));return d if isinstance(d,dict) else {"version":VERSION,"stages":{}}
    except Exception:return {"version":VERSION,"stages":{}}

def health_summary(states:dict[str,dict[str,Any]])->dict[str,Any]:
    ready=[s for s in STAGES if bool((states.get(s) or {}).get("ready"))]
    pending=[s for s in STAGES if s not in ready]
    return {"version":VERSION,"ready":ready,"pending":pending,"complete":not pending,
            "progress_percent":round(100*len(ready)/len(STAGES),1)}
