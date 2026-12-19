
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from pathlib import Path
from datetime import datetime, timezone
import json, hashlib, math, os, re, time, urllib.request, urllib.error

VERSION="A1.13.12.10.13A.4.3.1"

class ResourceCandidateValidator:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.eco=self.root/"data"/"resource_intelligence"/"ecosystem"
        self.cache=self.eco/"github_cache"
        self.out=self.root/"data"/"diagnostics"/"resource_candidate_validator"
        self.cache.mkdir(parents=True,exist_ok=True);self.out.mkdir(parents=True,exist_ok=True)
        tax=self.root/"data"/"work_control"/"resource_capability_taxonomy_431.json"
        self.tax=json.loads(tax.read_text(encoding="utf-8"))

    def latest_scan(self):
        p=self.eco/"latest.json"
        if not p.is_file():
            raise RuntimeError("RESOURCE_ECOSYSTEM_430_LATEST_MISSING")
        return json.loads(p.read_text(encoding="utf-8-sig"))

    @staticmethod
    def normalize_repo(repo):
        s=str(repo or "").strip().strip("/")
        s=re.sub(r"\.git$","",s,flags=re.I)
        parts=s.split("/")
        if len(parts)!=2:return ""
        owner,name=parts
        if not owner or not name:return ""
        if not re.fullmatch(r"[\w.-]+",owner) or not re.fullmatch(r"[\w.-]+",name):return ""
        return owner+"/"+name

    def infer_capabilities(self,repo,description=""):
        text=(repo+" "+(description or "")).casefold()
        caps=[]
        for cap,terms in self.tax["capabilities"].items():
            if any(t.casefold() in text for t in terms):
                caps.append(cap)
        return sorted(set(caps))

    def _cache_file(self,repo):
        return self.cache/(repo.replace("/","__")+".json")

    def github_meta(self,repo,timeout=2.0):
        cp=self._cache_file(repo)
        if cp.is_file():
            try:
                obj=json.loads(cp.read_text(encoding="utf-8"))
                if time.time()-obj.get("_cached_at",0)<7*86400:
                    obj["_cache_hit"]=True
                    return obj
            except Exception:pass
        url="https://api.github.com/repos/"+repo
        req=urllib.request.Request(url,headers={
            "User-Agent":"NovelFinder-Resource-Validator/4.3.1",
            "Accept":"application/vnd.github+json"
        })
        try:
            with urllib.request.urlopen(req,timeout=timeout) as r:
                raw=r.read(1_000_000).decode("utf-8","replace")
                obj=json.loads(raw)
                obj["_http_status"]=getattr(r,"status",200)
                obj["_rate_remaining"]=r.headers.get("X-RateLimit-Remaining")
        except urllib.error.HTTPError as e:
            return {"_error":"HTTP_"+str(e.code),"_rate_remaining":e.headers.get("X-RateLimit-Remaining")}
        except Exception as e:
            return {"_error":type(e).__name__+":"+str(e)}
        obj["_cached_at"]=time.time()
        try:cp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf-8")
        except Exception:pass
        return obj

    def heuristic_score(self,repo):
        low=repo.casefold()
        bonus=0.0
        for term,w in {
            "mcp":.13,"scrap":.14,"crawler":.10,"agent":.10,"llm":.10,"ollama":.14,
            "rag":.08,"search":.09,"browser":.10,"code":.05,"api":.06,"free":.05,
            "whisper":.08,"tts":.08,"translation":.07,"video":.05,"workflow":.06
        }.items():
            if term in low: bonus+=w
        return min(1.0,.28+bonus)

    def metadata_score(self,m):
        if not isinstance(m,dict) or m.get("_error"):return .0
        stars=float(m.get("stargazers_count") or 0)
        forks=float(m.get("forks_count") or 0)
        archived=bool(m.get("archived"))
        disabled=policy_dynamic_value('dyn_f30d84aa21998881f84e2cf3', bool(m.get("disabled")))
        has_desc=bool(m.get("description"))
        license_ok=bool((m.get("license") or {}).get("spdx_id"))
        activity=.0
        pushed=str(m.get("pushed_at") or "")
        if pushed:
            try:
                dt=datetime.fromisoformat(pushed.replace("Z","+00:00"))
                days=max(0,(datetime.now(timezone.utc)-dt).days)
                activity=max(0.0,1.0-days/1095.0)
            except Exception:pass
        popularity=min(1.0,math.log10(stars+1)/5.0)
        fork_score=min(1.0,math.log10(forks+1)/4.0)
        score=.36*popularity+.16*fork_score+.28*activity+.10*float(has_desc)+.10*float(license_ok)
        if archived:score*=.35
        if disabled:score*=.10
        return max(0.0,min(1.0,score))

    def utility(self,heur,meta,caps):
        novelty=min(1.0,len(caps)/5.0)
        strategic=1.0 if any(x in caps for x in ("SCRAPING","MCP","CODING_AGENT","SEARCH","LLM","RAG","BROWSER")) else .45
        return round(max(0,min(1,.30*heur+.38*meta+.17*novelty+.15*strategic)),6)

    def decision(self,u,caps,meta):
        th=self.tax["decision_thresholds"]
        if meta.get("archived") or meta.get("disabled"):return "IGNORE"
        if u>=th["USE_DIRECT"] and any(x in caps for x in ("API","MCP","SEARCH")):return "USE_DIRECT"
        if u>=th["ISOLATED_ADAPTER"] and any(x in caps for x in ("SCRAPING","BROWSER","CODING_AGENT","WORKFLOW","LLM")):return "ISOLATED_ADAPTER"
        if u>=th["KNOWLEDGE_SOURCE"]:return "KNOWLEDGE_SOURCE"
        if u>=th["ARCHITECTURE_REFERENCE"]:return "ARCHITECTURE_REFERENCE"
        if u>=th["QUARANTINE_TEST"]:return "QUARANTINE_TEST"
        return "IGNORE"

    def run(self,network=False,max_probes=55):
        scan=self.latest_scan()
        seeds=[self.normalize_repo(x.get("repo")) for x in scan.get("sources",[]) if x.get("repo")]
        disc=[self.normalize_repo(x) for x in scan.get("discovered_repositories",[])]
        repos=sorted({x for x in seeds+disc if x})
        base=[{"repo":r,"heuristic":self.heuristic_score(r)} for r in repos]
        base.sort(key=lambda x:(-x["heuristic"],x["repo"].casefold()))

        probes={}
        rate_limited=False
        if network:
            for row in base[:max_probes]:
                meta=self.github_meta(row["repo"])
                probes[row["repo"]]=meta
                remaining=meta.get("_rate_remaining")
                if meta.get("_error") in ("HTTP_403","HTTP_429") or remaining=="0":
                    rate_limited=True
                    break

        results=[]
        for row in base:
            r=row["repo"];m=probes.get(r,{})
            desc=str(m.get("description") or "")
            caps=self.infer_capabilities(r,desc)
            ms=self.metadata_score(m)
            u=self.utility(row["heuristic"],ms,caps)
            results.append({
                "repo":r,"capabilities":caps,"heuristic_score":row["heuristic"],
                "metadata_score":round(ms,6),"utility":u,
                "decision":self.decision(u,caps,m),
                "metadata_probed":bool(m),
                "stars":m.get("stargazers_count"),"forks":m.get("forks_count"),
                "language":m.get("language"),"license":(m.get("license") or {}).get("spdx_id"),
                "archived":m.get("archived"),"pushed_at":m.get("pushed_at"),
                "description":desc[:500]
            })
        results.sort(key=lambda x:(-x["utility"],x["repo"].casefold()))
        counts={}
        cap_counts={}
        for x in results:
            counts[x["decision"]]=counts.get(x["decision"],0)+1
            for c in x["capabilities"]:cap_counts[c]=policy_dynamic_value('dyn_8b5755f5b50b26e3f74158ae', cap_counts.get(c,0)+1)
        graph={
            "version":VERSION,"created_at":datetime.now(timezone.utc).isoformat(),
            "input_candidates":len(repos),"metadata_probes":sum(1 for x in results if x["metadata_probed"]),
            "rate_limited":rate_limited,"decision_counts":counts,"capability_counts":cap_counts,
            "top_candidates":results[:100],"all_candidates":results,
            "automatic_paid_purchase":False,"main_venv_mutation":False,
            "external_publication":False
        }
        raw=json.dumps(graph,ensure_ascii=False,sort_keys=True)
        graph["graph_sha256"]=hashlib.sha256(raw.encode("utf-8")).hexdigest()
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"candidate_validation_{stamp}.json"
        p.write_text(json.dumps(graph,ensure_ascii=False,indent=2),encoding="utf-8")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.eco/"validated_latest.json",json.dumps(graph,ensure_ascii=False,indent=2),encoding="utf-8")
        graph["report_path"]=str(p)
        return graph
