
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json, uuid
from pathlib import Path
from typing import Any
from datetime import datetime, timezone

VERSION="A1.13.12.10.13A.4.1.8.3.2-global-browser-capability-router-page-context-1"

READ_TOOLS={
 "list_pages","take_snapshot","take_screenshot","list_console_messages","get_console_message",
 "list_network_requests","get_network_request","performance_start_trace","performance_stop_trace",
 "performance_analyze_insight","lighthouse_audit"
}
INTERACT_TOOLS={
 "navigate_page","new_page","select_page","close_page","click","hover","fill","fill_form",
 "type_text","press_key","wait_for","handle_dialog","evaluate_script","emulate","resize_page"
}
UPLOAD_TOOLS={"upload_file"}

class GlobalBrowserCapabilityRouter:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        from novelfinder.services.browser_intelligence_cli_broker_a113 import BrowserIntelligenceBroker
        self.browser=BrowserIntelligenceBroker(self.root)
        self.out=self.root/"data"/"diagnostics"/"browser_intelligence"/"router"
        self.out.mkdir(parents=True,exist_ok=True)

    def classify(self,tool,args):
        if tool in READ_TOOLS:return "observe"
        if tool in INTERACT_TOOLS:return "interact"
        if tool in UPLOAD_TOOLS:return "upload"
        return "unknown"

    def _irreversible(self,tool,args):
        text=" ".join(map(str,args)).casefold()
        markers=("buy now","purchase","place order","checkout","send payment","transfer money",
                 "publish","post now","delete account","close account","upgrade plan","confirm subscription")
        return any(x in text for x in markers)

    def route(self,caller,tool,*args,timeout=2.0):
        mode=self.classify(tool,args)
        blocked=self._irreversible(tool,args)
        allowed=(policy_dynamic_value('dyn_457f812bee3cf8e86d43ef09', mode!="unknown" and not blocked))
        receipt={"version":VERSION,"receipt_id":uuid.uuid4().hex,
                 "created_at":datetime.now(timezone.utc).isoformat(),
                 "caller":caller,"tool":tool,"mode":mode,"args":[str(x) for x in args],
                 "allowed":allowed,
                 "reason":"global_browser_authority" if allowed else
                          ("irreversible_external_commitment_requires_separate_authority" if blocked else "unknown_browser_tool")}
        if allowed:
            r=self.browser.call(tool,*args,timeout=timeout,json_output=True,auto_page_context=True)
            receipt["result"]={"returncode":r.get("returncode"),
                               "stdout_tail":(r.get("stdout") or "")[-12000:],
                               "stderr_tail":(r.get("stderr") or "")[-6000:],
                               "cli":r.get("cli"),
                               "injected_page_id":r.get("injected_page_id"),
                               "resolved_args":r.get("args")}
            receipt["success"]=r.get("returncode")==0
        else:
            receipt["success"]=False
        p=self.out/(datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")+"_"+receipt["receipt_id"]+".json")
        p.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
        receipt["receipt_path"]=str(p)
        return receipt
