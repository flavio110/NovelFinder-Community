
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from pathlib import Path
from datetime import datetime, timezone
import json, math, re, hashlib, urllib.request

VERSION="A1.13.12.10.13A.4.3.0"

class ResourceEcosystemIntelligence:
    def __init__(self, root:Path):
        self.root=Path(root).resolve()
        self.work=self.root/"data"/"resource_intelligence"/"ecosystem"
        self.diag=self.root/"data"/"diagnostics"/"resource_ecosystem_intelligence"
        self.work.mkdir(parents=True,exist_ok=True); self.diag.mkdir(parents=True,exist_ok=True)
        cfg=self.root/"data"/"work_control"/"resource_ecosystem_sources_430.json"
        self.config=json.loads(cfg.read_text(encoding="utf-8"))

    @staticmethod
    def utility(capability, reliability, freshness, local_bonus, free_bonus, integration, cost, risk, redundancy):
        # bounded weighted utility; all inputs normalized 0..1
        gain=.24*capability+.16*reliability+.10*freshness+.14*local_bonus+.12*free_bonus+.14*integration
        penalty=.04*cost+.04*risk+.02*redundancy
        return round(max(0.0,min(1.0,gain-penalty)),6)

    def classify(self, source):
        kind=source["kind"]
        modes={
          "meta_catalog":["DISCOVER","INDEX"],
          "api_catalog":["DISCOVER","INDEX","PROBE_METADATA"],
          "free_service_catalog":["DISCOVER","INDEX","COST_MODEL"],
          "web_acquisition_engine":["REFERENCE","ISOLATED_ADAPTER_CANDIDATE"],
          "local_model_runtime":["EXISTING_RUNTIME","MODEL_BROKER"],
          "agent_workflow_reference":["REFERENCE","PATTERN_MINING"],
          "mcp_catalog":["DISCOVER","INDEX","MCP_CANDIDATE"],
          "agent_pattern_catalog":["REFERENCE","PATTERN_MINING"],
          "coding_agent_reference":["REFERENCE","CAPABILITY_GAP_ANALYSIS"],
          "design_reference":["REFERENCE"],
          "unresolved":["HUMAN_RESOLUTION_REQUIRED"]
        }
        return modes.get(kind,["REFERENCE"])

    def seed_graph(self):
        nodes=[]
        for s in self.config["sources"]:
            local=1.0 if s["kind"]=="local_model_runtime" else .35
            free=.95 if s["kind"] in {"meta_catalog","api_catalog","free_service_catalog","mcp_catalog","agent_pattern_catalog"} else .65
            capability=s["priority"]
            u=self.utility(capability,.75,.80,local,free,.75,.10,.15,.20)
            nodes.append({**s,"actions":self.classify(s),"utility":u,
                          "authority":"DISCOVERY" if s["kind"]!="unresolved" else "NONE"})
        return nodes

    def mine_readme(self, repo, timeout=2.0):
        if not repo:return {"ok":False,"reason":"unresolved"}
        url=f"https://raw.githubusercontent.com/{repo}/HEAD/README.md"
        req=urllib.request.Request(url,headers={"User-Agent":"NovelFinder-Resource-Intelligence/4.3"})
        try:
            with urllib.request.urlopen(req,timeout=timeout) as r:
                raw=r.read(2_000_000).decode("utf-8","replace")
            links=re.findall(r'https?://[^\s<>)"\']+',raw)
            github=sorted(set(re.findall(r'https://github\.com/([\w.-]+/[\w.-]+)',raw,re.I)))
            tokens=re.findall(r'\b(?:API|MCP|LLM|agent|model|scrap|crawl|search|translation|TTS|STT|video|GPU|hosting|database|storage)\b',raw,re.I)
            return {"ok":True,"bytes":len(raw.encode("utf-8")),"links":len(links),
                    "github_repositories":github[:500],
                    "capability_terms":sorted(set(x.casefold() for x in tokens))}
        except Exception as e:
            return {"ok":False,"reason":type(e).__name__+":"+str(e)}

    def run(self, network=False):
        nodes=self.seed_graph()
        discovered=set()
        if network:
            for n in nodes:
                n["mining"]=self.mine_readme(n.get("repo"))
                if n["mining"].get("ok"):
                    discovered.update(n["mining"].get("github_repositories",[]))
        report={
          "version":VERSION,"created_at":datetime.now(timezone.utc).isoformat(),
          "network_enabled":bool(network),"sources":nodes,
          "discovered_repository_count":len(discovered),
          "discovered_repositories":sorted(discovered)[:2000],
          "automatic_paid_purchase":False,"external_publication":False,
          "main_venv_mutation":False
        }
        raw=json.dumps(report,ensure_ascii=False,indent=2)
        report["graph_sha256"]=hashlib.sha256(raw.encode("utf-8")).hexdigest()
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.diag/f"ecosystem_scan_{stamp}.json"
        p.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        latest=self.work/"latest.json"
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(latest,json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        report["report_path"]=str(p)
        return report
