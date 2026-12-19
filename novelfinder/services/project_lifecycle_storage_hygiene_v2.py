from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
import json, os, shutil, time
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.2-optimization-16-project-lifecycle-storage-hygiene"

PROTECTED_PREFIXES = (
    ".env",
    "data/credentials",
    "data/projects",
    "data/models",
    "data/voices",
    "data/memory",
    "data/translations",
    "data/outputs",
    "backups",
)

SAFE_CACHE_PREFIXES = (
    "cache",
    "data/cache",
    "data/tmp",
    "data/temp",
    "tmp",
    "temp",
)

def _norm_rel(value: str | Path) -> str:
    return str(value).replace("\\","/").strip("/")

def protected(rel_path: str | Path) -> bool:
    rel = _norm_rel(rel_path)
    for prefix in PROTECTED_PREFIXES:
        p = _norm_rel(prefix)
        if rel == p or rel.startswith(p + "/"):
            return True
    return False

def safe_cache(rel_path: str | Path) -> bool:
    rel = _norm_rel(rel_path)
    for prefix in SAFE_CACHE_PREFIXES:
        p = _norm_rel(prefix)
        if rel == p or rel.startswith(p + "/"):
            return True
    return False

def file_age_days(path: str | Path, now: float | None=None) -> float:
    p = Path(path)
    if not p.exists():
        return 0.0
    current = float(now or time.time())
    return max(0.0, (current - p.stat().st_mtime) / 86400.0)

def cleanup_candidate(*, root: str | Path, path: str | Path,
                      retention_days: float=7.0, now: float | None=None) -> dict[str,Any]:
    root = Path(root).resolve()
    p = Path(path).resolve()
    try:
        rel = p.relative_to(root)
    except Exception:
        return {"eligible":False,"reason":"outside_root","path":str(p)}
    rels = _norm_rel(rel)
    if protected(rels):
        return {"eligible":False,"reason":"protected","path":str(p),"relative":rels}
    if not safe_cache(rels):
        return {"eligible":False,"reason":"not_safe_cache","path":str(p),"relative":rels}
    age = file_age_days(p, now=now)
    eligible = p.exists() and age >= float(retention_days)
    return {
        "eligible":eligible,
        "reason":"retention_elapsed" if eligible else "too_new",
        "path":str(p),
        "relative":rels,
        "age_days":round(age,2),
        "size_bytes":p.stat().st_size if p.is_file() else 0,
    }

def scan_safe_cleanup(root: str | Path, *, retention_days: float=7.0,
                      now: float | None=None) -> dict[str,Any]:
    root = Path(root)
    candidates=[]
    total_bytes=0
    for prefix in SAFE_CACHE_PREFIXES:
        base=root/prefix
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            row=cleanup_candidate(root=root,path=p,retention_days=retention_days,now=now)
            if row.get("eligible"):
                candidates.append(row)
                total_bytes += int(row.get("size_bytes") or 0)
    return {
        "version":VERSION,
        "retention_days":float(retention_days),
        "candidates":candidates,
        "count":len(candidates),
        "reclaimable_bytes":total_bytes,
        "reclaimable_gb":round(total_bytes/1024/1024/1024,3),
    }

def cleanup_plan(scan: dict[str,Any], *, max_delete_gb: float=20.0) -> dict[str,Any]:
    cap=policy_dynamic_value('dyn_8952d38d7128bd89914fbb95', max(0.0,float(max_delete_gb))*1024*1024*1024)
    selected=[]
    total=0
    for row in sorted(scan.get("candidates") or [], key=lambda x: float(x.get("age_days") or 0), reverse=True):
        size=int(row.get("size_bytes") or 0)
        if cap and total + size > cap:
            continue
        selected.append(row)
        total += size
    return {
        "version":VERSION,
        "selected":selected,
        "count":len(selected),
        "bytes":total,
        "gb":round(total/1024/1024/1024,3),
        "action":"delete_selected_cache_files" if selected else "none",
    }

def apply_cleanup(plan: dict[str,Any], *, dry_run: bool=True) -> dict[str,Any]:
    removed=[]
    failed=[]
    for row in plan.get("selected") or []:
        p=Path(str(row.get("path") or ""))
        if dry_run:
            removed.append({"path":str(p),"dry_run":True})
            continue
        try:
            if p.is_file():
                p.unlink()
                removed.append({"path":str(p),"dry_run":False})
        except Exception as exc:
            failed.append({"path":str(p),"error":str(exc)})
    return {"dry_run":dry_run,"removed":removed,"failed":failed,"ok":not failed}

def storage_guard(*, free_gb: float, estimated_input_gb: float=0,
                  estimated_work_gb: float=0, estimated_output_gb: float=0,
                  reserve_gb: float=10.0) -> dict[str,Any]:
    free=max(0.0,float(free_gb))
    required=sum(max(0.0,float(x)) for x in (estimated_input_gb,estimated_work_gb,estimated_output_gb,reserve_gb))
    return {
        "free_gb":round(free,2),
        "required_gb":round(required,2),
        "ready":free>=required,
        "shortfall_gb":round(max(0.0,required-free),2),
        "action":"continue" if free>=required else "cleanup_or_change_output_location",
    }

def lifecycle_state(*, project_id: str, status: str, last_activity_epoch: float,
                    now: float | None=None) -> dict[str,Any]:
    age_days=max(0.0,(float(now or time.time())-float(last_activity_epoch))/86400.0)
    s=str(status).casefold()
    archive_candidate=s in {"done","complete","published"} and age_days>=30
    return {
        "project_id":str(project_id),
        "status":s,
        "age_days":round(age_days,2),
        "archive_candidate":archive_candidate,
        "action":"offer_archive" if archive_candidate else "keep_active",
    }

def orphan_candidate(*, referenced: bool, path: str | Path, age_days: float,
                     under_safe_cache: bool) -> dict[str,Any]:
    eligible=bool((not referenced) and under_safe_cache and float(age_days)>=7)
    return {
        "path":str(path),
        "eligible":eligible,
        "reason":"orphan_safe_cache" if eligible else "preserve",
    }

def save_report(path: str | Path, data: dict[str,Any]) -> Path:
    p=Path(path)
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    payload=dict(data)
    payload["version"]=VERSION
    payload["timestamp"]=time.time()
    tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    os.replace(tmp,p)
    return p
