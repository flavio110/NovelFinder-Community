
from __future__ import annotations
from pathlib import Path
from datetime import datetime,timezone
import json,hashlib,shutil

VERSION="A1.13.12.10.13A.5.6.2.2"

class TransactionArchaeology:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/a5622_transaction_archaeology.json").read_text(encoding="utf-8"))
        self.txroot=self.root/self.cfg["transaction_root"]
        self.out=self.root/"data/engineering_nervous_system/source_ownership"
        self.out.mkdir(parents=True,exist_ok=True)

    def forbidden(self,p):
        n="/"+str(p or "").replace("\\","/").lstrip("./").casefold()
        return any(x.casefold() in n for x in self.cfg["ownership"]["forbidden_fragments"])

    def _strings(self,obj):
        out=[]
        if isinstance(obj,str): out.append(obj)
        elif isinstance(obj,dict):
            for k,v in obj.items():
                out.extend(self._strings(k));out.extend(self._strings(v))
        elif isinstance(obj,list):
            for v in obj:out.extend(self._strings(v))
        return out

    def inspect_transaction(self,tx:Path):
        journal={}
        jp=tx/"journal.json"
        if jp.is_file():
            try: journal=json.loads(jp.read_text(encoding="utf-8-sig"))
            except Exception: journal={}
        strings=self._strings(journal)
        journal_forbidden=sorted({s.replace("\\","/") for s in strings if self.forbidden(s)})
        backup=tx/"backup"
        backup_forbidden=[]
        if backup.is_dir():
            for p in backup.rglob("*"):
                if not p.is_file(): continue
                rel=p.relative_to(backup).as_posix()
                if self.forbidden(rel): backup_forbidden.append(rel)
        return {
          "transaction_id":tx.name,"path":str(tx),"journal_path":str(jp) if jp.exists() else "",
          "journal_forbidden":journal_forbidden,
          "backup_forbidden":sorted(backup_forbidden),
          "has_forbidden_evidence":bool(journal_forbidden or backup_forbidden)
        }

    def discover(self):
        if not self.txroot.is_dir(): return []
        rows=[]
        for tx in self.txroot.iterdir():
            if not tx.is_dir(): continue
            r=self.inspect_transaction(tx)
            if r["has_forbidden_evidence"]: rows.append(r)
        # prioritize exact known transaction, then newest dir mtime
        hint=self.cfg.get("known_forbidden_transaction_hint","")
        def key(r):
            p=Path(r["path"])
            try: mt=p.stat().st_mtime
            except Exception: mt=0
            return (1 if r["transaction_id"]==hint else 0,mt)
        rows.sort(key=key,reverse=True)
        return rows

    def restore(self):
        rows=self.discover()
        if not rows:
            return {"status":"NO_TRANSACTION_WITH_FORBIDDEN_EVIDENCE","transactions":[],"restored":[],"errors":[]}
        chosen=rows[0]
        tx=Path(chosen["path"]);backup=tx/"backup"
        # Union of forbidden paths proven by journal or backup.
        paths=sorted({p for p in chosen["journal_forbidden"]+chosen["backup_forbidden"] if self.forbidden(p)})
        restored=[];errors=[];unchanged=[]
        for rel in paths:
            rel=rel.replace("\\","/").lstrip("/")
            src=backup/Path(rel)
            dst=self.root/Path(rel)
            if not src.is_file():
                # journal may contain absolute/noisy strings; only restore paths actually backed up
                continue
            try:
                bsha=hashlib.sha256(src.read_bytes()).hexdigest()
                csha=hashlib.sha256(dst.read_bytes()).hexdigest() if dst.is_file() else ""
                if csha==bsha:
                    unchanged.append({"path":rel,"sha256":bsha})
                    continue
                dst.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(src,dst)
                restored.append({"path":rel,"sha256_before":csha,"sha256_after":bsha,"backup":str(src)})
            except Exception as e:
                errors.append({"path":rel,"error":type(e).__name__+":"+str(e)})
        status="RESTORED" if restored and not errors else ("ALREADY_RESTORED" if unchanged and not restored and not errors
                  else ("PARTIAL" if restored else "NO_RESTORABLE_BACKUP"))
        return {"status":status,"transaction":chosen,"transactions":rows,
                "restored":restored,"unchanged":unchanged,"errors":errors}

    def write_report(self,result):
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"transaction_archaeology_{stamp}.json"
        p.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.out/"transaction_archaeology_latest.json",json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
        return p
