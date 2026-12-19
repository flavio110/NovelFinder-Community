
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from pathlib import Path
import json,hashlib,shutil

class HistoricalThirdPartyRestore:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        from novelfinder.services.worker_runtime_enforcement_a5621 import WorkerOwnershipPolicy
        self.policy=policy_dynamic_value('dyn_360817214067513448050042', WorkerOwnershipPolicy(self.root))

    def reports(self):
        found=[]
        for p in (self.root/"data").rglob("full_autonomy_code_worker*.json"):
            try:
                obj=json.loads(p.read_text(encoding="utf-8-sig"))
            except Exception:
                continue
            changed=((obj.get("apply") or {}).get("changed") or [])
            if any(self.policy.forbidden(x) for x in changed):
                found.append((p.stat().st_mtime,p,obj))
        return sorted(found,key=lambda x:x[0],reverse=True)

    def restore_latest_forbidden_event(self):
        rows=self.reports()
        if not rows:
            return {"status":"NO_HISTORICAL_FORBIDDEN_EVENT","restored":[],"errors":[]}
        _,report_path,obj=rows[0]
        apply=obj.get("apply") or {}
        backup=Path(apply.get("backup") or "")
        restored=[];errors=[]
        for rel in apply.get("changed") or []:
            if not self.policy.forbidden(rel):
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
        return {"status":"RESTORED" if restored and not errors else ("PARTIAL" if restored else "RESTORE_FAILED"),
                "source_report":str(report_path),"backup":str(backup),
                "restored":restored,"errors":errors}
