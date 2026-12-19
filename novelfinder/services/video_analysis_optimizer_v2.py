from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import hashlib,json,math,time
from pathlib import Path
from typing import Any,Iterable

VERSION="1.2-optimization-5-video-analysis-ai"

def frame_fingerprint(*,video_path:str|Path,start_s:float,end_s:float,model_id:str,settings:dict[str,Any]|None=None)->str:
    p=Path(video_path)
    stat=p.stat() if p.is_file() else None
    raw={
      "video":str(p),
      "size":stat.st_size if stat else 0,
      "mtime_ns":stat.st_mtime_ns if stat else 0,
      "start_s":round(float(start_s),3),
      "end_s":round(float(end_s),3),
      "model_id":str(model_id),
      "settings":settings or {}
    }
    return hashlib.sha256(json.dumps(raw,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def sampling_plan(*,duration_s:float,motion_score:float=0.5,scene_changes:int=0,max_frames:int=30)->dict[str,Any]:
    dur=max(0.0,float(duration_s))
    motion=max(0.0,min(1.0,float(motion_score)))
    scenes=max(0,int(scene_changes))
    if dur<=60:
        interval=1.0
    elif motion>=0.75 or scenes>=80:
        interval=2.0
    elif motion>=0.40 or scenes>=30:
        interval=4.0
    else:
        interval=8.0
    count=max(1,math.ceil(dur/interval)) if dur else 1
    if count>max_frames:
        interval=max(interval,dur/max_frames if max_frames else dur)
        count=max(1,math.ceil(dur/interval)) if dur else 1
    return {"interval_seconds":round(interval,3),"estimated_frames":count,"max_frames":max_frames}

def analysis_lane(*,cpu_percent:float,gpu_percent:float,ram_percent:float,vram_percent:float,
                  gpu_available:bool=False,gpu_temp_c:float=90.0,task:str="vision")->dict[str,Any]:
    cpu=policy_dynamic_value('dyn_39999296c772d96d32245b5e', float(cpu_percent));gpu=policy_dynamic_value('dyn_ce716a8db100d95c67f5a93f', float(gpu_percent));ram=policy_dynamic_value('dyn_ed3921811c272be764deed80', float(ram_percent));vram=policy_dynamic_value('dyn_e3abbadafe406ed66e20b5f1', float(vram_percent));temp=float(gpu_temp_c)
    task=str(task).casefold()
    gpu_capable=policy_dynamic_value('dyn_6a97bee88ca4ad081d3f1351', task in {"vision","ocr","whisper","embedding","scene","multimodal"})
    if ram>=90.0 or temp>=82 or vram>=95.0:
        return {"lane":"pause","action":"resource_brake","workers":0}
    if gpu_capable and gpu_available and temp<76 and vram<82.0 and gpu<70.0 and cpu>=65.0:
        return {"lane":"gpu","action":"offload_to_gpu","workers":1}
    if cpu>=90.0:
        return {"lane":"pause","action":"wait_cpu","workers":0}
    return {"lane":"cpu","action":"cpu_limited","workers":1}

def batch_plan(*,task:str,frame_count:int,cpu_percent:float,gpu_percent:float,
               ram_percent:float,vram_percent:float,gpu_temp_c:float=90.0)->dict[str,Any]:
    n=max(1,int(frame_count))
    cpu=policy_dynamic_value('dyn_49a35dbb3dcc19876dd33559', float(cpu_percent));gpu=policy_dynamic_value('dyn_27f481d414f3b73cc6248538', float(gpu_percent));ram=policy_dynamic_value('dyn_40c069c38ea97aa82d44c761', float(ram_percent));vram=policy_dynamic_value('dyn_82b6a98f0e3e05145523294a', float(vram_percent));temp=float(gpu_temp_c)
    base=8 if str(task).casefold() in {"vision","ocr","embedding"} else 4
    if ram>=90.0 or vram>=95.0 or temp>=80:
        size=1
    elif cpu>=75.0 or gpu>=80.0 or ram>=80.0 or vram>=85.0:
        size=max(1,base//2)
    elif cpu<=45.0 and gpu<=50.0 and ram<=65.0 and vram<=65.0 and temp<=70:
        size=min(16,base*2)
    else:
        size=base
    return {"batch_size":size,"estimated_batches":math.ceil(n/size),"task":str(task)}

def checkpoint_plan(items:Iterable[dict[str,Any]])->dict[str,Any]:
    done=[];retry=[];pending=[]
    for item in items:
        key=str(item.get("key") or item.get("id") or "")
        status=str(item.get("status") or "pending").casefold()
        if status in {"done","complete","ok","cached"}: done.append(key)
        elif status in {"failed","retry","paused","resource_guard_pause"}: retry.append(key)
        else: pending.append(key)
    return {"done":done,"retry":retry,"pending":pending,"resume_order":retry+pending}

def cache_decision(*,fingerprint:str,cached_fingerprint:str="",cached_path:str|Path|None=None)->dict[str,Any]:
    p=Path(cached_path) if cached_path else None
    reusable=bool(fingerprint and cached_fingerprint==fingerprint and p and p.is_file() and p.stat().st_size>0)
    return {"reuse":reusable,"action":"reuse_cache" if reusable else "analyze"}

def task_priority(task:str)->int:
    order={"transcription":100,"whisper":100,"scene":80,"vision":70,"ocr":60,"embedding":50,"research":40}
    return order.get(str(task).casefold(),30)

def prioritize(tasks:Iterable[dict[str,Any]])->list[dict[str,Any]]:
    rows=[dict(x) for x in tasks]
    return sorted(rows,key=lambda x:(task_priority(str(x.get("task") or "")),-float(x.get("estimated_seconds") or 0)),reverse=True)

def quality_gate(*,coverage:float,confidence:float,failed_items:int,total_items:int)->dict[str,Any]:
    coverage=float(coverage);confidence=float(confidence);failed=max(0,int(failed_items));total=max(0,int(total_items))
    fail_ratio=failed/max(1,total)
    reasons=[]
    if coverage<0.90: reasons.append("coverage_low")
    if confidence<0.65: reasons.append("confidence_low")
    if fail_ratio>0.05: reasons.append("too_many_failed_items")
    return {"approved":not reasons,"reasons":reasons,"failure_ratio":round(fail_ratio,4)}

def optimization_plan(metrics:dict[str,Any])->dict[str,Any]:
    lane=analysis_lane(cpu_percent=metrics.get("cpu_percent",0),gpu_percent=metrics.get("gpu_percent",0),
                       ram_percent=metrics.get("ram_percent",0),vram_percent=metrics.get("vram_percent",0),
                       gpu_available=bool(metrics.get("gpu_available",True)),
                       gpu_temp_c=metrics.get("gpu_temp_c",0),task=metrics.get("task","vision"))
    sampling=sampling_plan(duration_s=metrics.get("duration_s",0),motion_score=metrics.get("motion_score",.5),
                           scene_changes=metrics.get("scene_changes",0),max_frames=metrics.get("max_frames",600))
    batch=batch_plan(task=metrics.get("task","vision"),frame_count=sampling["estimated_frames"],
                     cpu_percent=metrics.get("cpu_percent",0),gpu_percent=metrics.get("gpu_percent",0),
                     ram_percent=metrics.get("ram_percent",0),vram_percent=metrics.get("vram_percent",0),
                     gpu_temp_c=metrics.get("gpu_temp_c",0))
    return {"version":VERSION,"lane":lane,"sampling":sampling,"batch":batch,
            "ready":lane["lane"]!="pause"}
