
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from pathlib import Path
from datetime import datetime,timezone
import json,os,shutil,subprocess,time,urllib.request,urllib.error

VERSION="A1.13.12.10.13A.5.5.3.2"

DEFAULT_CONFIG = {
    "ollama": {
        "base_url": "http://127.0.0.1:11434",
        "health_timeout_seconds": 3.0,
        "startup_wait_seconds": 20.0,
        "inference_timeout_seconds": 60.0,
        "auto_start": True,
        "preferred_models": [
            "qwen3.5-codex:2b",
            "qwen3.5:2b",
            "qwen2.5:0.5b-instruct",
        ],
        "routes": ["/api/chat", "/api/generate"],
    }
}

def _load_config(root: Path) -> dict:
    path = root / "data/work_control/a5531_local_ai_provider.json"
    config = json.loads(json.dumps(DEFAULT_CONFIG))
    if not path.is_file():
        return config
    try:
        loaded = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return config
    if not isinstance(loaded, dict):
        return config
    external = loaded.get("ollama")
    if isinstance(external, dict):
        config["ollama"].update(external)
    return config

class LocalAIProviderRecoveryRouter:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=_load_config(self.root)
        self.base=self.cfg["ollama"]["base_url"].rstrip("/")
        self.out=self.root/"data/engineering_nervous_system/provider_recovery"
        self.out.mkdir(parents=True,exist_ok=True)

    def _json(self,url,payload=None,timeout=2.0):
        data=None
        headers={}
        method="GET"
        if payload is not None:
            data=json.dumps(payload).encode("utf-8")
            headers={"Content-Type":"application/json"}
            method="POST"
        req=urllib.request.Request(url,data=data,headers=headers,method=method)
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        with opener.open(req,timeout=timeout) as r:
            raw=r.read().decode("utf-8","replace")
            return int(getattr(r,"status",200)),json.loads(raw)

    def tags(self):
        try:
            status,obj=self._json(self.base+"/api/tags",timeout=float(self.cfg["ollama"]["health_timeout_seconds"]))
            models=[]
            for item in obj.get("models") or []:
                name=str(item.get("name") or item.get("model") or "").strip()
                if name:models.append(name)
            return {"ok":status==200,"status":status,"models":models}
        except Exception as e:
            return {"ok":False,"error":type(e).__name__+":"+str(e),"models":[]}

    def _find_ollama(self):
        candidates=[]
        w=shutil.which("ollama")
        if w:candidates.append(Path(w))
        local=os.environ.get("LOCALAPPDATA","")
        program=policy_dynamic_value('dyn_ee06b315eeb7e3d0367a2cde', os.environ.get("PROGRAMFILES",""))
        if local:
            candidates += [
              Path(local)/"Programs/Ollama/ollama.exe",
              Path(local)/"Ollama/ollama.exe",
            ]
        if program:
            candidates.append(Path(program)/"Ollama/ollama.exe")
        for p in candidates:
            if p.is_file():return p
        return None

    def ensure_running(self):
        before=self.tags()
        if before.get("ok"):
            return {"status":"ALREADY_RUNNING","before":before,"after":before}
        if not self.cfg["ollama"].get("auto_start"):
            return {"status":"UNAVAILABLE_AUTO_START_DISABLED","before":before}
        exe=self._find_ollama()
        if exe is None:
            return {"status":"OLLAMA_EXECUTABLE_NOT_FOUND","before":before}
        try:
            flags=0
            if os.name=="nt":
                flags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0)|getattr(subprocess,"DETACHED_PROCESS",0)
            subprocess.Popen([str(exe),"serve"],cwd=str(self.root),
                             stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                             creationflags=flags)
        except Exception as e:
            return {"status":"START_FAILED","before":before,"error":type(e).__name__+":"+str(e),
                    "executable":str(exe)}
        deadline=time.time()+float(self.cfg["ollama"]["startup_wait_seconds"])
        last=None
        while time.time()<deadline:
            last=self.tags()
            if last.get("ok"):
                return {"status":"STARTED","before":before,"after":last,"executable":str(exe)}
            time.sleep(1.0)
        return {"status":"START_TIMEOUT","before":before,"after":last,"executable":str(exe)}

    def choose_models(self,installed):
        installed=list(dict.fromkeys(str(x) for x in installed if x))
        pref=self.cfg["ollama"]["preferred_models"]
        out=[]
        for p in pref:
            if p in installed and p not in out:out.append(p)
        for x in installed:
            if "qwen3" in x.casefold() and x not in out:out.append(x)
        for x in installed:
            if x not in out:out.append(x)
        return out

    def _chat(self,model,prompt):
        return self._json(self.base+"/api/chat",{
          "model":model,
          "messages":[{"role":"user","content":prompt}],
          "stream":False,
          "format":"json",
          "think":False,
          "options":{"temperature":0}
        },timeout=float(self.cfg["ollama"]["inference_timeout_seconds"]))

    def _generate(self,model,prompt):
        return self._json(self.base+"/api/generate",{
          "model":model,
          "prompt":prompt,
          "stream":False,
          "format":"json",
          "think":False,
          "options":{"temperature":0}
        },timeout=float(self.cfg["ollama"]["inference_timeout_seconds"]))

    def infer_json(self,prompt):
        recovery=self.ensure_running()
        tags=(recovery.get("after") or recovery.get("before") or {})
        if not tags.get("ok"):
            return {"ok":False,"status":"PROVIDER_UNAVAILABLE","recovery":recovery,"attempts":[]}
        models=self.choose_models(tags.get("models") or [])
        if not models:
            return {"ok":False,"status":"NO_INSTALLED_MODELS","recovery":recovery,"attempts":[]}
        attempts=[]
        for model in models:
            for route in self.cfg["ollama"]["routes"]:
                try:
                    if route=="/api/chat":
                        status,obj=self._chat(model,prompt)
                        raw=str(((obj.get("message") or {}).get("content")) or "").strip()
                    else:
                        status,obj=self._generate(model,prompt)
                        raw=str(obj.get("response") or "").strip()
                    if status!=200:
                        attempts.append({"model":model,"route":route,"ok":False,"error":"HTTP_"+str(status)})
                        continue
                    proposal=json.loads(raw)
                    attempts.append({"model":model,"route":route,"ok":True})
                    return {"ok":True,"status":"PASS","model":model,"route":route,
                            "proposal":proposal,"attempts":attempts,"recovery":recovery}
                except Exception as e:
                    attempts.append({"model":model,"route":route,"ok":False,
                                     "error":type(e).__name__+":"+str(e)})
        return {"ok":False,"status":"ALL_LOCAL_ROUTES_FAILED","attempts":attempts,"recovery":recovery}

    def health_report(self):
        recovery=self.ensure_running()
        tags=(recovery.get("after") or recovery.get("before") or {})
        rep={
          "version":VERSION,
          "at":datetime.now(timezone.utc).isoformat(),
          "recovery":recovery,
          "installed_models":tags.get("models") or [],
          "selected_order":self.choose_models(tags.get("models") or []),
          "automatic_paid_purchase":False,
          "automatic_remote_inference":False
        }
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"provider_health_{stamp}.json"
        p.write_text(json.dumps(rep,ensure_ascii=False,indent=2),encoding="utf-8")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.out/"latest.json",json.dumps(rep,ensure_ascii=False,indent=2),encoding="utf-8")
        rep["report_path"]=str(p)
        return rep
