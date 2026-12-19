from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json, math, time
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.2-optimization-22-safe-auto-tuning"

BOUNDS = {
    "workers": (1, 8),
    "batch_size": (1, 32),
    "ffmpeg_threads": (1, 8),
    "chunk_seconds": (30, 900),
}

def clamp(name: str, value: float | int) -> int:
    lo, hi = BOUNDS[name]
    return max(lo, min(hi, int(round(float(value)))))

def telemetry_health(snapshot: dict[str, Any]) -> dict[str, Any]:
    cpu=policy_dynamic_value('dyn_4f7710383e6e66b5a6b68fc6', float(snapshot.get("cpu_percent") or 0))
    gpu=policy_dynamic_value('dyn_c7da3721089a947ad9372c63', float(snapshot.get("gpu_percent") or 0))
    ram=policy_dynamic_value('dyn_28614eaf66a75f618eb7f2fd', float(snapshot.get("ram_percent") or 0))
    vram=policy_dynamic_value('dyn_8f3b6ca121b6d25056eb7fc8', float(snapshot.get("vram_percent") or 0))
    temp=float(snapshot.get("gpu_temp_c") or 0)
    errors=int(snapshot.get("errors") or snapshot.get("failed_jobs") or 0)
    blockers=[]
    warnings=[]
    if cpu >= 90.0: blockers.append("cpu_critical")
    if ram >= 90.0: blockers.append("ram_critical")
    if temp >= 82: blockers.append("gpu_temperature_critical")
    if vram >= 95.0: blockers.append("vram_critical")
    if errors >= 3: blockers.append("error_burst")
    if 75 <= cpu < 90: warnings.append("cpu_high")
    if 78 <= temp < 82: warnings.append("gpu_hot")
    return {"safe": not blockers, "blockers": blockers, "warnings": warnings,
            "metrics":{"cpu":cpu,"gpu":gpu,"ram":ram,"vram":vram,"gpu_temp_c":temp,"errors":errors}}

def propose_worker_change(current: int, snapshot: dict[str, Any]) -> dict[str, Any]:
    h=telemetry_health(snapshot);cur=clamp("workers",current)
    m=h["metrics"]
    if not h["safe"]:
        return {"parameter":"workers","from":cur,"to":1,"reason":"safety_brake"}
    if m["cpu"] <= 45 and m["ram"] <= 65 and m["errors"] == 0:
        return {"parameter":"workers","from":cur,"to":clamp("workers",cur+1),"reason":"idle_headroom"}
    if m["cpu"] >= 75 or m["ram"] >= 82:
        return {"parameter":"workers","from":cur,"to":clamp("workers",cur-1),"reason":"resource_pressure"}
    return {"parameter":"workers","from":cur,"to":cur,"reason":"hold"}

def propose_batch_change(current: int, snapshot: dict[str, Any]) -> dict[str, Any]:
    h=telemetry_health(snapshot);cur=clamp("batch_size",current);m=h["metrics"]
    if not h["safe"]:
        return {"parameter":"batch_size","from":cur,"to":1,"reason":"safety_brake"}
    if m["ram"] <= 65 and m["vram"] <= 65 and m["cpu"] <= 55 and m["gpu"] <= 65:
        target=clamp("batch_size",cur+2)
        return {"parameter":"batch_size","from":cur,"to":target,"reason":"memory_headroom"}
    if m["ram"] >= 80 or m["vram"] >= 85:
        target=clamp("batch_size",max(1,cur-2))
        return {"parameter":"batch_size","from":cur,"to":target,"reason":"memory_pressure"}
    return {"parameter":"batch_size","from":cur,"to":cur,"reason":"hold"}

def propose_ffmpeg_threads(current: int, snapshot: dict[str, Any]) -> dict[str, Any]:
    h=telemetry_health(snapshot);cur=clamp("ffmpeg_threads",current);m=h["metrics"]
    if not h["safe"]:
        return {"parameter":"ffmpeg_threads","from":cur,"to":1,"reason":"safety_brake"}
    if m["cpu"] >= 75:
        return {"parameter":"ffmpeg_threads","from":cur,"to":clamp("ffmpeg_threads",cur-1),"reason":"cpu_pressure"}
    if m["cpu"] <= 40 and m["ram"] <= 65:
        return {"parameter":"ffmpeg_threads","from":cur,"to":clamp("ffmpeg_threads",cur+1),"reason":"cpu_headroom"}
    return {"parameter":"ffmpeg_threads","from":cur,"to":cur,"reason":"hold"}

