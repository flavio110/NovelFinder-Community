from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
import json,time,hashlib
from pathlib import Path
from typing import Any,Iterable

VERSION="1.1-foundation-13-connector-health-v2"

def connector_record(name:str,*,configured:bool=False,authenticated:bool=False,
                     reachable:bool=False,capabilities:Iterable[str]|None=None,
                     error:str="")->dict[str,Any]:
    caps=sorted({str(x) for x in (capabilities or []) if str(x).strip()})
    healthy=bool(configured and authenticated and reachable)
    return {"name":str(name).casefold(),"configured":bool(configured),
            "authenticated":bool(authenticated),"reachable":bool(reachable),
            "healthy":healthy,"capabilities":caps,"error":str(error)[:1000]}

def connector_action(record:dict[str,Any])->dict[str,Any]:
    if not record.get("configured"):return {"action":"configure","ready":False}
    if not record.get("authenticated"):return {"action":"authenticate","ready":False}
    if not record.get("reachable"):return {"action":"retry_connectivity","ready":False}
    return {"action":"use","ready":True}

def route_source(source_kind:str,connectors:dict[str,dict[str,Any]])->dict[str,Any]:
    kind=str(source_kind).casefold()
    preferred={
      "youtube":["youtube","yt_dlp"],"vimeo":["vimeo","yt_dlp"],
      "tiktok":["tiktok","yt_dlp"],"instagram":["instagram","yt_dlp"],
      "facebook":["facebook","yt_dlp"],"direct_url":["http"],"local_file":["local"]
    }.get(kind,[])
    for name in preferred:
        rec=connectors.get(name) or {}
        if connector_action(rec).get("ready"):
            return {"version":VERSION,"source_kind":kind,"connector":name,"ready":True}
    return {"version":VERSION,"source_kind":kind,"connector":None,"ready":False,
            "reason":"no_healthy_connector","candidates":preferred}

def route_publish(platform:str,connectors:dict[str,dict[str,Any]])->dict[str,Any]:
    name=str(platform).casefold();rec=connectors.get(name) or {}
    action=connector_action(rec)
    return {"version":VERSION,"platform":name,"connector":name if action["ready"] else None,
            "ready":action["ready"],"action":action["action"]}

def health_matrix(connectors:dict[str,dict[str,Any]])->dict[str,Any]:
    rows=[]
    for name in sorted(connectors):
        rec=dict(connectors[name]);rec.setdefault("name",name)
        rows.append({**rec,"next":connector_action(rec)})
    return {"version":VERSION,"timestamp":time.time(),"connectors":rows,
            "healthy":sum(1 for x in rows if x.get("healthy")),
            "total":len(rows)}

def safe_secret_view(value:str)->str:
    raw=str(value or "")
    if not raw:return ""
    if len(raw)<=8:return "*"*len(raw)
    return raw[:3]+"*"*(len(raw)-7)+raw[-4:]

def failure_policy(message:str,attempts:int=0)->dict[str,Any]:
    text=str(message or "").casefold();attempts=max(0,int(attempts))
    if any(x in text for x in ("401","unauthorized","invalid token","token expired")):
        return {"retry":False,"action":"reauthenticate"}
    if any(x in text for x in ("403","forbidden","access denied")):
        return {"retry":False,"action":"review_permissions"}
    if any(x in text for x in ("429","too many requests","rate limit")):
        return {"retry":attempts<4,"action":"backoff","backoff_seconds":min(900,30*(2**attempts))}
    if attempts>=3:return {"retry":False,"action":"manual_review"}
    return {"retry":True,"action":"retry","backoff_seconds":min(120,10*(2**attempts))}

def capability_gate(record:dict[str,Any],capability:str)->dict[str,Any]:
    ready=connector_action(record)["ready"]
    allowed=policy_dynamic_value('dyn_8a2137ed5c6aa8f17ef8bb08', ready and str(capability) in set(record.get("capabilities") or []))
    return {"allowed":allowed,"reason":"" if allowed else ("connector_not_ready" if not ready else "capability_missing")}

def audit_id(data:Any)->str:
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":"),default=str).encode()).hexdigest()[:20]
