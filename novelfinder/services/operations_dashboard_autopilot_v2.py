from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json, time
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.2-optimization-9-operations-dashboard-autopilot"

def module_card(*, name: str, status: str, progress: float=0,
                warnings: Iterable[str]|None=None, blockers: Iterable[str]|None=None,
                metrics: dict[str,Any]|None=None) -> dict[str,Any]:
    p=max(0.0,min(100.0,float(progress)))
    w=list(warnings or [])
    b=list(blockers or [])
    severity="blocked" if b else "warning" if w else "ok"
    return {"name":str(name),"status":str(status),"progress":round(p,1),
            "warnings":w,"blockers":b,"metrics":dict(metrics or {}),"severity":severity}

def system_overview(cards: Iterable[dict[str,Any]]) -> dict[str,Any]:
    rows=[dict(x) for x in cards]
    blocked=[x for x in rows if x.get("blockers")]
    warnings=[x for x in rows if x.get("warnings") and not x.get("blockers")]
    avg=sum(float(x.get("progress") or 0) for x in rows)/len(rows) if rows else 0
    return {
        "version":VERSION,
        "timestamp":time.time(),
        "modules":rows,
        "blocked_modules":[x.get("name") for x in blocked],
        "warning_modules":[x.get("name") for x in warnings],
        "average_progress":round(avg,1),
        "ready":not blocked,
    }

def recommendation_engine(snapshot: dict[str,Any]) -> list[dict[str,Any]]:
    rec=[]
    cpu=policy_dynamic_value('dyn_d86d0fe4177f7e064ee6dee1', float(snapshot.get("cpu_percent") or 0))
    gpu=policy_dynamic_value('dyn_8c2682434d6352ee111e34b6', float(snapshot.get("gpu_percent") or 0))
    ram=policy_dynamic_value('dyn_4e7020459f3a8074b2a97c78', float(snapshot.get("ram_percent") or 0))
    vram=policy_dynamic_value('dyn_eb5d41e3a9857b9f7ab40886', float(snapshot.get("vram_percent") or 0))
    gpu_temp=policy_dynamic_value('dyn_e31fcfea9c61d672c7d67280', float(snapshot.get("gpu_temp_c") or 0))
    queue=int(snapshot.get("queue_size") or 0)
    failed=int(snapshot.get("failed_jobs") or 0)
    paused=int(snapshot.get("paused_jobs") or 0)
    if cpu>=80:
        rec.append({"priority":100,"action":"reduce_cpu_workers","reason":"cpu_high"})
    elif cpu>=65 and gpu<70 and gpu_temp<76 and vram<82:
        rec.append({"priority":85,"action":"move_compatible_work_to_gpu","reason":"cpu_pressure_gpu_headroom"})
    if ram>=88:
        rec.append({"priority":100,"action":"reduce_batch_size","reason":"ram_high"})
    if gpu_temp>=80:
        rec.append({"priority":100,"action":"gpu_cooldown","reason":"gpu_hot"})
    if vram>=92:
        rec.append({"priority":95,"action":"reduce_gpu_batch","reason":"vram_high"})
    if failed>=3:
        rec.append({"priority":100,"action":"open_circuit_breaker","reason":"repeated_failures"})
    if paused>0:
        rec.append({"priority":70,"action":"resume_only_paused_units","reason":"paused_work_exists"})
    if queue>=20:
        rec.append({"priority":60,"action":"prioritize_queue_by_roi_and_dependency","reason":"queue_large"})
    if not rec:
        rec.append({"priority":10,"action":"keep_current_plan","reason":"system_balanced"})
    return sorted(rec,key=lambda x:int(x.get("priority") or 0),reverse=True)

def next_best_action(*, cards: Iterable[dict[str,Any]], snapshot: dict[str,Any]) -> dict[str,Any]:
    overview=system_overview(cards)
    recs=recommendation_engine(snapshot)
    if not overview["ready"]:
        return {"action":"resolve_blockers","blockers":overview["blocked_modules"],"recommendations":recs}
    if recs and recs[0]["action"]!="keep_current_plan":
        return {"action":recs[0]["action"],"blockers":[],"recommendations":recs}
    return {"action":"continue_pipeline","blockers":[],"recommendations":recs}

def checkpoint_health(checkpoints: Iterable[dict[str,Any]]) -> dict[str,Any]:
    rows=[dict(x) for x in checkpoints]
    valid=sum(1 for x in rows if x.get("valid") or x.get("status") in {"ok","done","complete"})
    invalid=len(rows)-valid
    return {"total":len(rows),"valid":valid,"invalid":invalid,"healthy":invalid==0}

def queue_health(items: Iterable[dict[str,Any]]) -> dict[str,Any]:
    rows=[dict(x) for x in items]
    states={}
    for x in rows:
        st=str(x.get("status") or "unknown").casefold()
        states[st]=states.get(st,0)+1
    return {"total":len(rows),"states":states,
            "stuck":states.get("stalled",0)+states.get("failed",0),
            "paused":states.get("paused",0)+states.get("resource_guard_pause",0)}

def quality_overview(gates: Iterable[dict[str,Any]]) -> dict[str,Any]:
    rows=[dict(x) for x in gates]
    passed=sum(1 for x in rows if x.get("passed") or x.get("approved"))
    return {"total":len(rows),"passed":passed,"failed":len(rows)-passed,
            "ready":passed==len(rows) if rows else True}

def economics_overview(projects: Iterable[dict[str,Any]]) -> dict[str,Any]:
    rows=[dict(x) for x in projects]
    revenue=sum(float(x.get("revenue_brl") or 0) for x in rows)
    cost=sum(float(x.get("cost_brl") or 0) for x in rows)
    profit=revenue-cost
    return {"projects":len(rows),"revenue_brl":round(revenue,2),"cost_brl":round(cost,2),
            "profit_brl":round(profit,2),"margin_percent":round((profit/revenue*100) if revenue else 0,2)}

def save_dashboard(path: str|Path, data: dict[str,Any]) -> Path:
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(p)
    return p
