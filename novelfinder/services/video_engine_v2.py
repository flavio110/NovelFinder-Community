from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import hashlib, json, os, shutil, subprocess, time
from pathlib import Path
from typing import Any

VERSION="1.1-foundation-8-video-engine-v2"

def ffmpeg_path()->str|None:
    found = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
    if found:
        return found
    try:
        import imageio_ffmpeg
        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        return bundled if Path(bundled).is_file() else None
    except Exception:
        return None

def ffprobe_path()->str|None:
    return shutil.which("ffprobe") or shutil.which("ffprobe.exe")

def nvenc_available()->bool:
    exe=ffmpeg_path()
    if not exe:return False
    try:
        p=subprocess.run([exe,"-hide_banner","-encoders"],capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=8)
        text=(p.stdout or "")+"\n"+(p.stderr or "")
        return "h264_nvenc" in text or "hevc_nvenc" in text
    except Exception:return False

def media_fingerprint(video_path:Path|str,audio_path:Path|str|None=None,extra:dict[str,Any]|None=None)->str:
    items=[]
    for raw in (video_path,audio_path):
        if not raw:continue
        p=Path(raw)
        stat=p.stat() if p.is_file() else None
        items.append({"path":str(p),"size":stat.st_size if stat else 0,"mtime_ns":stat.st_mtime_ns if stat else 0})
    payload={"items":items,"extra":extra or {}}
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def choose_encoder(*,cpu_pressure:bool=False,gpu_available:bool=False,gpu_temp_c:float=90.0,
                   gpu_util_percent:float=90.0,vram_free_mb:float=0.0)->dict[str,Any]:
    nvenc=nvenc_available()
    safe_gpu=bool(gpu_available and nvenc and (not gpu_temp_c or gpu_temp_c<78.0)
                  and (not gpu_util_percent or gpu_util_percent<85.0)
                  and (not vram_free_mb or vram_free_mb>=512.0))
    if cpu_pressure and safe_gpu:
        return {"encoder":"h264_nvenc","hardware":True,"reason":"CPU sob pressao e NVENC seguro"}
    return {"encoder":"libx264","hardware":False,
            "reason":"fallback CPU seguro" if not safe_gpu else "CPU sem pressao significativa"}

def render_checkpoint_path(output_path:Path|str)->Path:
    p=Path(output_path)
    return p.with_suffix(p.suffix+".render_checkpoint.json")

def load_checkpoint(output_path:Path|str)->dict[str,Any]:
    path=render_checkpoint_path(output_path)
    if not path.is_file():return {}
    try:
        data=json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data,dict) else {}
    except Exception:return {}

def save_checkpoint(output_path:Path|str,data:dict[str,Any])->Path:
    path=render_checkpoint_path(output_path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+".tmp")
    payload=dict(data);payload["version"]=VERSION;payload["updated_at"]=time.time()
    tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"));os.replace(tmp,path);return path

def reusable_render(output_path:Path|str,fingerprint:str)->bool:
    out=Path(output_path);cp=load_checkpoint(out)
    return bool(out.is_file() and out.stat().st_size>0 and cp.get("status")=="complete" and cp.get("fingerprint")==fingerprint)

def render_plan(*,video_path:Path|str,audio_path:Path|str,output_path:Path|str,
                cpu_pressure:bool=False,gpu_state:dict[str,Any]|None=None)->dict[str,Any]:
    gpu=policy_dynamic_value('dyn_2f18f12611d4b08b549fe611', gpu_state or {})
    fp=media_fingerprint(video_path,audio_path)
    reuse=reusable_render(output_path,fp)
    enc=choose_encoder(cpu_pressure=cpu_pressure,
        gpu_available=bool(gpu.get("available")),
        gpu_temp_c=float(gpu.get("temp_c") or 0),
        gpu_util_percent=float(gpu.get("util_percent") or 0),
        vram_free_mb=float(gpu.get("vram_free_mb") or gpu.get("memory_free_mb") or 0))
    return {"version":VERSION,"fingerprint":fp,"reuse":reuse,"encoder":enc,
            "video_path":str(video_path),"audio_path":str(audio_path),"output_path":str(output_path),
            "action":"reuse" if reuse else "render"}

def ffmpeg_mux_command(plan:dict[str,Any])->list[str]:
    exe=ffmpeg_path() or "ffmpeg"
    enc=str((plan.get("encoder") or {}).get("encoder") or "libx264")
    return [exe,"-y","-i",plan["video_path"],"-i",plan["audio_path"],
            "-map","0:v:0","-map","1:a:0","-c:v",enc,"-c:a","aac",
            "-movflags","+faststart","-shortest",plan["output_path"]]

def validate_output(path:Path|str,minimum_bytes:int=65536)->dict[str,Any]:
    p=Path(path)
    ok=bool(p.is_file() and p.stat().st_size>=int(minimum_bytes))
    return {"path":str(p),"ok":ok,"size":p.stat().st_size if p.is_file() else 0,
            "reason":"" if ok else "output_missing_or_too_small"}

def finalize_checkpoint(plan:dict[str,Any],success:bool,details:dict[str,Any]|None=None)->Path:
    data={"status":"complete" if success else "failed","fingerprint":plan["fingerprint"],
          "encoder":plan.get("encoder"),"details":details or {}}
    return save_checkpoint(plan["output_path"],data)

def recovery_decision(*,audio_ready:bool,video_ready:bool,render_ready:bool)->dict[str,Any]:
    if render_ready:return {"action":"reuse_final","redo":[]}
    redo=[]
    if not video_ready:redo.append("video_source")
    if not audio_ready:redo.append("audio_mix")
    if video_ready and audio_ready:redo.append("mux_render_only")
    return {"action":"repair","redo":redo}

def diagnostics(video_path:Path|str,audio_path:Path|str,output_path:Path|str,
                cpu_pressure:bool=False,gpu_state:dict[str,Any]|None=None)->dict[str,Any]:
    plan=render_plan(video_path=video_path,audio_path=audio_path,output_path=output_path,
                     cpu_pressure=cpu_pressure,gpu_state=gpu_state)
    return {"version":VERSION,"timestamp":time.time(),"nvenc_available":nvenc_available(),
            "plan":plan,"command":ffmpeg_mux_command(plan)}
