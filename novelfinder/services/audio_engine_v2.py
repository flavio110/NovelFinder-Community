from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import hashlib, json, math, time
from pathlib import Path
from typing import Any, Iterable

VERSION="1.1-foundation-7-audio-engine-v2"

def _f(value:Any,default:float=0.0)->float:
    try:return float(value)
    except Exception:return default

def expected_duration(chunks:Iterable[dict[str,Any]])->float:
    return round(sum(max(0.0,_f(x.get("expected_duration") or x.get("duration"))) for x in chunks),3)

def actual_duration(chunks:Iterable[dict[str,Any]])->float:
    return round(sum(max(0.0,_f(x.get("actual_duration") or x.get("duration"))) for x in chunks),3)

def validate_chunk(chunk:dict[str,Any],*,min_ratio:float=0.965,max_ratio:float=1.08)->dict[str,Any]:
    expected=max(0.0,_f(chunk.get("expected_duration")))
    actual=max(0.0,_f(chunk.get("actual_duration")))
    ratio=actual/expected if expected>0 else (1.0 if actual>=0 else 0.0)
    ok=bool(actual>0 and (expected<=0 or min_ratio<=ratio<=max_ratio))
    return {**dict(chunk),"expected_duration":round(expected,3),"actual_duration":round(actual,3),
            "ratio":round(ratio,5),"ok":ok,
            "reason":"" if ok else ("empty_audio" if actual<=0 else "duration_drift")}

def validate_chunks(chunks:Iterable[dict[str,Any]],*,min_ratio:float=0.965,max_ratio:float=1.08)->dict[str,Any]:
    rows=[validate_chunk(x,min_ratio=min_ratio,max_ratio=max_ratio) for x in chunks]
    bad=[x for x in rows if not x["ok"]]
    exp=sum(x["expected_duration"] for x in rows); act=sum(x["actual_duration"] for x in rows)
    return {"version":VERSION,"chunks":rows,"bad_chunks":bad,"bad_ids":[str(x.get("chunk_id") or x.get("id") or "") for x in bad],
            "expected_duration":round(exp,3),"actual_duration":round(act,3),
            "coverage_ratio":round(act/exp,5) if exp>0 else 1.0,"ok":not bad}

def repair_plan(chunks:Iterable[dict[str,Any]],*,min_ratio:float=0.965,max_ratio:float=1.08)->dict[str,Any]:
    report=validate_chunks(chunks,min_ratio=min_ratio,max_ratio=max_ratio)
    retry=[]; preserved=[]
    for x in report["chunks"]:
        cid=str(x.get("chunk_id") or x.get("id") or "")
        (preserved if x["ok"] else retry).append(cid)
    return {"version":VERSION,"retry_ids":retry,"preserved_ids":preserved,"retry_count":len(retry),
            "preserved_count":len(preserved),"coverage_ratio":report["coverage_ratio"]}

def group_batches(chunks:Iterable[dict[str,Any]],*,max_seconds:float=300.0,max_chunks:int=80)->list[list[dict[str,Any]]]:
    batches=[]; current=[]; seconds=0.0
    for raw in chunks:
        item=dict(raw); dur=max(0.0,_f(item.get("expected_duration") or item.get("duration")))
        if current and (len(current)>=max(1,int(max_chunks)) or seconds+dur>max(1.0,float(max_seconds))):
            batches.append(current);current=[];seconds=0.0
        current.append(item);seconds+=dur
    if current:batches.append(current)
    return batches

def concat_guard(chunks:Iterable[dict[str,Any]],*,minimum_coverage:float=0.985)->dict[str,Any]:
    rows=list(chunks); exp=expected_duration(rows); act=actual_duration(rows)
    coverage=act/exp if exp>0 else 1.0
    plan=repair_plan(rows)
    return {"version":VERSION,"expected_duration":exp,"actual_duration":act,"coverage_ratio":round(coverage,5),
            "minimum_coverage":float(minimum_coverage),"ok":bool(coverage>=minimum_coverage and not plan["retry_ids"]),
            "repair_plan":plan}

def assembly_fingerprint(chunks:Iterable[dict[str,Any]])->str:
    normalized=[{"id":str(x.get("chunk_id") or x.get("id") or ""),
                 "expected":round(_f(x.get("expected_duration")),3),
                 "actual":round(_f(x.get("actual_duration")),3),
                 "path":str(x.get("path") or "")} for x in chunks]
    return hashlib.sha256(json.dumps(normalized,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")).hexdigest()

def checkpoint_batches(chunks:Iterable[dict[str,Any]],path:Path|str)->dict[str,Any]:
    from novelfinder.services.segment_checkpoint import SegmentCheckpointStore
    store=SegmentCheckpointStore(path); saved=0
    for x in validate_chunks(chunks)["chunks"]:
        if not x["ok"]:continue
        cid=str(x.get("chunk_id") or x.get("id") or "")
        inputs={"expected_duration":x["expected_duration"],"path":str(x.get("path") or "")}
        deps=[str(x.get("source_fingerprint") or "")]
        store.complete("audio_chunk",cid,inputs,deps,{"actual_duration":x["actual_duration"],"ratio":x["ratio"]})
        saved+=1
    return {"version":VERSION,"saved":saved,"path":str(path)}

def diagnose_short_concat(chunks:Iterable[dict[str,Any]],*,minimum_coverage:float=0.985)->dict[str,Any]:
    report=concat_guard(chunks,minimum_coverage=minimum_coverage)
    report["timestamp"]=time.time()
    report["assembly_fingerprint"]=assembly_fingerprint(chunks)
    report["action"]="retry_only_bad_chunks" if not report["ok"] else "publish"
    return report
