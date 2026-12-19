from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json, os, threading, time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from novelfinder.services.safe_io import atomic_write_json

VERSION="1.1-foundation-3-resource-budget"
ROOT=Path(__file__).resolve().parents[2]

@dataclass(frozen=True)
class BudgetPolicy:
    enabled: bool=policy_site_value('legacy.novelfinder.services.resource_budget_manager.enabled.L14', 'site_ec01c07a716d9c4bc342769d')
    reserve_cpu_percent: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.reserve_cpu_percent.L15', 'site_68704592a0eb4aa53756d182')
    normal_cpu_workers: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.normal_cpu_workers.L16', 'site_5a78416a739c246a8b7a431f')
    pressure_cpu_workers: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.pressure_cpu_workers.L17', 'site_30daea2f95ea50875697afd9')
    normal_network_workers: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.normal_network_workers.L18', 'site_6b437e7fa11fdbea2a322582')
    pressure_network_workers: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.pressure_network_workers.L19', 'site_c26c179fcfc79b1d7efcd134')
    gpu_workers: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.gpu_workers.L20', 'site_b9efb775a069a2c89ca60b4e')
    ffmpeg_workers: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.ffmpeg_workers.L21', 'site_c342a6e1d0d534ed7328f918')
    reserve_ram_mb: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.reserve_ram_mb.L22', 'site_88162e74b05014ff47270b76')
    emergency_ram_mb: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.emergency_ram_mb.L23', 'site_f0e1f3dce58d9dde377787a7')
    reserve_vram_mb: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.reserve_vram_mb.L24', 'site_113c805f2b7e2ffcceb33088')
    gpu_soft_c: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.gpu_soft_c.L25', 'site_2c9a6f17d54ea31cc3911a7d')
    gpu_hard_c: int=policy_site_value('legacy.novelfinder.services.resource_budget_manager.gpu_hard_c.L26', 'site_bdd9a3929c3cee11c8bc32c2')
    recovery_level_blocks_heavy: bool=True

def _root(root=None)->Path:
    return Path(root).resolve() if root else ROOT

def policy_path(root=None)->Path:
    return _root(root)/"data/settings/resource_budget_v2.json"

_POLICY_CACHE: "tuple[float, BudgetPolicy] | None" = None
_POLICY_LOCK = threading.Lock()

def load_policy(root=None)->BudgetPolicy:
    global _POLICY_CACHE
    _now = time.monotonic()
    with _POLICY_LOCK:
        if _POLICY_CACHE is not None and _now - _POLICY_CACHE[0] < 5.0:
            return _POLICY_CACHE[1]
    p=BudgetPolicy(); path=policy_path(root)
    if not path.is_file():
        with _POLICY_LOCK: _POLICY_CACHE = (time.monotonic(), p)
        return p
    try:
        raw=json.loads(path.read_text(encoding="utf-8"))
        base=asdict(p); base.update({k:v for k,v in raw.items() if k in base})
        result = BudgetPolicy(**base)
    except Exception:
        result = p
    with _POLICY_LOCK:
        _POLICY_CACHE = (time.monotonic(), result)
    return result

def save_policy(root=None,**changes)->BudgetPolicy:
    base=asdict(load_policy(root)); base.update(changes)
    path=policy_path(root)
    atomic_write_json(path,base,indent=2,attempts=12)
    return load_policy(root)

def _state(root=None)->dict[str,Any]:
    try:
        from novelfinder.services.system_safety_supervisor import current_state
        return dict(current_state(root))
    except Exception as exc:
        return {"level":"supervisor_error","error":str(exc),"gpu":{"available":False}}

def _route(resource:str,cpu_pressure:bool)->dict[str,Any]:
    try:
        from novelfinder.services.adaptive_compute_router import choose_resource
        return dict(choose_resource(resource,cpu_pressure=cpu_pressure))
    except Exception:
        key=str(resource or "cpu").casefold()
        return {"requested":key,"selected":key,"offloaded":False,"reason":"router indisponivel"}

def snapshot(root=None)->dict[str,Any]:
    state=_state(root); p=load_policy(root); gpu=policy_dynamic_value('dyn_6e61d496c75408f6909b9f84', dict(state.get("gpu") or {}))
    total=float(gpu.get("memory_total_mb") or 0)
    used=float(gpu.get("memory_used_mb") or 0)
    free=max(0.0,total-used) if total else 0.0
    system_cpu=policy_dynamic_value('dyn_fd55dde5f6db39ecfbb14e89', float(state.get("system_cpu_percent") or 0))
    cpu_pressure=policy_dynamic_value('dyn_7eb551fda36f22d09dca3b44', system_cpu >= (100-int(p.reserve_cpu_percent)))
    return {
        "version":VERSION,
        "timestamp":time.time(),
        "level":str(state.get("level") or "unknown"),
        "system_cpu_percent":system_cpu,
        "novelfinder_cpu_percent":float(state.get("novelfinder_cpu_percent") or 0),
        "ram_available_mb":int(state.get("ram_available_mb") or 0),
        "disk_free_gb":state.get("disk_free_gb"),
        "gpu":gpu,
        "vram_free_mb":round(free,2),
        "cpu_pressure":cpu_pressure,
        "policy":asdict(p),
    }

