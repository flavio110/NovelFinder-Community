from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json, random, re, time
from pathlib import Path
from typing import Any

VERSION = "1.2-optimization-13-network-download-resilience"

def _http_error_status(text: str, code: int) -> bool:
    # Do not confuse digits in a URL, content ID or port with HTTP status.
    value = str(code)
    if text.strip() == value:
        return True
    return bool(re.search(r"(?:\bhttp(?:\s+(?:error|status(?:\s+code)?))?\s*[:=]?\s*|\bstatus(?:_code|\s+code)?\s*[:=]?\s*)" + value + r"(?!\d)", text))


def classify_network_error(message: str) -> dict[str, Any]:
    t = str(message or "").casefold()
    def result(category, retryable, fatal=False):
        return {"class":category,"retryable":retryable,"fatal_for_source":fatal}
    if "removed by the uploader" in t:
        return result("source_unavailable",False,True)
    if "unsupported url" in t or "no suitable extractor" in t:
        return result("unsupported_source",False)
    # Access and trust refusals are not transport failures. Never retry them
    # by changing account, certificates, client identity or access strategy.
    if any(x in t for x in ("certificate_verify_failed","certificate verify failed","certificate verification failed","self-signed certificate","hostname mismatch","certificate has expired","unable to get local issuer certificate")):
        return result("tls_certificate",False)
    if any(_http_error_status(t,c) for c in (401,403,407,451)) or any(x in t for x in ("forbidden","access denied","login required","sign in","sign-in","cookies","age restricted","age-restricted","age verification","confirm your age","age gate","not available in your country","geo-restricted","drm protected","drm-protected","captcha")):
        return result("access_or_auth",False)
    if _http_error_status(t,429) or any(x in t for x in ("too many requests","rate limit")):
        return result("rate_limit",True)
    if _http_error_status(t,404) or any(x in t for x in ("video unavailable","private video","video not found","content not found")):
        return result("source_unavailable",False,True)
    if any(x in t for x in ("ssleoferror","eof occurred in violation of protocol","ssl","tls")):
        return result("tls_transient",True)
    if any(x in t for x in ("10054","connection reset","connection aborted","remote host closed")):
        return result("connection_reset",True)
    if any(_http_error_status(t,c) for c in (502,503,504)) or any(x in t for x in ("timeout","timed out","temporarily unavailable","temporary failure in name resolution","connection refused","network is unreachable","name resolution failed","getaddrinfo failed")):
        return result("transient_network",True)
    return result("unknown",True)


def metadata_probe_retry_allowed(message: str) -> bool:
    # A short metadata retry is appropriate only for positively identified
    # transport failures. Rate limits and ambiguous failures need review.
    result = classify_network_error(message)
    return result["retryable"] and result["class"] in {"transient_network","connection_reset","tls_transient"}


def backoff_seconds(attempt: int, *, base: float=3.0, cap: float=policy_site_value('legacy.novelfinder.services.network_download_resilience_v2.backoff_seconds.cap.L24', 'site_a7ec777347b5c2c0ce53e09e'), jitter: bool=False) -> float:
    a=max(0,int(attempt))
    delay=min(float(cap),float(base)*(2**a))
    if jitter:
        delay*=random.uniform(.85,1.15)
    return round(delay,2)

def retry_decision(message: str, attempt: int, max_attempts: int=4) -> dict[str, Any]:
    c=classify_network_error(message)
    a=max(0,int(attempt))
    if not c["retryable"]:
        action={"source_unavailable":"stop_source_only","unsupported_source":"request_authorized_direct_url_or_local_file","tls_certificate":"review_certificate_trust"}.get(c["class"],"request_access_or_cookies")
        return {"retry":False,"action":action,"error_class":c["class"],"delay_seconds":0}
    if a>=max(1,int(max_attempts)):
        return {"retry":False,"action":"manual_review","error_class":c["class"],"delay_seconds":0}
    action={
        "rate_limit":"wait_and_retry",
        "tls_transient":"reconnect_clean_session",
        "connection_reset":"reconnect_clean_session",
        "transient_network":"retry_same_strategy",
        "unknown":"retry_once_then_switch_strategy",
    }.get(c["class"],"retry")
    return {"retry":True,"action":action,"error_class":c["class"],"delay_seconds":backoff_seconds(a)}

def download_strategy_plan(*, source_kind: str, cookies_browser: str="",
                           po_token_present: bool=False, direct_url: bool=False) -> list[dict[str, Any]]:
    kind=str(source_kind or "").casefold()
    rows=[]
    if direct_url or kind=="direct_url":
        rows.append({"strategy":"direct_http","requires_auth":False})
    if kind in {"youtube","vimeo","tiktok","instagram","facebook"}:
        rows.append({"strategy":"yt_dlp_default","requires_auth":False})
        if cookies_browser:
            rows.append({"strategy":"yt_dlp_cookies_browser","browser":cookies_browser,"requires_auth":True})
        if kind=="youtube" and po_token_present:
            rows.append({"strategy":"yt_dlp_po_token","requires_auth":True})
    return rows or [{"strategy":"unsupported_or_local","requires_auth":False}]

def strategy_next(*, strategies: list[dict[str, Any]], attempted: list[str]) -> dict[str, Any]:
    used={str(x) for x in attempted}
    for row in strategies:
        if str(row.get("strategy")) not in used:
            return {"available":True,"strategy":row}
    return {"available":False,"strategy":None}

def partial_download_checkpoint(*, url: str, local_path: str, bytes_done: int,
                                total_bytes: int=0, strategy: str="", status: str="partial") -> dict[str, Any]:
    done=max(0,int(bytes_done)); total=max(0,int(total_bytes))
    pct=(done/total*100) if total else None
    return {
        "version":VERSION,"url":str(url),"local_path":str(local_path),
        "bytes_done":done,"total_bytes":total,"percent":round(pct,2) if pct is not None else None,
        "strategy":str(strategy),"status":str(status),"updated_at":time.time(),
    }

def checkpoint_resume_allowed(checkpoint: dict[str, Any], *, current_url: str) -> dict[str, Any]:
    same=str(checkpoint.get("url") or "")==str(current_url)
    path=Path(str(checkpoint.get("local_path") or ""))
    exists=path.is_file()
    return {"resume":bool(same and exists and int(checkpoint.get("bytes_done") or 0)>0),
            "same_url":same,"partial_exists":exists}

def download_health(history: list[dict[str, Any]]) -> dict[str, Any]:
    total=len(history)
    ok=sum(1 for x in history if str(x.get("status") or "").casefold() in {"ok","done","complete"})
    failed=sum(1 for x in history if str(x.get("status") or "").casefold() in {"failed","error"})
    transient=sum(1 for x in history if str(x.get("error_class") or "") in {"tls_transient","connection_reset","transient_network","rate_limit"})
    return {"total":total,"ok":ok,"failed":failed,"transient":transient,
            "success_rate":round(ok/max(1,total),4)}

def source_stop_policy(message: str) -> dict[str, Any]:
    c=classify_network_error(message)
    if c["class"]=="source_unavailable":
        return {"stop_project":False,"stop_source":True,"preserve_checkpoint":True}
    return {"stop_project":False,"stop_source":False,"preserve_checkpoint":True}

def save_report(path: str|Path, data: dict[str, Any]) -> Path:
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(p)
    return p
