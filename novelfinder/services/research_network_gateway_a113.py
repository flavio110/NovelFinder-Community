from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import hashlib, ipaddress, json, socket, urllib.request, urllib.parse
from novelfinder.services.resource_evidence_resolver import open_public_http_request
from pathlib import Path
from datetime import datetime, timezone

VERSION='A1.13.12.10.13A.4.1.6-public-research-network-1'
MAX_BYTES=10*1024*1024

def _public_host(host:str)->bool:
    try:
        infos=socket.getaddrinfo(host,None)
        for info in infos:
            ip=ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return bool(infos)
    except Exception:
        return False

def fetch_public(url:str, *, method='GET', timeout=policy_site_value('legacy.novelfinder.services.research_network_gateway_a113.fetch_public.timeout.L20', 'site_2b84a9987de7b0f266a892de'), max_bytes=MAX_BYTES):
    if max_bytes is None or int(max_bytes) < 0:
        raise ValueError('RESPONSE_LIMIT_MUST_BE_NON_NEGATIVE')
    max_bytes = int(max_bytes)
    p=urllib.parse.urlparse(url)
    if p.scheme not in {'http','https'} or not p.hostname or not _public_host(p.hostname):
        raise ValueError('PUBLIC_INTERNET_URL_REQUIRED')
    method=method.upper()
    if method not in {'GET','HEAD'}: raise ValueError('READ_ONLY_NETWORK_METHOD_REQUIRED')
    req=urllib.request.Request(url,method=method,headers={'User-Agent':'NovelFinder/1.0.1 research-gateway'})
    # Shared pinned transport: validates + pins the public address and
    # re-validates redirects, so a private destination fails closed even
    # if the preliminary host check above was satisfied.
    with open_public_http_request(req, timeout, source_url=url, require_https=False) as r:
        data=b'' if method=='HEAD' else r.read(max_bytes+1)
        if len(data)>max_bytes: raise ValueError('RESPONSE_TOO_LARGE')
        headers=getattr(r,'headers',{}) or {}
        content_type=headers.get('content-type') if hasattr(headers,'get') else None
        return {'url':url,'status':getattr(r,'status',200),'content_type':content_type,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest(),'body':data}

def save_evidence(root:Path,url:str,result:dict):
    out=Path(root)/'data'/'research'/'internet_gateway'; out.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
    meta={k:v for k,v in result.items() if k!='body'}; meta['version']=VERSION; meta['created_at']=datetime.now(timezone.utc).isoformat()
    p=out/f'fetch_{stamp}.json'; p.write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8'); return p
