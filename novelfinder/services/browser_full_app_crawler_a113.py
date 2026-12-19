
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
import json,time
from pathlib import Path
from datetime import datetime,timezone
from typing import Any

VERSION="A1.13.12.10.13A.4.1.8.5-full-app-browser-crawler-1"

class FullAppBrowserCrawler:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        from novelfinder.services.browser_capability_router_a113 import GlobalBrowserCapabilityRouter
        from novelfinder.services.browser_ui_self_repair_a113 import AutonomousUIQASelfRepair
        self.browser=GlobalBrowserCapabilityRouter(self.root)
        self.repair=AutonomousUIQASelfRepair(self.root)
        self.out=self.root/"data"/"diagnostics"/"browser_intelligence"/"full_app_crawler"
        self.out.mkdir(parents=True,exist_ok=True)

    def _result_json(self,receipt:dict[str,Any])->dict[str,Any]:
        text=((receipt.get("result") or {}).get("stdout_tail") or "").strip()
        if not text:
            return {}
        try:return json.loads(text)
        except Exception:return {}

    def _walk(self,obj):
        if isinstance(obj,dict):
            yield obj
            for v in obj.values():
                yield from self._walk(v)
        elif isinstance(obj,list):
            for v in obj:
                yield from self._walk(v)

    def _links(self,snapshot_receipt:dict[str,Any])->list[dict[str,str]]:
        obj=self._result_json(snapshot_receipt)
        snap=obj.get("snapshot",obj)
        found=[]
        seen=set()
        for n in self._walk(snap):
            role=str(n.get("role") or "").casefold()
            uid=str(n.get("uid") or n.get("id") or "")
            name=str(n.get("name") or n.get("value") or "").strip()
            url=str(n.get("url") or n.get("href") or "").strip()
            # Click only accessibility links. Never generic buttons in autonomous crawl.
            if role!="link" or not uid:
                continue
            key=(name,url)
            if key in seen: continue
            seen.add(key)
            found.append({"uid":uid,"name":name,"url":url})
        return found[:80]

    def _inspect_current(self,label:str)->dict[str,Any]:
        snap=self.browser.route("full_app_crawler","take_snapshot",timeout=90)
        console=self.browser.route("full_app_crawler","list_console_messages",timeout=90)
        network=policy_dynamic_value('dyn_20709e0189af95244e13493f', self.browser.route("full_app_crawler","list_network_requests",timeout=90))
        def text(x):
            r=x.get("result") if isinstance(x.get("result"),dict) else {}
            return "\n".join([str(r.get("stdout_tail") or ""),str(r.get("stderr_tail") or "")])
        signals=self.repair._signals(text(console),text(network),text(snap))
        return {
            "label":label,
            "snapshot":snap,
            "console":console,
            "network":network,
            "signals":signals,
            "ok":all(x.get("success") for x in (snap,console,network))
        }

    def _same_app_link(self,link:dict[str,str])->bool:
        url=(link.get("url") or "").strip()
        # Empty URL is acceptable for Streamlit internal nav links (click by UID).
        if not url:return True
        return (
            url.startswith("/") or
            url.startswith("http://127.0.0.1:8501") or
            url.startswith("http://localhost:8501")
        )

    def run(self,max_pages:int=30)->dict[str,Any]:
        nav=self.browser.route("full_app_crawler","navigate_page","--url","http://127.0.0.1:8501","--timeout","15000",timeout=45)
        time.sleep(2)
        root_state=self._inspect_current("root")
        root_links=self._links(root_state["snapshot"])
        candidates=[x for x in root_links if self._same_app_link(x)]

        pages=[root_state]
        visited=set()
        repairs=[]

        for link in candidates:
            if len(pages)>=max_pages:break
            ident=(link.get("name",""),link.get("url",""))
            if ident in visited:continue
            visited.add(ident)

            # Return to root before each click so UIDs are regenerated from current DOM.
            self.browser.route("full_app_crawler","navigate_page","--url","http://127.0.0.1:8501","--timeout","15000",timeout=45)
            time.sleep(1)
            fresh=self.browser.route("full_app_crawler","take_snapshot",timeout=90)
            current_links=self._links(fresh)
            match=next((x for x in current_links
                        if (x.get("name",""),x.get("url",""))==ident),None)
            if not match:
                continue

            click=self.browser.route("full_app_crawler","click",match["uid"],timeout=60)
            time.sleep(1.5)
            state=self._inspect_current(link.get("name") or link.get("url") or match["uid"])
            state["link"]=link
            state["click"]=click
            pages.append(state)

            if state["signals"]:
                diagnosis=self.repair.diagnose({"signals":state["signals"]})
                repair=self.repair.repair(diagnosis)
                repairs.append({
                    "label":state["label"],
                    "diagnosis":diagnosis,
                    "repair":repair
                })

        summary={
            "pages_checked":len(pages),
            "links_discovered":len(root_links),
            "internal_links_considered":len(candidates),
            "pages_with_signals":sum(1 for x in pages if x.get("signals")),
            "browser_failures":sum(1 for x in pages if not x.get("ok")),
            "repairs_attempted":len(repairs),
            "repair_statuses":[x["repair"].get("status") for x in repairs],
        }
        report={
            "version":VERSION,
            "created_at":datetime.now(timezone.utc).isoformat(),
            "summary":summary,
            "root_navigation":nav,
            "pages":pages,
            "repairs":repairs,
            "automatic_paid":False,
            "automatic_purchase":False,
            "external_publication":False,
        }
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"full_app_crawl_{stamp}.json"
        p.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        report["report_path"]=str(p)
        return report
