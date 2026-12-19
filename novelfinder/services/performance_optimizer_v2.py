from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json
from pathlib import Path
from typing import Any,Iterable
VERSION="1.2-optimization-1-performance-advisor"
def _f(v:Any,d=0.0):
 try:return float(v)
 except Exception:return float(d)
def choose_lane(*,cpu_percent:float,gpu_percent:float,gpu_available:bool=False,gpu_temp_c:float=90.0,vram_percent:float=95.0):
 cpu,gpu,temp,vram=map(_f,(cpu_percent,gpu_percent,gpu_temp_c,vram_percent))
 if gpu_available and temp<78 and vram<82.0 and cpu>=65.0 and gpu<70.0:return {"lane":"gpu","reason":"cpu_pressure_gpu_headroom"}
 if cpu<70.0:return {"lane":"cpu","reason":"cpu_headroom"}
 if gpu_available and temp<78 and vram<88.0:return {"lane":"gpu","reason":"gpu_headroom"}
 return {"lane":"pause","reason":"no_safe_headroom"}
def concurrency_advice(*,cpu_percent:float,ram_percent:float,gpu_temp_c:float=90.0,vram_percent:float=95.0,current_workers:int=1,max_workers:int=1):
 cpu,ram,temp,vram=map(_f,(cpu_percent,ram_percent,gpu_temp_c,vram_percent));cur=max(1,int(current_workers));mx=max(1,int(max_workers))
 if cpu>=90.0 or ram>=90.0 or temp>=80 or vram>=95.0:return {"workers":1,"action":"brake"}
 if cpu>=75.0 or ram>=82.0 or temp>=76 or vram>=85.0:return {"workers":min(cur,2),"action":"hold_or_reduce"}
 if cpu<=45.0 and ram<=65.0 and temp<=70 and vram<=65.0:return {"workers":min(mx,cur+1),"action":"increase_one"}
 return {"workers":cur,"action":"hold"}
def stage_advice(stage:str,metrics:dict[str,Any]):
 cpu=policy_dynamic_value('dyn_8f00dd4597e254e6f9e4fef0', _f(metrics.get("cpu_percent")));gpu=policy_dynamic_value('dyn_45b1bbc13c4b88eafb373bcc', _f(metrics.get("gpu_percent")));temp=_f(metrics.get("gpu_temp_c"));vram=policy_dynamic_value('dyn_4a4d4334a59e6ae4ab012ea3', _f(metrics.get("vram_percent")))
 lane=choose_lane(cpu_percent=cpu,gpu_percent=gpu,gpu_available=bool(metrics.get("gpu_available",True)),gpu_temp_c=temp,vram_percent=vram);s=str(stage).casefold();a=[]
 if s in {"tts","translation","analysis"} and cpu>=65.0 and lane["lane"]=="gpu":a.append("prefer_gpu_capable_backend")
 if s in {"render","video"} and lane["lane"]=="gpu":a.append("prefer_hardware_encoder")
 if s in {"audio_mix","audio"} and cpu>=75.0:a.append("reduce_ffmpeg_threads")
 if _f(metrics.get("ram_percent"))>=85:a.append("reduce_batch_size")
 if temp>=78:a.append("cooldown_gpu")
 return {"version":VERSION,"stage":s,"lane":lane,"actions":a or ["keep_current_plan"]}
def estimate_eta(*,completed_units:int,total_units:int,elapsed_seconds:float):
 d=max(0,int(completed_units));t=max(0,int(total_units));e=max(0,_f(elapsed_seconds))
 if d<=0 or t<=d:return {"eta_seconds":0.0 if t<=d else None,"rate_per_second":0.0}
 r=d/e if e else 0;eta=(t-d)/r if r else None
 return {"eta_seconds":round(eta,1) if eta is not None else None,"rate_per_second":round(r,6)}
def optimization_plan(samples:Iterable[dict[str,Any]]):
 rows=list(samples)
 if not rows:return {"version":VERSION,"samples":0,"recommendations":[]}
 keys=("cpu_percent","gpu_percent","ram_percent","vram_percent","io_percent","network_percent","gpu_temp_c");avg={}
 for k in keys:
  vals=[_f(x.get(k)) for x in rows if x.get(k) is not None];avg[k]=sum(vals)/len(vals) if vals else 0
 rec=[]
 if avg["cpu_percent"]>=65 and avg["gpu_percent"]<70:rec.append("move_gpu_capable_work_to_gpu")
 if avg["ram_percent"]>=80:rec.append("reduce_batch_size")
 if avg["gpu_temp_c"]>=78:rec.append("gpu_cooldown")
 if avg["vram_percent"]>=88:rec.append("reduce_gpu_batch_or_model")
 if avg["io_percent"]>=80:rec.append("reduce_parallel_disk_writers")
 return {"version":VERSION,"samples":len(rows),"average":{k:round(v,2) for k,v in avg.items()},"recommendations":rec or ["no_change"]}
def save_plan(path,plan):
 from novelfinder.services.safe_io import atomic_write_text
 p=Path(path);p.parent.mkdir(parents=True,exist_ok=True);atomic_write_text(p,json.dumps(plan,ensure_ascii=False,indent=2)+"\n",encoding="utf-8");return p
