from __future__ import annotations
import hashlib, json, os, shutil, time
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.2-optimization-17-backup-disaster-recovery"

CRITICAL_DEFAULT = (
    "app.py",
    "CODE_MANIFEST_V09114_R32.json",
    ".env",
    "data/credentials",
    "data/projects",
    "data/memory",
    "data/translations",
)

def sha256_file(path: str | Path) -> str:
    p=Path(path)
    h=hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            h.update(chunk)
    return h.hexdigest()

def snapshot_entry(root: str | Path, path: str | Path) -> dict[str,Any]:
    root=Path(root).resolve()
    p=Path(path).resolve()
    try:
        rel=str(p.relative_to(root)).replace("\\","/")
    except Exception:
        return {"ok":False,"reason":"outside_root","path":str(p)}
    if not p.exists():
        return {"ok":False,"reason":"missing","relative":rel,"path":str(p)}
    if p.is_file():
        return {"ok":True,"relative":rel,"kind":"file","size":p.stat().st_size,"sha256":sha256_file(p)}
    files=[]
    total=0
    for f in sorted(p.rglob("*")):
        if f.is_file():
            r=str(f.relative_to(root)).replace("\\","/")
            s=f.stat().st_size
            files.append({"relative":r,"size":s,"sha256":sha256_file(f)})
            total+=s
    return {"ok":True,"relative":rel,"kind":"dir","files":files,"file_count":len(files),"size":total}

def snapshot_manifest(root: str | Path, paths: Iterable[str | Path] | None=None) -> dict[str,Any]:
    root=Path(root)
    rows=[]
    for rel in paths or CRITICAL_DEFAULT:
        rows.append(snapshot_entry(root,root/rel))
    missing=[x.get("relative") or str(x.get("path") or "") for x in rows if not x.get("ok")]
    return {"version":VERSION,"timestamp":time.time(),"root":str(root),"entries":rows,
            "ok":not missing,"missing":missing}

def verify_snapshot(root: str | Path, snapshot: dict[str,Any]) -> dict[str,Any]:
    root=Path(root)
    missing=[];changed=[];checked=0
    for entry in snapshot.get("entries") or []:
        if not entry.get("ok"):
            continue
        if entry.get("kind")=="file":
            p=root/str(entry.get("relative") or "")
            if not p.is_file():
                missing.append(str(entry.get("relative")));continue
            checked+=1
            if sha256_file(p)!=str(entry.get("sha256")):
                changed.append(str(entry.get("relative")))
        elif entry.get("kind")=="dir":
            for f in entry.get("files") or []:
                p=root/str(f.get("relative") or "")
                if not p.is_file():
                    missing.append(str(f.get("relative")));continue
                checked+=1
                if sha256_file(p)!=str(f.get("sha256")):
                    changed.append(str(f.get("relative")))
    return {"ok":not missing and not changed,"checked":checked,"missing":missing,"changed":changed}

def backup_catalog_entry(*, backup_dir: str | Path, snapshot: dict[str,Any],
                         label: str="") -> dict[str,Any]:
    b=Path(backup_dir)
    return {"version":VERSION,"backup_dir":str(b),"label":str(label),
            "created_at":time.time(),"snapshot_ok":bool(snapshot.get("ok")),
            "entry_count":len(snapshot.get("entries") or [])}

def restore_plan(*, current_root: str | Path, backup_root: str | Path,
                 snapshot: dict[str,Any]) -> dict[str,Any]:
    current=Path(current_root);backup=Path(backup_root)
    files=[]
    missing_in_backup=[]
    for entry in snapshot.get("entries") or []:
        if not entry.get("ok"):
            continue
        if entry.get("kind")=="file":
            rel=str(entry.get("relative") or "")
            src=backup/rel
            if not src.is_file():
                missing_in_backup.append(rel);continue
            files.append({"relative":rel,"src":str(src),"dst":str(current/rel),"sha256":str(entry.get("sha256") or "")})
        else:
            for f in entry.get("files") or []:
                rel=str(f.get("relative") or "")
                src=backup/rel
                if not src.is_file():
                    missing_in_backup.append(rel);continue
                files.append({"relative":rel,"src":str(src),"dst":str(current/rel),"sha256":str(f.get("sha256") or "")})
    return {"ready":not missing_in_backup,"files":files,"missing_in_backup":missing_in_backup,
            "count":len(files)}

def verify_restore_plan(plan: dict[str,Any]) -> dict[str,Any]:
    bad=[];checked=0
    for item in plan.get("files") or []:
        src=Path(item["src"])
        checked+=1
        if not src.is_file() or sha256_file(src)!=str(item.get("sha256") or ""):
            bad.append(item["relative"])
    return {"ok":not bad,"checked":checked,"bad":bad}

def apply_restore(plan: dict[str,Any], *, dry_run: bool=True) -> dict[str,Any]:
    restored=[];failed=[]
    for item in plan.get("files") or []:
        src=Path(item["src"]);dst=Path(item["dst"])
        if dry_run:
            restored.append({"relative":item["relative"],"dry_run":True})
            continue
        try:
            dst.parent.mkdir(parents=True,exist_ok=True)
            tmp=dst.with_suffix(dst.suffix+".restore_tmp")
            shutil.copy2(src,tmp)
            if sha256_file(tmp)!=str(item.get("sha256") or ""):
                tmp.unlink(missing_ok=True)
                raise RuntimeError("hash mismatch after restore copy")
            os.replace(tmp,dst)
            restored.append({"relative":item["relative"],"dry_run":False})
        except Exception as exc:
            failed.append({"relative":item["relative"],"error":str(exc)})
    return {"ok":not failed,"restored":restored,"failed":failed,"dry_run":dry_run}

def recovery_gate(*, snapshot_ok: bool, backup_verified: bool,
                  current_manifest_ok: bool, import_smoke_ok: bool) -> dict[str,Any]:
    blockers=[]
    if not snapshot_ok:blockers.append("snapshot_invalid")
    if not backup_verified:blockers.append("backup_verification_failed")
    if current_manifest_ok and import_smoke_ok:
        blockers.append("current_system_healthy_restore_not_needed")
    return {"ready":not blockers,"blockers":blockers}

def restore_postcheck(*, manifest_ok: bool, imports_ok: bool,
                      critical_files_ok: bool) -> dict[str,Any]:
    blockers=[]
    if not manifest_ok:blockers.append("manifest_failed")
    if not imports_ok:blockers.append("imports_failed")
    if not critical_files_ok:blockers.append("critical_files_failed")
    return {"ok":not blockers,"blockers":blockers,
            "action":"commit_restore" if not blockers else "rollback_restore_attempt"}

def retention_plan(backups: Iterable[dict[str,Any]], *, keep_last: int=5,
                   keep_days: int=30) -> dict[str,Any]:
    rows=sorted([dict(x) for x in backups],key=lambda x:float(x.get("created_at") or 0),reverse=True)
    now=time.time()
    keep=[];expire=[]
    for i,row in enumerate(rows):
        age=(now-float(row.get("created_at") or 0))/86400.0
        if i<max(1,int(keep_last)) or age<=float(keep_days):
            keep.append(row)
        else:
            expire.append(row)
    return {"keep":keep,"expire":expire,"keep_count":len(keep),"expire_count":len(expire)}

def save_report(path: str | Path, data: dict[str,Any]) -> Path:
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    payload=dict(data);payload["version"]=VERSION;payload["timestamp"]=time.time()
    tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    os.replace(tmp,p)
    return p
