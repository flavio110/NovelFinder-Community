from __future__ import annotations
from novelfinder.core.config import derive_project_root

import argparse
import json
import math
import os
import statistics
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from unit_dimension_verifier_r242 import dimensional_compatibility_local

VERSION = "LCF-R2.4.2-math-physics-verifier-reconciliation"
EXPECTED = {
    "newton_force": (12.0, "newton"),
    "kinetic_energy": (100.0, "joule"),
    "ohms_law": (3.0, "ampere"),
}
DEFAULT_WEIGHTS = {
    "quality":0.60,"reliability":0.25,"format_compliance":0.05,"confidence":0.10,
    "latency":0.30,"ram":0.25,"vram":0.25,"energy":0.20,"cost_lambda":0.35,
}


def sf(v: Any, default: float = 0.0) -> float:
    try:
        x=float(v); return x if math.isfinite(x) else default
    except Exception: return default

def clamp(v: float, lo=0.0, hi=1.0): return max(lo,min(hi,float(v)))

def beta_stats(s:int,f:int):
    a=1.0+max(0,s); b=1.0+max(0,f); mean=a/(a+b); var=(a*b)/(((a+b)**2)*(a+b+1.0))
    return mean, math.sqrt(max(0.0,var))

def norm(vals:list[float], v:float):
    vals=[float(x) for x in vals if math.isfinite(float(x)) and float(x)>=0]
    if not vals:return 0.0
    lo,hi=min(vals),max(vals)
    return 0.0 if abs(hi-lo)<1e-12 else clamp((v-lo)/(hi-lo))

def atomic(path:Path,obj:Any):
    path.parent.mkdir(parents=True,exist_ok=True); t=path.with_suffix(path.suffix+'.tmp'); t.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8'); os.replace(t,path)

def load(path:Path, default:Any):
    try:return json.loads(path.read_text(encoding='utf-8'))
    except Exception:return default


def reconcile_trial(t:dict[str,Any], pass_quality:float=0.75)->dict[str,Any]:
    r=deepcopy(t)
    r["r242_original_status"]=t.get("status"); r["r242_original_quality"]=t.get("quality")
    if t.get("role")!="math_physics":
        r["r242_reconciliation"]="UNCHANGED_NON_MATH_ROLE"; return r
    cid=str(t.get("case_id") or "")
    if cid not in EXPECTED:
        r["r242_reconciliation"]="UNCHANGED_NON_UNIT_CASE"; return r
    expected_value, expected_unit=EXPECTED[cid]
    d=t.get("knowledge_details") if isinstance(t.get("knowledge_details"),dict) else {}
    value=sf(d.get("parsed_value"), float('nan')); unit=str(d.get("parsed_unit") or "")
    numeric=math.isfinite(value) and abs(value-expected_value)<=1e-6
    dim=dimensional_compatibility_local(unit,expected_unit)
    fmt=sf(t.get("format_compliance"),0.0)
    if not dim.known:
        r["status"]="INCONCLUSIVE_UNIT_VERIFIER"; r["conclusive"]=False; r["quality"]=None
        r["knowledge_details"]={**d,"numeric_ok":bool(numeric),"dimensional_ok":None,"r242_unit_method":dim.method,"r242_unit_note":dim.note}
        r["r242_reconciliation"]="UNIT_VERIFIER_UNAVAILABLE_NOT_FAILURE"; return r
    knowledge=0.70*(1.0 if numeric else 0.0)+0.30*(1.0 if dim.compatible else 0.0)
    quality=clamp(0.90*knowledge+0.10*fmt)
    r["quality"]=round(quality,6); r["conclusive"]=True; r["status"]="PASS" if quality>=pass_quality else "FAIL"
    r["knowledge_details"]={**d,"numeric_ok":bool(numeric),"dimensional_ok":bool(dim.compatible),"r242_unit_method":dim.method,"r242_expected_unit":expected_unit,"r242_left_dimension":dim.left_dimension,"r242_right_dimension":dim.right_dimension}
    r["r242_reconciliation"]="REVALIDATED_FROM_PERSISTED_PARSED_EVIDENCE"
    return r


