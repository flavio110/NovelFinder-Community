
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
import json,re,time
from pathlib import Path
from datetime import datetime,timezone
from typing import Any

VERSION="A1.13.12.10.13A.4.1.8.4-autonomous-ui-qa-self-repair-1"

class AutonomousUIQASelfRepair:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        from novelfinder.services.browser_capability_router_a113 import GlobalBrowserCapabilityRouter
        self.browser=GlobalBrowserCapabilityRouter(self.root)
        self.out=self.root/"data"/"diagnostics"/"browser_intelligence"/"self_repair"
        self.out.mkdir(parents=True,exist_ok=True)

    def _text(self,receipt:dict[str,Any])->str:
        r=receipt.get("result") if isinstance(receipt.get("result"),dict) else {}
        return "\n".join([str(r.get("stdout_tail") or ""),str(r.get("stderr_tail") or "")])

    def _signals(self,console_text:str,network_text:str,snapshot_text:str)->list[dict[str,Any]]:
        out=[]
        low=console_text.casefold()
        if any(x in low for x in ("traceback","exception","uncaught","error","streamlitapi","attributeerror","typeerror","runtimeerror")):
            out.append({"kind":"console_error","evidence":console_text[-12000:]})
        # Conservative HTTP error extraction.
        for m in re.finditer(r'(?<!\d)([45]\d\d)(?!\d)',network_text):
            out.append({"kind":"http_error","status":int(m.group(1)),"evidence":network_text[-12000:]})
            if len(out)>=8: break
        snap_low=snapshot_text.casefold()
        if any(x in snap_low for x in ("traceback","attributeerror","typeerror","runtimeerror","modulenotfounderror","exception")):
            out.append({"kind":"page_error","evidence":snapshot_text[-12000:]})
        ded=[]
        seen=set()
        for x in out:
            key=(x["kind"],x.get("status"),x.get("evidence","")[-800:])
            if key not in seen:
                seen.add(key);ded.append(x)
        return ded[:12]

    def inspect(self,url:str="http://127.0.0.1:8501")->dict[str,Any]:
        receipts=[]
        receipts.append(self.browser.route("ui_self_repair","navigate_page","--url",url,"--timeout","15000",timeout=45))
        time.sleep(2)
        for tool in ("take_snapshot","list_console_messages","list_network_requests"):
            receipts.append(self.browser.route("ui_self_repair",tool,timeout=90))
        by={x["tool"]:x for x in receipts}
        snapshot=self._text(by.get("take_snapshot",{}))
        console=self._text(by.get("list_console_messages",{}))
        network=policy_dynamic_value('dyn_ed1d722e3a830a1cc78beadf', self._text(by.get("list_network_requests",{})))
        signals=self._signals(console,network,snapshot)
        return {"url":url,"receipts":receipts,"signals":signals,
                "browser_ok":all(x.get("success") for x in receipts)}

    def diagnose(self,inspection:dict[str,Any])->dict[str,Any]:
        signals=inspection.get("signals") or []
        if not signals:
            return {"status":"UI_CLEAN_NO_REPAIR_NEEDED","authority_ready":False,"signals":[]}

        evidence="\n\n".join(
            f"[{x.get('kind')} status={x.get('status')}]\n{x.get('evidence','')}"
            for x in signals
        )[-30000:]
        item={
            "work_id":"uiqa-"+datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"),
            "domain":"code",
            "state":"failed",
            "summary":"NovelFinder Streamlit UI browser-detected failure at localhost:8501",
            "source":"browser_intelligence_ui_qa",
            "stage":"ui_runtime",
            "metadata":{
                "ai_action_kind":"code_fix",
                "raw_excerpt":evidence,
                "diagnostic":evidence,
                "error":evidence,
            }
        }
        from novelfinder.services.completion_unified_code_intelligence_a113 import UnifiedCodeIntelligence
        intel=UnifiedCodeIntelligence(self.root)
        fused=intel.fuse(item,use_arise=True,arise_timeout=75.0)
        return {"status":"UI_FAILURE_DIAGNOSED","item":item,"fusion":fused,
                "authority_ready":bool(fused.get("authority_ready"))}

    def repair(self,diagnosis:dict[str,Any])->dict[str,Any]:
        if diagnosis.get("status")!="UI_FAILURE_DIAGNOSED":
            return {"status":"NO_REPAIR"}
        fused=diagnosis.get("fusion") or {}
        if not fused.get("authority_ready") or not fused.get("target_files"):
            return {"status":"REPAIR_BLOCKED_NO_AUTHORITATIVE_TARGET","fusion":fused}
        item=dict(diagnosis["item"])
        md=dict(item.get("metadata") or {})
        md["ai_target_files"]=list(fused["target_files"])
        md["target_evidence_confidence"]=fused.get("confidence")
        md["target_evidence_sources"]=fused.get("sources_used")
        item["metadata"]=md

        from novelfinder.services.completion_supervisor_a113 import Supervisor
        from novelfinder.services.completion_solo_code_engine_a113 import CodexSoloCodeEngine
        sup=Supervisor(self.root)
        engine=CodexSoloCodeEngine(self.root,sup.store)
        result=engine.prepare(item)
        return {"status":str((result or {}).get("status") or "ENGINE_RESULT"),"engine_result":result}

    def run_once(self,url:str="http://127.0.0.1:8501")->dict[str,Any]:
        before=self.inspect(url)
        diagnosis=self.diagnose(before)
        repair=self.repair(diagnosis)
        # Always re-inspect after a real engine action; otherwise keep one browser pass.
        after=None
        if repair.get("status") not in ("NO_REPAIR","REPAIR_BLOCKED_NO_AUTHORITATIVE_TARGET","SOLO_CODE_PLAN_INSUFFICIENT"):
            time.sleep(2)
            after=self.inspect(url)
        report={
            "version":VERSION,
            "created_at":datetime.now(timezone.utc).isoformat(),
            "url":url,
            "before":before,
            "diagnosis":diagnosis,
            "repair":repair,
            "after":after,
            "automatic_paid":False,
            "automatic_purchase":False,
            "external_publication":False,
        }
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"ui_self_repair_{stamp}.json"
        p.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        report["report_path"]=str(p)
        return report
