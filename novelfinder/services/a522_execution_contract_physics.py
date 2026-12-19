
from __future__ import annotations
import math,re

VERSION="A1.13.12.10.13A.5.2.2-contract-physics-1"

def parse_contract(cmdline:str)->dict:
    s=cmdline or ""
    out={}
    patterns={
      "kind":r'--a5-kind=(service|bounded_task|bounded_probe)\b',
      "deadline_seconds":r'--a5-deadline=(\d+(?:\.\d+)?)\b',
      "target":r'--a5-target=([A-Za-z0-9_./\\-]+\.py)\b',
      "test":r'--a5-test=([A-Za-z0-9_./\\-]+\.py)\b',
      "operation":r'--a5-operation=([A-Za-z0-9_.-]+)\b'
    }
    for k,p in patterns.items():
        m=re.search(p,s,re.I)
        if not m: continue
        v=m.group(1)
        if k=="deadline_seconds": v=float(v)
        if k in {"kind"}: v=v.upper()
        if k in {"target","test"}: v=v.replace("\\","/")
        out[k]=v
    return out

def contract_from_lineage(lineage:list[dict])->dict:
    merged={}
    # nearest process wins, but parent can supply missing contract fields
    for row in lineage:
        c=parse_contract(row.get("cmdline",""))
        for k,v in c.items():
            merged.setdefault(k,v)
    return merged

def deadline_hazard(age_seconds:float, deadline_seconds:float, gain:float=3.2)->float:
    """
    Physics-inspired bounded hazard after a declared deadline.
    Before deadline -> 0.
    After deadline -> asymptotically approaches 1:
      H = 1 - exp(-gain * overrun_ratio)
    """
    age=max(0.0,float(age_seconds))
    deadline=max(1e-6,float(deadline_seconds))
    if age <= deadline:
        return 0.0
    overrun=(age-deadline)/deadline
    return max(0.0,min(1.0,1.0-math.exp(-float(gain)*overrun)))

def contract_stall_probability(age_seconds:float, deadline_seconds:float,
                               cpu_percent:float, progress_alive:bool,
                               gain:float=3.2)->float:
    h=deadline_hazard(age_seconds,deadline_seconds,gain)
    idle=max(0.0,min(1.0,1.0-float(cpu_percent)/10.0))
    no_progress=0.0 if progress_alive else 1.0
    # deadline hazard is authoritative but still fused with runtime evidence
    return round(max(0.0,min(1.0,0.58*h+0.24*idle+0.18*no_progress)),6)