def propose_chunk_seconds(current: int, snapshot: dict[str, Any]) -> dict[str, Any]:
    h=telemetry_health(snapshot);cur=clamp("chunk_seconds",current);m=h["metrics"]
    free_disk=float(snapshot.get("free_disk_gb") or 0)
    if not h["safe"] or free_disk < 5:
        return {"parameter":"chunk_seconds","from":cur,"to":clamp("chunk_seconds",max(30,cur//2)),"reason":"safety_or_disk_pressure"}
    if m["ram"] <= 65 and free_disk >= 20:
        return {"parameter":"chunk_seconds","from":cur,"to":clamp("chunk_seconds",cur+60),"reason":"headroom"}
    if m["ram"] >= 80 or free_disk < 10:
        return {"parameter":"chunk_seconds","from":cur,"to":clamp("chunk_seconds",max(30,cur-60)),"reason":"pressure"}
    return {"parameter":"chunk_seconds","from":cur,"to":cur,"reason":"hold"}

def lane_proposal(snapshot: dict[str, Any], *, gpu_capable: bool=False) -> dict[str, Any]:
    h=telemetry_health(snapshot);m=h["metrics"]
    if not h["safe"]:
        return {"parameter":"lane","to":"pause","reason":"safety_brake"}
    if gpu_capable and m["cpu"] >= 65 and m["gpu"] < 70 and m["gpu_temp_c"] < 76 and m["vram"] < 82:
        return {"parameter":"lane","to":"gpu","reason":"cpu_pressure_gpu_headroom"}
    if m["cpu"] < 70:
        return {"parameter":"lane","to":"cpu","reason":"cpu_available"}
    return {"parameter":"lane","to":"hold","reason":"no_safe_advantage"}

def tuning_plan(settings: dict[str, Any], snapshot: dict[str, Any], *,
                gpu_capable: bool=False) -> dict[str, Any]:
    proposals=[
        propose_worker_change(settings.get("workers",1),snapshot),
        propose_batch_change(settings.get("batch_size",4),snapshot),
        propose_ffmpeg_threads(settings.get("ffmpeg_threads",2),snapshot),
        propose_chunk_seconds(settings.get("chunk_seconds",300),snapshot),
        lane_proposal(snapshot,gpu_capable=gpu_capable),
    ]
    changed=[x for x in proposals if x.get("to") != x.get("from") and x.get("to") not in {"hold"}]
    return {"version":VERSION,"safe":telemetry_health(snapshot)["safe"],
            "proposals":proposals,"changed":changed,
            "max_changes_per_cycle":2}

def bounded_canary(plan: dict[str, Any], *, max_changes: int=2) -> dict[str, Any]:
    changes=list(plan.get("changed") or [])[:max(0,int(max_changes))]
    return {"enabled":bool(changes),"changes":changes,"count":len(changes),
            "scope_percent":10 if changes else 0}

def compare_canary(*, baseline: dict[str, Any], canary: dict[str, Any],
                   max_slowdown_percent: float=5.0,
                   max_error_rate_increase: float=0.01) -> dict[str, Any]:
    base_p95=float(baseline.get("p95_s") or 0)
    can_p95=float(canary.get("p95_s") or 0)
    base_err=float(baseline.get("error_rate") or 0)
    can_err=float(canary.get("error_rate") or 0)
    slowdown=((can_p95-base_p95)/base_p95*100.0) if base_p95>0 else 0.0
    err_increase=can_err-base_err
    regress=slowdown>float(max_slowdown_percent) or err_increase>float(max_error_rate_increase)
    return {"promote":not regress,"rollback":regress,
            "slowdown_percent":round(slowdown,2),
            "error_rate_increase":round(err_increase,4)}

def thermal_rollback(*, gpu_temp_c: float, cpu_percent: float,
                     ram_percent: float, vram_percent: float) -> dict[str, Any]:
    reasons=[]
    if float(gpu_temp_c)>=80:reasons.append("gpu_hot")
    if float(cpu_percent)>=90:reasons.append("cpu_critical")
    if float(ram_percent)>=92:reasons.append("ram_critical")
    if float(vram_percent)>=95:reasons.append("vram_critical")
    return {"rollback":bool(reasons),"reasons":reasons}

def feedback_decision(*, canary_result: dict[str, Any],
                      thermal_result: dict[str, Any]) -> dict[str, Any]:
    if thermal_result.get("rollback"):
        return {"action":"rollback","reason":"thermal_or_resource_limit"}
    if canary_result.get("rollback"):
        return {"action":"rollback","reason":"performance_regression"}
    if canary_result.get("promote"):
        return {"action":"promote_gradually","reason":"canary_improved_or_stable"}
    return {"action":"hold","reason":"insufficient_evidence"}

def next_cycle_settings(settings: dict[str, Any], canary: dict[str, Any],
                        decision: dict[str, Any]) -> dict[str, Any]:
    out=dict(settings)
    if decision.get("action")!="promote_gradually":
        return out
    for change in canary.get("changes") or []:
        name=change.get("parameter")
        if name in {"workers","batch_size","ffmpeg_threads","chunk_seconds"}:
            out[name]=change.get("to")
        elif name=="lane":
            out["lane"]=change.get("to")
    return out

def save_report(path: str | Path, data: dict[str, Any]) -> Path:
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    payload=dict(data);payload["version"]=VERSION;payload["timestamp"]=time.time()
    tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(p)
    return p