def aggregate(role:str, model:str, trials:list[dict[str,Any]], cfg:dict[str,Any])->dict[str,Any]:
    con=[t for t in trials if t.get('conclusive')]
    passq=sf(cfg.get('pass_quality'),0.75)
    suc=sum(1 for t in con if sf(t.get('quality'))>=passq); fail=len(con)-suc
    mean,std=beta_stats(suc,fail)
    q=statistics.mean([sf(t.get('quality')) for t in con]) if con else 0.0
    fmt=statistics.mean([sf(t.get('format_compliance')) for t in con]) if con else 0.0
    eligible=len(con)>=int(cfg.get('minimum_conclusive_trials',3)) and q>=sf(cfg.get('minimum_quality'),0.70) and mean>=sf(cfg.get('minimum_reliability'),0.60)
    return {"role":role,"model":model,"trial_count":len(trials),"conclusive_trials":len(con),"inconclusive_trials":len(trials)-len(con),"successes":suc,"failures":fail,"quality":round(q,6),"format_compliance":round(fmt,6),"reliability":round(mean,6),"reliability_std":round(std,6),"elapsed_seconds":round(sum(sf(t.get('elapsed_seconds')) for t in trials),6),"ram_peak_mb":round(max([sf(t.get('ram_peak_mb')) for t in trials] or [0]),3),"vram_peak_mb":round(max([sf(t.get('vram_peak_mb')) for t in trials] or [0]),3),"energy_joules":round(sum(sf(t.get('energy_joules')) for t in trials),3),"eligible":bool(eligible),"evidence_status":"SUFFICIENT" if eligible else "INSUFFICIENT"}

def apply_utility(group:list[dict[str,Any]], weights:dict[str,Any]):
    ev=[sf(r.get('elapsed_seconds')) for r in group]; ra=[sf(r.get('ram_peak_mb')) for r in group]; vr=[sf(r.get('vram_peak_mb')) for r in group]; en=[sf(r.get('energy_joules')) for r in group]
    for r in group:
        conf=clamp(1.0-sf(r.get('reliability_std'),0.288675)/0.288675)
        benefit=sf(weights.get('quality'),.60)*sf(r.get('quality'))+sf(weights.get('reliability'),.25)*sf(r.get('reliability'))+sf(weights.get('format_compliance'),.05)*sf(r.get('format_compliance'))+sf(weights.get('confidence'),.10)*conf
        costs={"latency":norm(ev,sf(r.get('elapsed_seconds'))),"ram":norm(ra,sf(r.get('ram_peak_mb'))),"vram":norm(vr,sf(r.get('vram_peak_mb'))),"energy":norm(en,sf(r.get('energy_joules')))}
        cost=sf(weights.get('latency'),.30)*costs['latency']+sf(weights.get('ram'),.25)*costs['ram']+sf(weights.get('vram'),.25)*costs['vram']+sf(weights.get('energy'),.20)*costs['energy']
        u=benefit-sf(weights.get('cost_lambda'),.35)*cost
        r['utility']=round(u,6) if r.get('eligible') else None; r['utility_components']={"benefit":round(benefit,6),"cost":round(cost,6),**{k:round(v,6) for k,v in costs.items()}}
    # Pareto only among eligible records.
    elig=[r for r in group if r.get('eligible')]; front=set()
    for a in elig:
        dom=False
        for b in elig:
            if a is b:continue
            be=(sf(b['quality'])>=sf(a['quality']) and sf(b['reliability'])>=sf(a['reliability']) and sf(b['elapsed_seconds'])<=sf(a['elapsed_seconds']) and sf(b['ram_peak_mb'])<=sf(a['ram_peak_mb']) and sf(b['vram_peak_mb'])<=sf(a['vram_peak_mb']) and sf(b['energy_joules'])<=sf(a['energy_joules']))
            st=(sf(b['quality'])>sf(a['quality']) or sf(b['reliability'])>sf(a['reliability']) or sf(b['elapsed_seconds'])<sf(a['elapsed_seconds']) or sf(b['ram_peak_mb'])<sf(a['ram_peak_mb']) or sf(b['vram_peak_mb'])<sf(a['vram_peak_mb']) or sf(b['energy_joules'])<sf(a['energy_joules']))
            if be and st:dom=True;break
        if not dom:front.add(str(a['model']))
    for r in group:r['pareto_frontier']=str(r['model']) in front


