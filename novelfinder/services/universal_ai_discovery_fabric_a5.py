
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from pathlib import Path
from datetime import datetime, timezone
import hashlib,json,os,re,sqlite3,time,urllib.request,urllib.error

VERSION="A1.13.12.10.13A.5.6"

def now():
    return datetime.now(timezone.utc).isoformat()

class UniversalAIDiscoveryFabric:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/a56_universal_ai_discovery.json").read_text(encoding="utf-8"))
        self.state=self.root/"data/engineering_nervous_system/ai_fabric"
        self.state.mkdir(parents=True,exist_ok=True)
        self.db=self.root/"data/novelfinder.db"
        self._init_db()

    def _connect(self):
        c=sqlite3.connect(self.db,timeout=30.0)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA busy_timeout=30000")
        return c

    def _init_db(self):
        with self._connect() as c:
            c.execute("""
            CREATE TABLE IF NOT EXISTS a56_ai_endpoints(
              endpoint_id TEXT PRIMARY KEY,
              base_url TEXT NOT NULL,
              protocol TEXT NOT NULL,
              local INTEGER NOT NULL,
              provider_hint TEXT NOT NULL DEFAULT '',
              healthy INTEGER NOT NULL DEFAULT 0,
              latency_ms REAL,
              model_count INTEGER NOT NULL DEFAULT 0,
              last_error TEXT NOT NULL DEFAULT '',
              last_seen_at TEXT NOT NULL
            )""")
            c.execute("""
            CREATE TABLE IF NOT EXISTS a56_ai_models(
              model_key TEXT PRIMARY KEY,
              endpoint_id TEXT NOT NULL,
              provider_hint TEXT NOT NULL DEFAULT '',
              model_id TEXT NOT NULL,
              protocol TEXT NOT NULL,
              local INTEGER NOT NULL,
              capabilities_json TEXT NOT NULL,
              cost_class TEXT NOT NULL DEFAULT 'unknown',
              health_score REAL NOT NULL DEFAULT 0,
              latency_ms REAL,
              reliability REAL NOT NULL DEFAULT 0.5,
              last_seen_at TEXT NOT NULL
            )""")
            c.execute("""
            CREATE TABLE IF NOT EXISTS a56_ai_credentials(
              provider_hint TEXT PRIMARY KEY,
              present INTEGER NOT NULL,
              marker_names_json TEXT NOT NULL,
              observed_at TEXT NOT NULL
            )""")
            c.commit()

    def _json_get(self,url,headers=None,timeout=2.0):
        t=time.monotonic()
        req=urllib.request.Request(url,headers=headers or {},method="GET")
        try:
            with urllib.request.urlopen(req,timeout=timeout) as r:
                raw=r.read().decode("utf-8","replace")
                return {"ok":True,"status":int(getattr(r,"status",200)),
                        "obj":json.loads(raw),"latency_ms":round((time.monotonic()-t)*1000,3)}
        except Exception as e:
            return {"ok":False,"error":type(e).__name__+":"+str(e),
                    "latency_ms":round((time.monotonic()-t)*1000,3)}

    @staticmethod
    def _norm_url(url):
        return str(url or "").strip().rstrip("/")

    def candidate_endpoints(self):
        out=[]
        seen=set()
        for row in self.cfg["local_endpoints"]:
            u=self._norm_url(row["url"])
            if u and u not in seen:
                seen.add(u);out.append({"id":row["id"],"url":u,"local":True,"source":"seed"})
        for env in self.cfg["environment_endpoint_vars"]:
            val=self._norm_url(os.getenv(env,""))
            if val and val not in seen:
                seen.add(val);out.append({"id":"env_"+env.casefold(),"url":val,
                                         "local":("127.0.0.1" in val or "localhost" in val),
                                         "source":"env:"+env})
        # Read known NovelFinder registries/configs for URLs without hard-coding provider logic.
        patterns=[
          self.root/"data/work_control/global_capability_registry_434.json",
          self.root/"data/diagnostics/a113_completion/omniroute_resource_fabric_a11311.json"
        ]
        url_re=re.compile(r'https?://[^\s"\'<>]+')
        for p in patterns:
            if not p.is_file():continue
            try:text=p.read_text(encoding="utf-8",errors="replace")
            except Exception:continue
            for raw in url_re.findall(text):
                u=self._norm_url(raw.rstrip(",]})"))
                if u and u not in seen:
                    seen.add(u);out.append({"id":"registry_"+hashlib.sha256(u.encode()).hexdigest()[:12],
                                           "url":u,"local":("127.0.0.1" in u or "localhost" in u),
                                           "source":"registry:"+p.name})
        return out

    def detect_protocol(self,row):
        base=row["url"]
        attempts=[]
        # Ollama-native fingerprint.
        ollama_base=base[:-3] if base.endswith("/v1") else base
        r=self._json_get(ollama_base+"/api/tags",timeout=3)
        attempts.append({"probe":"ollama:/api/tags",**{k:v for k,v in r.items() if k!="obj"}})
        if r.get("ok") and isinstance(r.get("obj"),dict) and isinstance(r["obj"].get("models"),list):
            models=[]
            for x in r["obj"]["models"]:
                mid=str(x.get("name") or x.get("model") or "").strip()
                if mid:models.append(mid)
            return {"protocol":"ollama_native","base_url":ollama_base,"models":models,
                    "latency_ms":r["latency_ms"],"attempts":attempts}

        # Generic OpenAI-compatible fingerprint.
        v1=base if base.endswith("/v1") else base+"/v1"
        r=self._json_get(v1+"/models",timeout=3)
        attempts.append({"probe":"openai:/v1/models",**{k:v for k,v in r.items() if k!="obj"}})
        if r.get("ok") and isinstance(r.get("obj"),dict):
            data=r["obj"].get("data")
            if isinstance(data,list):
                models=[]
                for x in data:
                    if isinstance(x,dict):
                        mid=str(x.get("id") or x.get("name") or "").strip()
                        if mid:models.append(mid)
                return {"protocol":"openai_compatible","base_url":v1,"models":models,
                        "latency_ms":r["latency_ms"],"attempts":attempts}

        # OmniRoute can gate /v1/models behind dashboard auth even when inference is available.
        # Treat a healthy local OmniRoute gateway as OpenAI-compatible and expose its auto route.
        low=(base+" "+str(row.get("id") or "")+" "+str(row.get("source") or "")).casefold()
        if "omniroute" in low or "20128" in base:
            health_root=base[:-3] if base.endswith("/v1") else base
            h=self._json_get(health_root.rstrip("/")+"/api/monitoring/health",timeout=3)
            attempts.append({"probe":"omniroute:/api/monitoring/health",**{k:v for k,v in h.items() if k!="obj"}})
            if h.get("ok"):
                return {"protocol":"openai_compatible","base_url":v1,"models":["auto"],
                        "latency_ms":h["latency_ms"],"attempts":attempts}

        return {"protocol":"unknown","base_url":base,"models":[],
                "latency_ms":None,"attempts":attempts}

    def infer_capabilities(self,model_id,protocol):
        low=(model_id or "").casefold()
        caps={"text","structured_json"}
        if low == "auto":
            caps.update({"reasoning","code","tool_calling"})
        if any(x in low for x in ("qwen","deepseek","reason","r1","o1","o3","gpt","claude","gemini","llama","mistral","command")):
            caps.add("reasoning")
        if any(x in low for x in ("coder","code","qwen","deepseek","gpt","claude","devstral")):
            caps.add("code")
        if protocol in {"openai_compatible","ollama_native"}:
            caps.add("tool_calling")
        if any(x in low for x in ("vision","vl","llava","pixtral","gemini","gpt-4o","qwen2.5-vl","qwen3-vl")):
            caps.add("vision")
        if any(x in low for x in ("embed","embedding","bge","e5","nomic-embed")):
            caps={"embeddings"}
        if any(x in low for x in ("rerank","reranker")):
            caps={"rerank"}
        if any(x in low for x in ("whisper","asr","speech-to-text")):
            caps.add("asr");caps.add("audio_input")
        if any(x in low for x in ("tts","speech","kokoro")):
            caps.add("tts");caps.add("audio_output")
        return sorted(caps)

    def credential_inventory(self):
        rows=[]
        for provider,markers in self.cfg["credential_markers"].items():
            present=[m for m in markers if bool(os.getenv(m,"").strip())]
            row={"provider_hint":provider,"present":bool(present),
                 "markers_present":present,"markers_checked":markers}
            rows.append(row)
            with self._connect() as c:
                c.execute("""
                INSERT INTO a56_ai_credentials(provider_hint,present,marker_names_json,observed_at)
                VALUES(?,?,?,?)
                ON CONFLICT(provider_hint) DO UPDATE SET present=excluded.present,
                  marker_names_json=excluded.marker_names_json,observed_at=excluded.observed_at
                """,(provider,int(bool(present)),json.dumps(present),now()))
                c.commit()
        return rows

    def provider_hint(self,url,source):
        low=(str(url)+" "+str(source)).casefold()
        known=["ollama","lmstudio","openrouter","groq","cerebras","nvidia","gemini","mistral",
               "cohere","huggingface","together","siliconflow","anthropic","deepseek","xai",
               "cloudflare","omniroute","runpod","openai"]
        for k in known:
            if k in low:return k
        return "unknown"

    def discover(self):
        endpoints=[]
        model_rows=[]
        for row in self.candidate_endpoints():
            det=self.detect_protocol(row)
            hint=self.provider_hint(det["base_url"],str(row["source"])+" "+str(row.get("id") or ""))
            healthy=det["protocol"]!="unknown"
            eid=row["id"]
            er={
              "endpoint_id":eid,"base_url":det["base_url"],"protocol":det["protocol"],
              "local":bool(row["local"]),"source":row["source"],"provider_hint":hint,
              "healthy":healthy,"latency_ms":det["latency_ms"],"models":det["models"],
              "attempts":det["attempts"]
            }
            endpoints.append(er)
            with self._connect() as c:
                c.execute("""
                INSERT INTO a56_ai_endpoints(endpoint_id,base_url,protocol,local,provider_hint,healthy,
                  latency_ms,model_count,last_error,last_seen_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(endpoint_id) DO UPDATE SET base_url=excluded.base_url,protocol=excluded.protocol,
                  local=excluded.local,provider_hint=excluded.provider_hint,healthy=excluded.healthy,
                  latency_ms=excluded.latency_ms,model_count=excluded.model_count,
                  last_error=excluded.last_error,last_seen_at=excluded.last_seen_at
                """,(eid,det["base_url"],det["protocol"],int(row["local"]),hint,int(healthy),
                     det["latency_ms"],len(det["models"]),
                     "" if healthy else ";".join(x.get("error","") for x in det["attempts"] if x.get("error")),now()))
                c.commit()

            for mid in det["models"]:
                caps=self.infer_capabilities(mid,det["protocol"])
                key=hashlib.sha256((eid+"|"+mid).encode()).hexdigest()[:32]
                mr={
                  "model_key":key,"endpoint_id":eid,"provider_hint":hint,"model_id":mid,
                  "protocol":det["protocol"],"local":bool(row["local"]),"capabilities":caps,
                  "cost_class":"gateway_variable" if hint=="omniroute" else ("local_free" if row["local"] else "unknown"),
                  "health_score":1.0 if healthy else 0.0,"latency_ms":det["latency_ms"],
                  "reliability":0.8 if healthy else 0.2
                }
                model_rows.append(mr)
                with self._connect() as c:
                    c.execute("""
                    INSERT INTO a56_ai_models(model_key,endpoint_id,provider_hint,model_id,protocol,local,
                      capabilities_json,cost_class,health_score,latency_ms,reliability,last_seen_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(model_key) DO UPDATE SET endpoint_id=excluded.endpoint_id,provider_hint=excluded.provider_hint,protocol=excluded.protocol,local=excluded.local,
                      capabilities_json=excluded.capabilities_json,cost_class=excluded.cost_class,health_score=excluded.health_score,
                      latency_ms=excluded.latency_ms,reliability=excluded.reliability,last_seen_at=excluded.last_seen_at
                    """,(key,eid,hint,mid,det["protocol"],int(row["local"]),json.dumps(caps),
                         mr["cost_class"],mr["health_score"],mr["latency_ms"],mr["reliability"],now()))
                    c.commit()

        creds=self.credential_inventory()
        return endpoints,model_rows,creds

    def route(self,required_capabilities,local_first=True):
        req=set(required_capabilities or [])
        with self._connect() as c:
            rows=[dict(r) for r in c.execute("SELECT * FROM a56_ai_models WHERE health_score>0").fetchall()]
        ranked=[]
        w=self.cfg["routing"]
        for r in rows:
            caps=set(json.loads(r["capabilities_json"] or "[]"))
            if not req.issubset(caps):continue
            local=bool(r["local"])
            cap_score=1.0 if req else min(1.0,len(caps)/6.0)
            lat=float(r["latency_ms"] or 9999)
            latency_score=1.0/(1.0+lat/1000.0)
            cost_score=1.0 if r["cost_class"]=="local_free" else 0.5
            score=(w["health_weight"]*float(r["health_score"])+
                   w["latency_weight"]*latency_score+
                   w["capability_weight"]*cap_score+
                   w["reliability_weight"]*float(r["reliability"])+
                   w["cost_weight"]*cost_score)
            if local_first and local:score+=0.15
            ranked.append({**r,"capabilities":sorted(caps),"route_score":round(score,6)})
        ranked.sort(key=lambda x:(-x["route_score"],x["provider_hint"],x["model_id"]))
        return ranked

    def report(self):
        endpoints,models,creds=self.discover()
        route_code=self.route(["text","code","structured_json"])
        route_reason=self.route(["text","reasoning"])
        route_embed=self.route(["embeddings"])
        report={
          "version":VERSION,"created_at":now(),
          "endpoint_candidates":len(endpoints),
          "healthy_endpoints":sum(1 for x in endpoints if x["healthy"]),
          "models_discovered":len(models),
          "credentialed_remote_provider_hints":sum(1 for x in creds if x["present"]),
          "endpoints":endpoints,"models":models,"credentials":creds,
          "routes":{
             "code_json":route_code[:10],
             "reasoning":route_reason[:10],
             "embeddings":route_embed[:10]
          },
          "automatic_local_inference":True,
          "automatic_remote_inference":False,
          "automatic_paid_purchase":False
        }
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.state/f"discovery_{stamp}.json"
        p.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.state/"latest.json",json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        report["report_path"]=str(p)
        return report
