
from __future__ import annotations
from pathlib import Path
from datetime import datetime, timezone
import json, os, re, shutil, hashlib

VERSION="A1.13.12.10.13A.5.6.2"

class SourceOwnershipFirewall:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/a562_source_ownership.json").read_text(encoding="utf-8"))
        self.out=self.root/"data/engineering_nervous_system/source_ownership"
        self.out.mkdir(parents=True,exist_ok=True)

    def norm(self,p):
        return str(p).replace("\\","/").lstrip("./").casefold()

    def is_forbidden(self,p):
        n="/"+self.norm(p)
        return any(f.casefold() in n for f in self.cfg["ownership"]["forbidden_fragments"])

    def is_owned(self,p):
        n=self.norm(p)
        if self.is_forbidden(n): return False
        return any(n==x.casefold() or n.startswith(x.casefold()) for x in self.cfg["ownership"]["allowed_prefixes"])

    def latest_worker_report(self):
        p=self.root/"data/work_control/full_autonomy_code_worker_latest.json"
        if p.is_file():
            try:return json.loads(p.read_text(encoding="utf-8-sig"))
            except Exception:pass
        # fallback search
        cands=[]
        for p in (self.root/"data").rglob("*full_autonomy_code_worker_latest*.json"):
            try:cands.append((p.stat().st_mtime,p))
            except Exception:pass
        if not cands:return {}
        p=max(cands,key=lambda x:x[0])[1]
        return json.loads(p.read_text(encoding="utf-8-sig"))

    def restore_forbidden_recent_mutations(self):
        rep=self.latest_worker_report()
        apply=rep.get("apply") or {}
        changed=apply.get("changed") or []
        backup=Path(apply.get("backup") or "")
        restored=[];skipped=[];errors=[]
        if not backup.is_dir():
            return {"status":"NO_BACKUP","changed":changed,"restored":[],"errors":[]}
        for rel in changed:
            if not self.is_forbidden(rel):
                skipped.append({"path":rel,"reason":"OWNED_OR_ALLOWED"})
                continue
            src=backup/Path(rel)
            dst=self.root/Path(rel)
            if not src.is_file():
                errors.append({"path":rel,"error":"BACKUP_FILE_MISSING","expected":str(src)})
                continue
            try:
                dst.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(src,dst)
                restored.append({"path":rel,"backup":str(src),
                                 "sha256":hashlib.sha256(dst.read_bytes()).hexdigest()})
            except Exception as e:
                errors.append({"path":rel,"error":type(e).__name__+":"+str(e)})
        return {
          "status":"RESTORED" if restored and not errors else ("PARTIAL" if restored else "NO_FORBIDDEN_MUTATION"),
          "changed":changed,"restored":restored,"skipped":skipped,"errors":errors
        }

    def filter_candidates(self,candidates):
        kept=[];blocked=[]
        for c in candidates or []:
            p=c.get("path") or c.get("target_file") or ""
            if self.is_forbidden(p) or not self.is_owned(p):
                blocked.append({**c,"ownership_block_reason":"NOT_NOVELFINDER_OWNED_SOURCE"})
            else:
                kept.append(c)
        return kept,blocked

class UniversalAIWorkerBridge:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/a562_source_ownership.json").read_text(encoding="utf-8"))

    def choose_code_model(self):
        from novelfinder.services.universal_ai_router_a5 import UniversalAIRouter
        r=UniversalAIRouter(self.root)
        return r.select(self.cfg["ai_bridge"]["preferred_capabilities"],
                        local_first=bool(self.cfg["ai_bridge"]["local_first"]))
