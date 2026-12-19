
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from pathlib import Path
from datetime import datetime, timezone
import json, os, shutil, subprocess, hashlib, time, uuid

VERSION="A1.13.12.10.13A.4.3.4"

class GlobalCapabilityBroker:
    def __init__(self, root:Path):
        self.root=Path(root).resolve()
        self.eco=self.root/"data"/"resource_intelligence"/"ecosystem"
        self.qroot=self.root/"tools"/"resource_quarantine"
        self.diag=self.root/"data"/"diagnostics"/"global_capability_broker"
        self.state=self.root/"data"/"work_control"/"global_capability_registry_434.json"
        self.diag.mkdir(parents=True,exist_ok=True)
        self.cfg=json.loads((self.root/"data"/"work_control"/"global_capability_broker_434.json").read_text(encoding="utf-8"))
        self.quarantine=json.loads((self.eco/"quarantine_latest.json").read_text(encoding="utf-8-sig"))
        self.registry=self._build_registry()
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.state,json.dumps(self.registry,ensure_ascii=False,indent=2),encoding="utf-8")

    @staticmethod
    def _slug(repo): return repo.replace("/","__")

    def _project_path(self,repo):
        return self.qroot/self._slug(repo)

    def _python(self,path):
        if path.name.casefold() == "d4vinci__scrapling":
            sidecar = self.root / "sidecars" / "scrapling" / "venv" / "Scripts" / "python.exe"
            if sidecar.is_file():
                return sidecar
        qpy=path/".venv_novelfinder"/"Scripts"/"python.exe"
        return qpy if qpy.is_file() else None

    def _package_json(self,path):
        p=path/"package.json"
        if not p.is_file(): return {}
        try: return json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception: return {}

    def _pyproject(self,path):
        p=path/"pyproject.toml"
        if not p.is_file(): return ""
        try: return p.read_text(encoding="utf-8",errors="replace")[:300000]
        except Exception: return ""

    def _discover_entrypoints(self,repo,path,inventory):
        eps=[]
        qpy=self._python(path)
        if qpy:
            # Known strategic adapter: Scrapling can be imported through its quarantine venv.
            if repo.casefold()=="d4vinci/scrapling":
                eps.append({
                    "id":"scrapling_python",
                    "kind":"python_import",
                    "command":[str(qpy),"-I","-c","from scrapling.fetchers import Fetcher; print('SCRAPLING_FETCHER_IMPORT_OK')"],
                    "capabilities":["WEB_ACQUIRE","SCRAPING"]
                })

            pyproj=self._pyproject(path).casefold()
            for hint in ("mcp","server","agent"):
                if hint in pyproj:
                    eps.append({
                        "id":"python_environment",
                        "kind":"python_env",
                        "command":[str(qpy),"-m","pip","check"],
                        "capabilities":["MCP_BRIDGE"] if "mcp" in pyproj else ["AGENT"]
                    })
                    break

        pj=self._package_json(path)
        if pj:
            bins=pj.get("bin") or {}
            if isinstance(bins,str):
                bins={pj.get("name","package"):bins}
            if isinstance(bins,dict):
                npm_root=path/"node_modules"/".bin"
                for name in list(bins)[:12]:
                    for candidate in (npm_root/(name+".cmd"), npm_root/name):
                        if candidate.exists():
                            eps.append({
                                "id":"node_bin:"+name,
                                "kind":"node_cli",
                                "command":[str(candidate),"--help"],
                                "capabilities":["MCP_BRIDGE"] if "mcp" in (repo+" "+name).casefold() else ["AGENT"]
                            })
                            break

        return eps

    def _build_registry(self):
        rows=[]
        for r in self.quarantine.get("results",[]):
            decision=r.get("decision")
            repo=r.get("repo")
            if not repo: continue
            path=Path(r.get("path") or self._project_path(repo))
            entrypoints=self._discover_entrypoints(repo,path,r.get("inventory") or {})
            caps=[]
            for cap,providers in self.cfg.get("global_capabilities",{}).items():
                if repo in providers: caps.append(cap)
            rows.append({
                "provider":repo,
                "decision":decision,
                "score":r.get("score"),
                "path":str(path),
                "exists":path.is_dir(),
                "inventory":r.get("inventory") or {},
                "entrypoints":entrypoints,
                "capabilities":sorted(set(caps + [c for e in entrypoints for c in e.get("capabilities",[])])),
                "global_enabled":decision=="ACTIVATE",
                "keep_isolated":decision=="KEEP_ISOLATED"
            })

        # Built-in already-proven providers.
        rows.extend([
            {"provider":"chrome-devtools","decision":"BUILTIN","score":1.0,"path":"",
             "exists":True,"entrypoints":[],"capabilities":["BROWSER_CONTROL"],"global_enabled":True},
            {"provider":"ollama","decision":"BUILTIN","score":1.0,"path":"",
             "exists":True,"entrypoints":[],"capabilities":["LOCAL_REASONING"],"global_enabled":True},
            {"provider":"codex-solo","decision":"BUILTIN","score":1.0,"path":"",
             "exists":True,"entrypoints":[],"capabilities":["CODE_REPAIR"],"global_enabled":True},
            {"provider":"code-graph","decision":"BUILTIN","score":1.0,"path":"",
             "exists":True,"entrypoints":[],"capabilities":["CODE_REPAIR","CODE_MEMORY"],"global_enabled":True},
            {"provider":"arise","decision":"BUILTIN","score":1.0,"path":"",
             "exists":True,"entrypoints":[],"capabilities":["CODE_REPAIR","CODE_MEMORY"],"global_enabled":True}
        ])
        return {
            "version":VERSION,
            "created_at":datetime.now(timezone.utc).isoformat(),
            "providers":rows,
            "automatic_paid_purchase":False,
            "main_venv_mutation":False
        }

    def providers_for(self,capability):
        rows=[x for x in self.registry["providers"]
              if x.get("global_enabled") and capability in x.get("capabilities",[])]
        rows.sort(key=lambda x:(-float(x.get("score") or 0),x["provider"].casefold()))
        return rows

    def _run(self,cmd,cwd=None,timeout=2.0):
        t=time.monotonic()
        try:
            p=subprocess.run(cmd,cwd=cwd or self.root,capture_output=True,text=True,
                             encoding="utf-8",errors="replace",timeout=timeout)
            return {
                "ok":p.returncode==0,"returncode":p.returncode,
                "stdout_tail":(p.stdout or "")[-8000:],
                "stderr_tail":(p.stderr or "")[-8000:],
                "seconds":round(time.monotonic()-t,3)
            }
        except subprocess.TimeoutExpired as e:
            return {"ok":False,"timeout":True,"seconds":round(time.monotonic()-t,3),
                    "stdout_tail":str(e.stdout or "")[-3000:],
                    "stderr_tail":str(e.stderr or "")[-3000:]}
        except Exception as e:
            return {"ok":False,"error":type(e).__name__+":"+str(e),
                    "seconds":round(time.monotonic()-t,3)}

    def health_provider(self,provider):
        row=next((x for x in self.registry["providers"] if x["provider"]==provider),None)
        if not row: return {"provider":provider,"ok":False,"reason":"UNKNOWN_PROVIDER"}
        if row.get("decision")=="BUILTIN":
            return {"provider":provider,"ok":True,"mode":"builtin_proven"}
        if not row.get("exists"):
            return {"provider":provider,"ok":False,"reason":"QUARANTINE_PATH_MISSING"}

        checks=[]
        for ep in row.get("entrypoints",[])[:6]:
            checks.append({"entrypoint":ep["id"],
                           "result":self._run(ep["command"],cwd=row["path"],timeout=60)})
        if not checks:
            # Static activation can still be globally discoverable, but not executable yet.
            return {"provider":provider,"ok":True,"mode":"static_registry_only","checks":[]}
        return {"provider":provider,
                "ok":all(x["result"].get("ok") for x in checks),
                "mode":"isolated_entrypoint",
                "checks":checks}

    def health_all(self):
        results=[self.health_provider(x["provider"]) for x in self.registry["providers"]
                 if x.get("global_enabled")]
        return {
            "providers_checked":len(results),
            "healthy":sum(1 for x in results if x.get("ok")),
            "unhealthy":sum(1 for x in results if not x.get("ok")),
            "results":results
        }

    def select(self,capability):
        rows=self.providers_for(capability)
        if not rows:
            return {"status":"NO_PROVIDER","capability":capability}
        tested=[]
        for row in rows:
            h=self.health_provider(row["provider"])
            tested.append(h)
            if h.get("ok"):
                return {
                    "status":"SELECTED",
                    "capability":capability,
                    "provider":row["provider"],
                    "score":row.get("score"),
                    "health":h
                }
        return {"status":"NO_HEALTHY_PROVIDER","capability":capability,"tested":tested}

    def invoke_entrypoint(self,provider,entrypoint_id,args=None,timeout=2.0):
        args=[str(x) for x in (args or [])]
        row=next((x for x in self.registry["providers"]
                  if x["provider"]==provider and x.get("global_enabled")),None)
        if not row: return {"status":"PROVIDER_NOT_ENABLED"}
        ep=next((x for x in row.get("entrypoints",[]) if x["id"]==entrypoint_id),None)
        if not ep: return {"status":"ENTRYPOINT_NOT_FOUND"}
        # First activation wave only exposes the validated base command; arbitrary external
        # commitment actions are not generated by the broker.
        cmd=[*ep["command"],*args]
        result=self._run(cmd,cwd=row["path"],timeout=timeout)
        receipt={
            "version":VERSION,"receipt_id":uuid.uuid4().hex,
            "created_at":datetime.now(timezone.utc).isoformat(),
            "provider":provider,"entrypoint":entrypoint_id,
            "command":cmd,"result":result,
            "automatic_paid_purchase":False,"external_publication":False
        }
        rp=self.diag/(datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")+"_"+receipt["receipt_id"]+".json")
        rp.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
        receipt["receipt_path"]=str(rp)
        return receipt