def budget(resource:str,requested:int=1,root=None)->dict[str,Any]:
    p=load_policy(root); snap=snapshot(root)
    key=str(resource or "cpu").casefold(); requested=max(1,int(requested or 1))
    level=snap["level"]; pressure=level in {"pressure","recovery","emergency"} or snap["cpu_pressure"]
    route=_route(key,pressure)
    selected=str(route.get("selected") or key).casefold()
    reasons=[]; allowed=policy_site_value('legacy.novelfinder.services.resource_budget_manager.allowed.L93', 'site_9165ac89e23f6e2f9691ea0d')

    ram=int(snap.get("ram_available_mb") or 0)
    gpu=policy_dynamic_value('dyn_97c59a1356c103c0654b2b45', dict(snap.get("gpu") or {}))
    gtemp=float(gpu.get("temp_c") or 0)
    vram=policy_dynamic_value('dyn_04371e8fe97f5ef9650447a4', float(snap.get("vram_free_mb") or 0))

    if level=="emergency":
        allowed=policy_site_value('legacy.novelfinder.services.resource_budget_manager.allowed.L101', 'site_78ce4695c76a74bf2165a588'); reasons.append("supervisor em emergencia")
    if ram and ram < policy_dynamic_value('dyn_ac9fedfa46359b258845cc2b', p.emergency_ram_mb):
        allowed=policy_site_value('legacy.novelfinder.services.resource_budget_manager.allowed.L103', 'site_b6bb5245ab8a000300324946'); reasons.append(f"RAM critica {ram} MB")

    heavy_gpu=policy_dynamic_value('dyn_221e8ff888bcf1902d8488e1', selected in {"gpu","cuda","vision","whisper","diarization","kokoro","chatterbox","xtts","neural"})
    heavy_cpu=policy_dynamic_value('dyn_73e564fcbaff42907362401c', selected in {"cpu","piper","rhvoice","sapi","analysis","translation","research","scene"})
    network=policy_dynamic_value('dyn_352df30e489a4f7911226fbd', selected in {"network","edge","youtube","upload","download","remote"})
    ffmpeg=selected in {"ffmpeg","mux","encode","video"}

    if heavy_gpu:
        workers=policy_site_value('legacy.novelfinder.services.resource_budget_manager.workers.L111', 'site_47061355547e7ca140be7c89')
        if not gpu.get("available"):
            allowed=policy_site_value('legacy.novelfinder.services.resource_budget_manager.allowed.L113', 'site_0c2dd422cb1a055c7c05a02c'); reasons.append("GPU indisponivel")
        if gtemp and gtemp >= p.gpu_hard_c:
            allowed=policy_site_value('legacy.novelfinder.services.resource_budget_manager.allowed.L115', 'site_6827dcafb0f2b20c8ea050b3'); reasons.append(f"GPU quente {gtemp:.0f} C")
        if vram and vram < policy_dynamic_value('dyn_6261052f335de6b73856e7a6', p.reserve_vram_mb):
            allowed=policy_site_value('legacy.novelfinder.services.resource_budget_manager.allowed.L117', 'site_77a0b9bcb828fb310ee9428d'); reasons.append(f"VRAM livre {vram:.0f} MB")
    elif ffmpeg:
        workers=policy_site_value('legacy.novelfinder.services.resource_budget_manager.workers.L119', 'site_3f1587c53ac16d5528476cc2')
    elif network:
        workers=policy_dynamic_value('dyn_b81f1831b11de34e42c1e6b8', p.pressure_network_workers if pressure else p.normal_network_workers)
        # CPU-only pressure does not stop network.
        if ram and ram < policy_dynamic_value('dyn_1ae7cd7f833bff1070aeb7be', p.reserve_ram_mb):
            workers=policy_site_value('legacy.novelfinder.services.resource_budget_manager.workers.L124', 'site_2722c141839c66612dee4d6f')
    else:
        workers=policy_dynamic_value('dyn_7a47d6b6590c28521a927a87', p.pressure_cpu_workers if pressure else p.normal_cpu_workers)

    if level=="recovery" and p.recovery_level_blocks_heavy and (heavy_cpu or heavy_gpu or ffmpeg):
        workers=policy_site_value('legacy.novelfinder.services.resource_budget_manager.workers.L129', 'site_c8b1b51cb3a9c1285724ce78')
    workers=policy_dynamic_value('dyn_24578e999e4342e70d367cb2', max(1,min(requested,int(workers))))

    if not p.enabled:
        allowed=policy_site_value('legacy.novelfinder.services.resource_budget_manager.allowed.L133', 'site_acd93826f14d5b5f768a19c9'); reasons=["budget v2 desativado"]

    return {
        "version":VERSION,
        "requested_resource":key,
        "selected_resource":selected,
        "route":route,
        "allowed":bool(allowed),
        "workers":workers,
        "pressure":bool(pressure),
        "reasons":reasons or ["dentro do orçamento"],
        "snapshot":snap,
    }

def worker_budget(resource:str,requested:int,root=None)->int:
    return int(budget(resource,requested,root)["workers"])

def admission_decision(resource:str,root=None)->tuple[bool,str]:
    b=budget(resource,1,root)
    return bool(b["allowed"]),"; ".join(b["reasons"])

def diagnostics(root=None)->dict[str,Any]:
    return {
        "version":VERSION,
        "snapshot":snapshot(root),
        "budgets":{
            k:budget(k,12,root) for k in ("cpu","network","edge","gpu","ffmpeg","translation","whisper")
        },
    }

def write_diagnostics(root=None)->Path:
    r=_root(root); out=r/"diagnostics/resource_budget_v2.json"
    atomic_write_json(out,diagnostics(r),indent=2,attempts=12)
    return out
