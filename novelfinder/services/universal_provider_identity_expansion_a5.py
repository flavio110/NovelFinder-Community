
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from pathlib import Path
from datetime import datetime, timezone
import hashlib,json,os,sqlite3,time,urllib.request

VERSION="A1.13.12.10.13A.5.6.1"

def now():
    return datetime.now(timezone.utc).isoformat()

class UniversalProviderIdentityExpansion:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/a561_provider_identity.json").read_text(encoding="utf-8"))
        from novelfinder.services.universal_ai_discovery_fabric_a5 import UniversalAIDiscoveryFabric
        self.fabric=UniversalAIDiscoveryFabric(self.root)
        self.db=self.root/"data/novelfinder.db"
        self.out=self.root/"data/engineering_nervous_system/ai_fabric"
        self.out.mkdir(parents=True,exist_ok=True)

    def _connect(self):
        c=sqlite3.connect(self.db,timeout=30.0)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA busy_timeout=30000")
        return c

    def credential_value(self,markers):
        for m in markers:
            v=os.getenv(m,"").strip()
            if v:return m,v
        return None,None

    def identify_provider(self,endpoint_id,base_url,protocol,source=""):
        eid=str(endpoint_id or "").casefold()
        aliases=self.cfg.get("provider_aliases") or {}
        for prefix,provider in aliases.items():
            if eid.startswith(prefix.casefold()):
                return provider
        low=(" ".join([eid,str(base_url),str(source)])).casefold()
        known=[
          "ollama","lmstudio","omniroute","llamacpp","vllm","localai","textgen",
          "openrouter","groq","cerebras","nvidia","gemini","mistral","cohere",
          "huggingface","together","siliconflow","anthropic","deepseek","xai","openai"
        ]
        for x in known:
            if x in low:
                return "nvidia_nim" if x=="nvidia" else x
        if protocol=="ollama_native":
            return "ollama"
        return "unknown"

    def default_remote_endpoints(self):
        rows=[]
        for spec in self.cfg["remote_defaults"]:
            marker,key=self.credential_value(spec["credential"])
            rows.append({
              "provider":spec["provider"],
              "url":spec["url"],
              "protocol":spec["protocol"],
              "credential_present":bool(key),
              "credential_marker":marker or "",
            })
        return rows

    def _json_get(self,url,headers=None,timeout=2.0):
        started=time.monotonic()
        try:
            req=urllib.request.Request(url,headers=headers or {},method="GET")
            with urllib.request.urlopen(req,timeout=timeout) as r:
                return {"ok":True,"status":int(getattr(r,"status",200)),
                        "obj":json.loads(r.read().decode("utf-8","replace")),
                        "latency_ms":round((time.monotonic()-started)*1000,3)}
        except Exception as e:
            return {"ok":False,"error":type(e).__name__+":"+str(e),
                    "latency_ms":round((time.monotonic()-started)*1000,3)}

    def list_remote_models(self,spec):
        if not spec["credential_present"]:
            return {"status":"NO_CREDENTIAL","models":[]}
        provider=policy_dynamic_value('dyn_320f57d9347aab0d7cf8d351', spec["provider"])
        marker,key=self.credential_value(next(x["credential"] for x in self.cfg["remote_defaults"] if x["provider"]==provider))
        if spec["protocol"]!="openai_compatible":
            return {"status":"PROTOCOL_MODEL_LISTING_NOT_IMPLEMENTED","models":[]}

        headers={"Authorization":"Bearer "+key}
        if provider=='openrouter':
            headers["HTTP-Referer"]="http://localhost"
            headers["X-Title"]="NovelFinder"
        r=self._json_get(spec["url"].rstrip("/")+"/models",headers=headers,timeout=8)
        if not r.get("ok"):
            return {"status":"FAILED","models":[],"error":r.get("error"),"latency_ms":r.get("latency_ms")}
        data=(r.get("obj") or {}).get("data") or []
        models=[]
        for x in data:
            if isinstance(x,dict):
                mid=str(x.get("id") or x.get("name") or "").strip()
                if mid:models.append(mid)
        return {"status":"PASS","models":models,"latency_ms":r.get("latency_ms")}

    def model_roles(self,model_id):
        low=str(model_id or "").casefold()
        roles={"general"}
        if any(x in low for x in ("coder","code","devstral","codestral","starcoder","codegemma")):
            roles.add("coder")
        if any(x in low for x in ("deepseek-r1","reason","qwq","o1","o3","r1","thinking")):
            roles.add("reasoning")
        if any(x in low for x in ("qwen","gpt","claude","gemini","mistral","llama","hermes","dolphin","deepseek")):
            roles.add("structured_json")
        if any(x in low for x in ("embed","embedding","bge","e5","nomic-embed")):
            roles={"embedding"}
        if any(x in low for x in ("vision","vl","llava","pixtral","gpt-4o","qwen2.5-vl","qwen3-vl")):
            roles.add("vision")
        return sorted(roles)

    def role_bonus(self,model_id,required):
        roles=set(self.model_roles(model_id))
        weights=self.cfg["model_role_weights"]
        bonus=0.0
        if "code" in required and "coder" in roles: bonus+=weights["coder"]
        if "reasoning" in required and "reasoning" in roles: bonus+=weights["reasoning"]
        if "structured_json" in required and "structured_json" in roles: bonus+=weights["structured_json"]
        if "embeddings" in required and "embedding" in roles: bonus+=weights["embedding"]
        if "vision" in required and "vision" in roles: bonus+=weights["vision"]
        if not required: bonus+=weights["general"]
        return round(bonus,6)

    def repair_local_identity(self):
        updates=[]
        with self._connect() as c:
            rows=c.execute("SELECT * FROM a56_ai_endpoints").fetchall()
            for r in rows:
                d=dict(r)
                provider=policy_dynamic_value('dyn_4a36ae484497e5f1eaca93fc', self.identify_provider(d["endpoint_id"],d["base_url"],d["protocol"]))
                if provider!=policy_dynamic_value('dyn_e9b71745f24b593249f9c98a', d["provider_hint"]):
                    c.execute("UPDATE a56_ai_endpoints SET provider_hint=? WHERE endpoint_id=?",
                              (provider,d["endpoint_id"]))
                    c.execute("UPDATE a56_ai_models SET provider_hint=? WHERE endpoint_id=?",
                              (provider,d["endpoint_id"]))
                    updates.append({"endpoint_id":d["endpoint_id"],"from":d["provider_hint"],"to":provider})
            c.commit()
        return updates

    def ingest_remote_inventory(self):
        results=[]
        for spec in self.default_remote_endpoints():
            listing=self.list_remote_models(spec)
            results.append({**spec,**listing})
            eid="remote_"+spec["provider"]
            healthy=listing["status"]=="PASS"
            with self._connect() as c:
                c.execute("""
                INSERT INTO a56_ai_endpoints(endpoint_id,base_url,protocol,local,provider_hint,healthy,
                  latency_ms,model_count,last_error,last_seen_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(endpoint_id) DO UPDATE SET base_url=excluded.base_url,protocol=excluded.protocol,
                  provider_hint=excluded.provider_hint,healthy=excluded.healthy,latency_ms=excluded.latency_ms,
                  model_count=excluded.model_count,last_error=excluded.last_error,last_seen_at=excluded.last_seen_at
                """,(eid,spec["url"],spec["protocol"],0,spec["provider"],int(healthy),
                     listing.get("latency_ms"),len(listing.get("models") or []),
                     listing.get("error",""),now()))
                if healthy:
                    for mid in listing["models"]:
                        caps=self.fabric.infer_capabilities(mid,spec["protocol"])
                        key=hashlib.sha256((eid+"|"+mid).encode()).hexdigest()[:32]
                        c.execute("""
                        INSERT INTO a56_ai_models(model_key,endpoint_id,provider_hint,model_id,protocol,local,
                          capabilities_json,cost_class,health_score,latency_ms,reliability,last_seen_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(model_key) DO UPDATE SET provider_hint=excluded.provider_hint,
                          capabilities_json=excluded.capabilities_json,health_score=excluded.health_score,
                          latency_ms=excluded.latency_ms,last_seen_at=excluded.last_seen_at
                        """,(key,eid,spec["provider"],mid,spec["protocol"],0,json.dumps(caps),
                             "remote_unknown",1.0,listing.get("latency_ms"),0.7,now()))
                c.commit()
        return results

    def ranked(self,required):
        base=self.fabric.route(required,local_first=True)
        out=[]
        for row in base:
            bonus=self.role_bonus(row["model_id"],set(required))
            out.append({**row,"role_tags":self.model_roles(row["model_id"]),
                        "role_bonus":bonus,"effective_score":round(float(row["route_score"])+bonus,6)})
        out.sort(key=lambda x:(-x["effective_score"],x["provider_hint"],x["model_id"]))
        return out

    def run(self):
        identity_updates=self.repair_local_identity()
        remotes=self.ingest_remote_inventory()
        routes={
          "code_json":self.ranked(["text","code","structured_json"])[:10],
          "reasoning":self.ranked(["text","reasoning"])[:10],
          "embeddings":self.ranked(["embeddings"])[:10],
          "vision":self.ranked(["text","vision"])[:10],
        }
        with self._connect() as c:
            ep=int(c.execute("SELECT COUNT(*) n FROM a56_ai_endpoints").fetchone()["n"])
            healthy=int(c.execute("SELECT COUNT(*) n FROM a56_ai_endpoints WHERE healthy=1").fetchone()["n"])
            models=int(c.execute("SELECT COUNT(*) n FROM a56_ai_models").fetchone()["n"])
        rep={
          "version":VERSION,"created_at":now(),
          "identity_updates":identity_updates,
          "remote_inventory":remotes,
          "endpoint_count":ep,"healthy_endpoint_count":healthy,"model_count":models,
          "routes":routes,
          "automatic_remote_inference":False,
          "automatic_paid_purchase":False
        }
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"identity_expansion_{stamp}.json"
        p.write_text(json.dumps(rep,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.out/"identity_expansion_latest.json",json.dumps(rep,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        rep["report_path"]=str(p)
        return rep
