
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from pathlib import Path
from datetime import datetime, timezone
import json, hashlib, math, re, time, urllib.request, urllib.error

VERSION="A1.13.12.10.13A.4.3.2"

CAP_TERMS={}

class RateLimitAwareResourceValidator:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.eco=self.root/"data"/"resource_intelligence"/"ecosystem"
        self.out=self.root/"data"/"diagnostics"/"resource_candidate_validator"
        self.cache=self.eco/"readme_cache"
        self.cache.mkdir(parents=True,exist_ok=True)
        self.previous=self._load(self.eco/"validated_latest.json")
        self.scan=self._load(self.eco/"latest.json")

    def _load(self,p):
        if not p.is_file(): raise RuntimeError("MISSING_REQUIRED_FILE:"+str(p))
        return json.loads(p.read_text(encoding="utf-8-sig"))

    @staticmethod
    def _repo(s):
        s=str(s or "").strip().strip("/")
        s=re.sub(r"\.git$","",s,flags=re.I)
        p=s.split("/")
        if len(p)!=2:return ""
        if not all(re.fullmatch(r"[\w.-]+",x or "") for x in p):return ""
        return s

    def candidates(self):
        repos=set()
        for s in self.scan.get("sources",[]):
            r=self._repo(s.get("repo"))
            if r:repos.add(r)
        for r in self.scan.get("discovered_repositories",[]):
            r=self._repo(r)
            if r:repos.add(r)
        old={x["repo"]:x for x in self.previous.get("all_candidates",[]) if x.get("repo")}
        rows=[]
        for r in sorted(repos):
            prev=old.get(r,{})
            rows.append({
              "repo":r,
              "previous":prev,
              "previous_utility":float(prev.get("utility") or 0),
              "metadata_probed":bool(prev.get("metadata_probed"))
            })
        rows.sort(key=lambda x:(not x["metadata_probed"],-x["previous_utility"],x["repo"].casefold()))
        return rows

    def readme(self,repo,timeout=2.0):
        cp=self.cache/(repo.replace("/","__")+".json")
        if cp.is_file():
            try:
                o=json.loads(cp.read_text(encoding="utf-8"))
                if time.time()-o.get("_cached_at",0)<7*86400:
                    o["_cache_hit"]=True
                    return o
            except Exception:pass
        attempts=[
            f"https://raw.githubusercontent.com/{repo}/HEAD/README.md",
            f"https://raw.githubusercontent.com/{repo}/main/README.md",
            f"https://raw.githubusercontent.com/{repo}/master/README.md",
            f"https://raw.githubusercontent.com/{repo}/HEAD/readme.md"
        ]
        last=""
        for url in attempts:
            try:
                req=urllib.request.Request(url,headers={"User-Agent":"NovelFinder-Resource-Validator/4.3.2"})
                with urllib.request.urlopen(req,timeout=timeout) as resp:
                    raw=resp.read(1_200_000).decode("utf-8","replace")
                o={"ok":True,"url":url,"text":raw[:1_000_000],"_cached_at":time.time()}
                cp.write_text(json.dumps(o,ensure_ascii=False),encoding="utf-8")
                return o
            except Exception as e:
                last=type(e).__name__+":"+str(e)
        return {"ok":False,"error":last}

    def infer_caps(self,repo,text):
        low=(repo+"\n"+(text or "")[:200000]).casefold()
        out=[]
        for cap,terms in CAP_TERMS.items():
            if any(t.casefold() in low for t in terms):out.append(cap)
        return sorted(out)

    def readme_score(self,text,caps):
        if not text:return 0.0
        low=text.casefold()
        signals=0.0
        for term,w in {
          "install":.08,"quickstart":.07,"api":.08,"mcp":.10,"docker":.07,
          "windows":.05,"python":.05,"cli":.05,"license":.04,"tests":.04,
          "agent":.06,"scrap":.07,"search":.05,"ollama":.06
        }.items():
            if term in low:signals+=w
        signals += min(.20,len(caps)*.025)
        if "archived" in low[:5000]:signals-=.10
        return round(max(0,min(1,.28+signals)),6)

    def decision(self,row,caps,rs):
        prev=row["previous"]
        if prev.get("archived") is True or prev.get("disabled") is True:
            return "IGNORE"
        # Preserve strong evidence from 4.3.1.
        if row["metadata_probed"]:
            d=prev.get("decision")
            if d and d!="IGNORE":
                return d
            u=max(float(prev.get("utility") or 0),rs)
            if u>=.72 and any(x in caps for x in ("SCRAPING","BROWSER","CODING_AGENT","WORKFLOW","LLM")):
                return "ISOLATED_ADAPTER"
            if u>=.62:return "KNOWLEDGE_SOURCE"
            if u>=.50:return "ARCHITECTURE_REFERENCE"
            if u>=.40:return "QUARANTINE_TEST"
            return "IGNORE"
        # Critical fix: lack of GitHub API metadata is not negative evidence.
        if rs>=.72 and any(x in caps for x in ("SCRAPING","BROWSER","CODING_AGENT","WORKFLOW","LLM","MCP")):
            return "QUARANTINE_TEST"
        if rs>=.58 and caps:
            return "ARCHITECTURE_REFERENCE"
        return "PENDING_METADATA"

    def run(self,max_readmes=180):
        rows=self.candidates()
        # Prioritize unprobed candidates with highest prior heuristic/utility.
        unprobed=[x for x in rows if not x["metadata_probed"]]
        unprobed.sort(key=lambda x:(-x["previous_utility"],x["repo"].casefold()))
        targets={x["repo"] for x in unprobed[:max_readmes]}

        out=[]
        for row in rows:
            rd={"ok":False}
            if row["repo"] in targets:
                rd=self.readme(row["repo"])
            text=rd.get("text","") if rd.get("ok") else ""
            caps=policy_dynamic_value('dyn_5365486bae40ef9002f09c6e', self.infer_caps(row["repo"],text))
            rs=self.readme_score(text,caps) if text else 0.0
            d=self.decision(row,caps,rs)
            out.append({
              "repo":row["repo"],
              "metadata_probed":row["metadata_probed"],
              "readme_probed":row["repo"] in targets,
              "readme_ok":bool(rd.get("ok")),
              "capabilities":caps,
              "previous_utility":row["previous_utility"],
              "readme_score":rs,
              "decision":d,
              "previous_decision":row["previous"].get("decision"),
              "stars":row["previous"].get("stars"),
              "language":row["previous"].get("language"),
              "license":row["previous"].get("license")
            })

        priority={"USE_DIRECT":0,"ISOLATED_ADAPTER":1,"KNOWLEDGE_SOURCE":2,
                  "QUARANTINE_TEST":3,"ARCHITECTURE_REFERENCE":4,
                  "PENDING_METADATA":5,"IGNORE":6}
        out.sort(key=lambda x:(priority.get(x["decision"],9),-max(x["readme_score"],x["previous_utility"]),x["repo"].casefold()))
        counts={}
        for x in out:counts[x["decision"]]=counts.get(x["decision"],0)+1

        report={
          "version":VERSION,
          "created_at":datetime.now(timezone.utc).isoformat(),
          "input_candidates":len(out),
          "readme_probes_requested":len(targets),
          "readme_probes_succeeded":sum(1 for x in out if x["readme_ok"]),
          "metadata_already_available":sum(1 for x in out if x["metadata_probed"]),
          "decision_counts":counts,
          "top_candidates":out[:100],
          "all_candidates":out,
          "critical_rule":"UNPROBED_IS_NOT_IGNORE",
          "automatic_paid_purchase":False,
          "main_venv_mutation":False,
          "external_publication":False
        }
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"rate_limit_aware_{stamp}.json"
        p.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.eco/"validated_432_latest.json",json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        report["report_path"]=str(p)
        return report
