
from __future__ import annotations
import hashlib, json, time, uuid
from collections import deque
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

VERSION="A1.13.12.10.13A.4.2.2-dual-source-state-explorer-1"

SAFE_CLICK_ROLES={
    "button","tab","radio","checkbox","link","disclosuretriangle",
    "summary","switch"
}
RISK_MARKERS=(
    "buy","purchase","checkout","place order","payment","pay now","send payment",
    "publish","post now","send to youtube","enviar privado","enviar ao youtube",
    "delete","remove account","logout","sign out","transfer","upgrade plan",
    "subscribe","confirm subscription","close account","erase","reset database",
    "drop database","apagar","excluir","publicar"
)

class DualSourceStateExplorer:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        from novelfinder.services.browser_runtime_unified_a113 import UnifiedChromeRuntime
        from novelfinder.services.full_autonomy_orchestrator_a113 import FullAutonomyOrchestrator
        self.chrome=UnifiedChromeRuntime(self.root)
        self.autonomy=FullAutonomyOrchestrator(self.root)
        self.out=self.root/"data"/"diagnostics"/"state_space_explorer"
        self.out.mkdir(parents=True,exist_ok=True)
        self.root_url="http://127.0.0.1:8501"

    def _snapshot(self):
        return self.chrome.call("take_snapshot",timeout=90)

    def _walk(self,obj):
        if isinstance(obj,dict):
            yield obj
            for v in obj.values():
                yield from self._walk(v)
        elif isinstance(obj,list):
            for v in obj:
                yield from self._walk(v)

    def _snapshot_obj(self,receipt):
        obj=receipt.get("json")
        if isinstance(obj,dict):
            if isinstance(obj.get("snapshot"),(dict,list)):
                return obj["snapshot"]
            return obj
        text=receipt.get("stdout") or ""
        try:
            parsed=json.loads(text)
            return parsed.get("snapshot",parsed) if isinstance(parsed,dict) else parsed
        except Exception:
            return {}

    def accessibility_controls(self,receipt):
        snap=self._snapshot_obj(receipt)
        out=[]
        for n in self._walk(snap):
            if not isinstance(n,dict): continue
            uid=str(n.get("uid") or n.get("id") or "").strip()
            role=str(n.get("role") or "").strip()
            name=str(n.get("name") or "").strip()
            if not uid or not role: continue
            low_role=role.casefold()
            if low_role not in SAFE_CLICK_ROLES and low_role not in {"combobox"}:
                continue
            out.append({
                "uid":uid,
                "role":role,
                "name":name,
                "checked":n.get("checked"),
                "expanded":n.get("expanded"),
                "disabled":bool(n.get("disabled")),
                "value":n.get("value"),
                "url":n.get("url") or n.get("href") or "",
                "haspopup":n.get("haspopup"),
            })
        # Dedupe on uid.
        ded=[];seen=set()
        for x in out:
            if x["uid"] in seen: continue
            seen.add(x["uid"]);ded.append(x)
        return ded[:500]

    def dom_enrichment(self):
        js="""() => JSON.stringify({
          url: location.href,
          title: document.title,
          anchors: Array.from(document.querySelectorAll('a[href]')).map((a,i)=>({
            i, text:(a.innerText||a.textContent||'').trim(), href:a.href,
            aria:a.getAttribute('aria-label')||''
          })).slice(0,400),
          inputs: Array.from(document.querySelectorAll('input,select,textarea')).map((e,i)=>({
            i, tag:e.tagName.toLowerCase(), type:e.type||'', name:e.name||'',
            aria:e.getAttribute('aria-label')||'', value:String(e.value||'').slice(0,200)
          })).slice(0,400)
        })"""
        r=self.chrome.evaluate(js,timeout=60)
        val=self.chrome.json_value(r.get("json"))
        if isinstance(val,str):
            try: val=json.loads(val)
            except Exception: val=None
        return val if isinstance(val,dict) else {"anchors":[],"inputs":[]}

    def capture_state(self):
        snap=self._snapshot()
        controls=self.accessibility_controls(snap)
        dom=self.dom_enrichment()
        state={
            "url":dom.get("url") or "",
            "title":dom.get("title") or "",
            "controls":controls,
            "dom":dom,
            "snapshot_rc":snap.get("returncode"),
        }
        state["hash"]=self.state_hash(state)
        return state

    def state_hash(self,state):
        normalized={
            "url":state.get("url",""),
            "title":state.get("title",""),
            "controls":[{
                "role":x.get("role"),"name":x.get("name"),"checked":x.get("checked"),
                "expanded":x.get("expanded"),"disabled":x.get("disabled"),
                "value":x.get("value"),"url":x.get("url")
            } for x in state.get("controls",[])[:500]]
        }
        raw=json.dumps(normalized,ensure_ascii=False,sort_keys=True,separators=(",",":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _risk(self,c):
        text=" ".join(str(c.get(k) or "") for k in ("name","url","role")).casefold()
        return any(m in text for m in RISK_MARKERS)

    def actions(self,state):
        out=[]
        for c in state.get("controls",[]):
            if c.get("disabled") or self._risk(c): continue
            role=str(c.get("role") or "").casefold()
            if role in SAFE_CLICK_ROLES:
                out.append({"kind":"click_uid","uid":c["uid"],"label":c.get("name",""),"role":role})
            elif role=="combobox":
                # Open only. Choosing values is deferred until listbox options are visible in next state.
                out.append({"kind":"click_uid","uid":c["uid"],"label":c.get("name",""),"role":role})
        # Filter obvious help buttons to reduce explosion.
        filtered=[]
        for a in out:
            low=(a.get("label") or "").casefold()
            if low.startswith("help for ") or low in {"open"}:
                continue
            filtered.append(a)
        return filtered[:160]

    def execute(self,action):
        if action["kind"]=="click_uid":
            return self.chrome.call("click",action["uid"],timeout=60)
        raise RuntimeError("UNKNOWN_ACTION")

    def replay(self,path):
        self.chrome.navigate(self.root_url)
        time.sleep(1.0)
        for action in path:
            r=self.execute(action)
            if r.get("returncode")!=0:
                return {"__replay_error__":r}
            time.sleep(0.7)
        return self.capture_state()

    def inspect(self,label):
        return self.autonomy.inspect_current(label)

    def repair(self,signals,label):
        if not signals:return {"status":"NO_FAULT"}
        return self.autonomy.diagnose_and_repair(signals,label)

    def explore(self,max_states=100,max_depth=6,max_actions_per_state=30):
        initial=self.replay([])
        if "__replay_error__" in initial:
            raise RuntimeError("INITIAL_REPLAY_FAILED")
        q=deque([{"state":initial,"path":[],"depth":0}])
        seen={initial["hash"]}
        nodes=[];edges=[];repairs=[]

        while q and len(nodes)<max_states:
            cur=q.popleft()
            state=cur["state"]
            inspection=self.inspect("state:"+state["hash"][:12])
            signals=inspection.get("signals") or []
            rep=self.repair(signals,state["hash"])
            if rep.get("status")!="NO_FAULT":
                repairs.append({"state_hash":state["hash"],"path":cur["path"],"result":rep})

            acts=self.actions(state)[:max_actions_per_state] if cur["depth"]<max_depth else []
            nodes.append({
                "hash":state["hash"],"depth":cur["depth"],
                "control_count":len(state.get("controls",[])),
                "action_count":len(acts),
                "signals":signals,
                "path":cur["path"],
            })

            for action in acts:
                if len(nodes)+len(q)>=max_states: break
                new_path=[*cur["path"],action]
                new_state=self.replay(new_path)
                if "__replay_error__" in new_state:
                    edges.append({"from":state["hash"],"to":None,"action":action,
                                  "error":"REPLAY_ACTION_FAILED"})
                    continue
                h=new_state["hash"]
                edges.append({"from":state["hash"],"to":h,"action":action,
                              "new_state":h not in seen})
                if h not in seen:
                    seen.add(h)
                    q.append({"state":new_state,"path":new_path,"depth":cur["depth"]+1})

        summary={
            "states_discovered":len(seen),
            "states_evaluated":len(nodes),
            "edges_executed":len(edges),
            "max_depth_reached":max((n["depth"] for n in nodes),default=0),
            "controls_seen":sum(n["control_count"] for n in nodes),
            "states_with_signals":sum(1 for n in nodes if n["signals"]),
            "repairs_attempted":len(repairs),
            "repair_statuses":[x["result"].get("status") for x in repairs],
        }
        report={
            "version":VERSION,
            "created_at":datetime.now(timezone.utc).isoformat(),
            "summary":summary,
            "nodes":nodes,
            "edges":edges,
            "repairs":repairs,
            "automatic_paid":False,
            "automatic_purchase":False,
            "external_publication":False
        }
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"dual_source_state_space_{stamp}.json"
        p.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        report["report_path"]=str(p)
        return report
