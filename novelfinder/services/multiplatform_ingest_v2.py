from __future__ import annotations
import hashlib,json,re,time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

VERSION="1.1-foundation-12-multiplatform-ingest-v2"
SUPPORTED=("youtube","vimeo","tiktok","instagram","facebook","direct_url","local_file")

_HOST_RULES=(
 ("youtube",("youtube.com","youtu.be")),
 ("vimeo",("vimeo.com",)),
 ("tiktok",("tiktok.com",)),
 ("instagram",("instagram.com",)),
 ("facebook",("facebook.com","fb.watch")),
)

def detect_source(value:str|Path)->dict[str,Any]:
    raw=str(value or "").strip()
    p=Path(raw)
    if p.is_file():
        return {"version":VERSION,"kind":"local_file","supported":True,"value":raw}
    try:
        u=urlparse(raw)
    except Exception:
        u=None
    if u and u.scheme in {"http","https"} and u.netloc:
        host=(u.hostname or "").casefold()
        for kind,hosts in _HOST_RULES:
            if any(host==h or host.endswith("."+h) for h in hosts):
                return {"version":VERSION,"kind":kind,"supported":True,"value":raw}
        ext=Path(u.path).suffix.casefold()
        if ext in {".mp4",".mov",".mkv",".webm",".m4v",".avi"}:
            return {"version":VERSION,"kind":"direct_url","supported":True,"value":raw}
        return {"version":VERSION,"kind":"web_unknown","supported":False,"value":raw}
    return {"version":VERSION,"kind":"invalid","supported":False,"value":raw}

def source_policy(kind:str)->dict[str,Any]:
    k=str(kind).casefold()
    policies={
      "local_file":{"network":False,"downloader":"local","cookies_optional":False},
      "direct_url":{"network":True,"downloader":"http","cookies_optional":True},
      "youtube":{"network":True,"downloader":"yt_dlp","cookies_optional":True},
      "vimeo":{"network":True,"downloader":"yt_dlp","cookies_optional":True},
      "tiktok":{"network":True,"downloader":"yt_dlp","cookies_optional":True},
      "instagram":{"network":True,"downloader":"yt_dlp","cookies_optional":True},
      "facebook":{"network":True,"downloader":"yt_dlp","cookies_optional":True},
    }
    p=policies.get(k)
    return {"version":VERSION,"kind":k,"supported":bool(p),**(p or {})}

def normalize_request(value:str|Path,*,rights_confirmed:bool=False,
                      project_id:str="",reference_url:str="")->dict[str,Any]:
    src=detect_source(value)
    reasons=[]
    if not src["supported"]:reasons.append("unsupported_source")
    if not rights_confirmed:reasons.append("rights_not_confirmed")
    ref=str(reference_url or (src["value"] if src["kind"] not in {"local_file","invalid"} else ""))
    return {"version":VERSION,"project_id":str(project_id),"source":src,
            "policy":source_policy(src["kind"]),"rights_confirmed":bool(rights_confirmed),
            "reference_url":ref,"ready":not reasons,"reasons":reasons}

def ingest_fingerprint(request:dict[str,Any])->str:
    src=request.get("source") or {}
    value=str(src.get("value") or "")
    p=Path(value)
    local={}
    if src.get("kind")=="local_file" and p.is_file():
        s=p.stat();local={"size":s.st_size,"mtime_ns":s.st_mtime_ns}
    raw={"kind":src.get("kind"),"value":value,"local":local,"project_id":request.get("project_id")}
    return hashlib.sha256(json.dumps(raw,sort_keys=True,separators=(",",":"),default=str).encode()).hexdigest()

def ingest_checkpoint(request:dict[str,Any],*,status:str="pending",local_path:str="",
                      error:str="")->dict[str,Any]:
    return {"version":VERSION,"fingerprint":ingest_fingerprint(request),
            "project_id":request.get("project_id"),"source":request.get("source"),
            "reference_url":request.get("reference_url"),"status":str(status),
            "local_path":str(local_path),"error":str(error)[:1000],"updated_at":time.time()}

def retry_decision(kind:str,message:str,attempts:int)->dict[str,Any]:
    text=str(message or "").casefold(); attempts=max(0,int(attempts))
    if any(x in text for x in ("removed by the uploader","private video","not found","404")):
        return {"retry":False,"action":"stop_source_only"}
    if any(x in text for x in ("403","login required","cookies","sign in")):
        return {"retry":False,"action":"request_access_or_cookies"}
    if attempts>=3:return {"retry":False,"action":"manual_review"}
    if kind=="local_file":return {"retry":False,"action":"validate_local_file"}
    return {"retry":True,"action":"retry_download","backoff_seconds":min(120,10*(2**attempts))}

def platform_matrix()->dict[str,Any]:
    return {"version":VERSION,"sources":{k:source_policy(k) for k in SUPPORTED}}
