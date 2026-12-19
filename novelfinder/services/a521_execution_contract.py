
from __future__ import annotations
import re

VERSION="A1.13.12.10.13A.5.2.1-execution-contract-1"

def parse_execution_contract(cmdline:str)->dict:
    s=cmdline or ""
    out={}
    m=re.search(r'--a5-kind=(service|bounded_task|bounded_probe)\b',s,re.I)
    if m: out["kind"]=m.group(1).upper()
    m=re.search(r'--a5-deadline=(\d+(?:\.\d+)?)\b',s,re.I)
    if m: out["deadline_seconds"]=float(m.group(1))
    m=re.search(r'--a5-target=([A-Za-z0-9_./\\-]+\.py)\b',s,re.I)
    if m: out["target"]=m.group(1).replace("\\","/")
    m=re.search(r'--a5-operation=([A-Za-z0-9_.-]+)\b',s,re.I)
    if m: out["operation"]=m.group(1)
    return out

def classify_with_contract(cmdline:str, fallback_kind:str)->str:
    c=parse_execution_contract(cmdline)
    return c.get("kind") or fallback_kind

def deadline_from_lineage(lineage:list[dict], default:float=45.0)->float:
    for row in lineage:
        c=parse_execution_contract(row.get("cmdline",""))
        if "deadline_seconds" in c:
            return float(c["deadline_seconds"])
    return float(default)

def target_from_lineage(lineage:list[dict])->str|None:
    for row in lineage:
        c=parse_execution_contract(row.get("cmdline",""))
        if c.get("target"):
            return c["target"]
    return None
