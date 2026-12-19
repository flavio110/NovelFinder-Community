from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from typing import Any
VERSION="1.2-optimization-4-audio-render"

def ffmpeg_thread_plan(*,cpu_percent:float,ram_percent:float,logical_cpus:int=1,current_threads:int=0)->dict[str,Any]:
 cpu=policy_dynamic_value('dyn_83ccd0c51b069dc0ad9cb21f', float(cpu_percent));ram=policy_dynamic_value('dyn_8ec0f9b0df09bb1c3a8fa66f', float(ram_percent));cores=max(1,int(logical_cpus))
 if cpu>=90.0 or ram>=90.0: threads=1; action="emergency_brake"
 elif cpu>=75.0 or ram>=82.0: threads=max(1,min(2,cores//4)); action="reduce"
 elif cpu<=45.0 and ram<=65.0: threads=max(1,min(4,cores//2)); action="use_idle_capacity"
 else: threads=max(1,min(3,cores//3)); action="balanced"
 return {"threads":threads,"action":action}

def encoder_plan(*,gpu_available:bool,gpu_percent:float,gpu_temp_c:float,vram_percent:float,cpu_percent:float)->dict[str,Any]:
 gpu=policy_dynamic_value('dyn_d5f7d988a4eace214a1848b9', float(gpu_percent));temp=float(gpu_temp_c);vram=policy_dynamic_value('dyn_9fbeaaea98efc3ea4cb39bc2', float(vram_percent));cpu=policy_dynamic_value('dyn_0a640bc561302857235672f0', float(cpu_percent))
 if gpu_available and temp<76 and vram<82.0 and gpu<70.0:
  return {"encoder":"hardware","action":"prefer_gpu_encoder","safe":True}
 if cpu>=90.0:
  return {"encoder":"software","action":"pause_or_low_threads","safe":False}
 return {"encoder":"software","action":"cpu_encoder_limited","safe":True}

def chunk_plan(*,duration_s:float,ram_percent:float,free_disk_gb:float,base_chunk_s:int=300)->dict[str,Any]:
 dur=max(0,float(duration_s));ram=policy_dynamic_value('dyn_cfa8e9eec1a05172573efddd', float(ram_percent));disk=float(free_disk_gb);base=max(30,int(base_chunk_s))
 if ram>=90.0 or disk<5: chunk=max(30,base//3);action="small_chunks"
 elif ram>=80.0 or disk<12: chunk=max(60,base//2);action="reduced_chunks"
 else: chunk=base;action="normal"
 count=max(1,int((dur+chunk-1)//chunk)) if dur else 1
 return {"chunk_seconds":chunk,"estimated_chunks":count,"action":action}

def audio_timeline_guard(*,actual_s:float,expected_s:float,tolerance_s:float=0.25)->dict[str,Any]:
 a=max(0,float(actual_s));e=max(0,float(expected_s));delta=a-e
 ok=abs(delta)<=max(float(tolerance_s),e*.002)
 return {"ok":ok,"delta_seconds":round(delta,3),
         "action":"accept" if ok else ("pad_or_rebuild_tail" if delta<0 else "trim_or_retime")}

def render_checkpoint(*,completed_chunks:list[int],total_chunks:int)->dict[str,Any]:
 total=max(0,int(total_chunks));done=sorted({int(x) for x in completed_chunks if 0<=int(x)<total})
 pending=[x for x in range(total) if x not in done]
 return {"completed":done,"pending":pending,"resume_from":pending[0] if pending else None,"complete":not pending}

def disk_guard(*,free_gb:float,estimated_output_gb:float,reserve_gb:float=5)->dict[str,Any]:
 free=max(0,float(free_gb));need=max(0,float(estimated_output_gb))+max(0,float(reserve_gb))
 return {"ok":free>=need,"free_gb":free,"required_gb":round(need,2),
         "action":"continue" if free>=need else "stop_before_render"}

def optimization_plan(metrics:dict[str,Any])->dict[str,Any]:
 threads=ffmpeg_thread_plan(cpu_percent=metrics.get("cpu_percent",0),ram_percent=metrics.get("ram_percent",0),
                            logical_cpus=metrics.get("logical_cpus",8))
 encoder=encoder_plan(gpu_available=bool(metrics.get("gpu_available",False)),gpu_percent=metrics.get("gpu_percent",0),
                      gpu_temp_c=metrics.get("gpu_temp_c",0),vram_percent=metrics.get("vram_percent",0),
                      cpu_percent=metrics.get("cpu_percent",0))
 chunks=chunk_plan(duration_s=metrics.get("duration_s",0),ram_percent=metrics.get("ram_percent",0),
                  free_disk_gb=metrics.get("free_disk_gb",0))
 disk=disk_guard(free_gb=metrics.get("free_disk_gb",0),estimated_output_gb=metrics.get("estimated_output_gb",0))
 return {"version":VERSION,"ffmpeg":threads,"encoder":encoder,"chunks":chunks,"disk":disk,
         "ready":disk["ok"] and encoder["safe"]}