def reconcile(calibration:dict[str,Any], cfg:dict[str,Any])->dict[str,Any]:
    passq=sf(cfg.get('pass_quality'),0.75)
    trials=[reconcile_trial(t,passq) for t in calibration.get('trials',[]) if isinstance(t,dict)]
    keys=[]
    for t in trials:
        k=(str(t.get('role')),str(t.get('model')))
        if k not in keys:keys.append(k)
    ag=[]
    for role,model in keys:
        xs=[t for t in trials if str(t.get('role'))==role and str(t.get('model'))==model]
        ag.append(aggregate(role,model,xs,cfg))
    weights=dict(DEFAULT_WEIGHTS); weights.update(cfg.get('utility_weights') or {})
    winners={}
    for role in sorted(set(r['role'] for r in ag)):
        group=[r for r in ag if r['role']==role]; apply_utility(group,weights)
        eligible=[r for r in group if r.get('eligible') and r.get('utility') is not None]
        eligible.sort(key=lambda r:(-sf(r.get('utility')),-sf(r.get('quality')),sf(r.get('elapsed_seconds'),1e18)))
        winners[role]=({k:eligible[0].get(k) for k in ('model','quality','reliability','utility','pareto_frontier','conclusive_trials','elapsed_seconds','ram_peak_mb','vram_peak_mb','energy_joules')} if eligible else None)
    return {"version":VERSION,"created_at":datetime.now(timezone.utc).isoformat(),"status":"PASS","source_calibration_created_at":calibration.get('created_at'),"source_calibration_version":calibration.get('version'),"inference_executed":False,"raw_reasoning_required":False,"raw_response_required":False,"reconciliation_basis":"persisted parsed numeric/unit evidence + deterministic SI dimension vectors","trials":trials,"aggregates":ag,"winners":winners,"authority_candidate_status":"CANDIDATE_AVAILABLE" if any(v is not None for v in winners.values()) else "EVIDENCE_INSUFFICIENT"}

def main(argv=None):
    ap=argparse.ArgumentParser(); ap.add_argument('--root',default=str(derive_project_root())); ap.add_argument('--calibration'); args=ap.parse_args(argv)
    root=Path(args.root); cal=Path(args.calibration) if args.calibration else root/'data'/'diagnostics'/'math_physics_cognitive_authority_r24'/'calibration_latest.json'
    if not cal.exists(): raise SystemExit('R242_RECONCILIATION=NO_SOURCE_CALIBRATION')
    cfg=load(root/'data'/'settings'/'math_physics_cognitive_authority_r24.json',{})
    out=reconcile(load(cal,{}),cfg)
    diag=root/'data'/'diagnostics'/'math_physics_cognitive_authority_r242'; state=root/'data'/'runtime'/'math_physics_cognitive_authority_r242'
    report=diag/'reconciliation_latest.json'; auth=state/'authority_candidate_reconciled_latest.json'; atomic(report,out); atomic(auth,{"version":VERSION,"created_at":out['created_at'],"winners":out['winners'],"status":out['authority_candidate_status'],"source_report":str(report)})
    print('R242_RECONCILIATION=PASS'); print('INFERENCE_EXECUTED=NO')
    for r in out['aggregates']:
        print(f"R242_ROLE={r['role']} MODEL={r['model']} SUCCESSES={r['successes']} QUALITY={r['quality']} RELIABILITY={r['reliability']} ELIGIBLE={'YES' if r['eligible'] else 'NO'} UTILITY={r.get('utility')}")
    print('MATH_PHYSICS_CANDIDATE=' + str((out['winners'].get('math_physics') or {}).get('model') or 'NONE'))
    print('LIGHT_ROUTER_CANDIDATE=' + str((out['winners'].get('light_router') or {}).get('model') or 'NONE'))
    print('REPORT='+str(report)); print('AUTHORITY='+str(auth)); return 0

if __name__=='__main__': raise SystemExit(main())
