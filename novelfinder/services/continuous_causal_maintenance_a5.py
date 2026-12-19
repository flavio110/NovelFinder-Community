
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from pathlib import Path
from datetime import datetime, timezone
import ast, hashlib, json, math, os, re, subprocess, sys, time

VERSION="A1.13.12.10.13A.5.1"

try:
    import psutil
except Exception:
    psutil=None

class ContinuousCausalMaintenanceAuthority:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/engineering_nervous_system_a51.json").read_text(encoding="utf-8"))
        self.state_dir=self.root/"data/engineering_nervous_system"
        self.inc_dir=self.state_dir/"incidents"
        self.receipt_dir=self.state_dir/"maintenance"
        self.baseline_path=self.state_dir/"process_baselines_a51.json"
        self.heartbeat_path=self.state_dir/"daemon_heartbeat_a51.json"
        self.latest_path=self.state_dir/"latest_cycle_a51.json"
        self.state_dir.mkdir(parents=True,exist_ok=True)
        self.inc_dir.mkdir(parents=True,exist_ok=True)
        self.receipt_dir.mkdir(parents=True,exist_ok=True)
        self.baselines=self._load(self.baseline_path,{})

    def _load(self,p,default):
        try:return json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception:return default

    @staticmethod
    def _cmd_key(cmd):
        # Normalize volatile PIDs/temp paths/numbers while preserving executable/script identity.
        s=(cmd or "").casefold()
        s=re.sub(r"\b\d{3,}\b","<n>",s)
        s=re.sub(r"rar\$di[^\\\s]*","<archive-temp>",s)
        return hashlib.sha256(s.encode("utf-8","replace")).hexdigest()[:24]

    def snapshot(self):
        out=[]
        if psutil is None:return out
        # Prime CPU counters.
        procs=[]
        for p in psutil.process_iter(["pid","ppid","name","cmdline","create_time","memory_info","status"]):
            try:
                cmd=" ".join(p.info.get("cmdline") or [])
                low=cmd.casefold()
                if any(x in low for x in ("novelfinder","resource_quarantine","chrome-devtools","ollama","mcp-server","tsserver")):
                    p.cpu_percent(None);procs.append((p,cmd))
            except Exception:pass
        time.sleep(0.6)
        for p,cmd in procs:
            try:
                mi=p.memory_info()
                out.append({
                  "pid":p.pid,"ppid":p.ppid(),"name":p.name(),"cmdline":cmd,
                  "age_seconds":max(0,time.time()-p.create_time()),
                  "cpu_percent":float(p.cpu_percent(None) or 0),
                  "rss_bytes":int(mi.rss),"status":p.status(),
                  "children":[c.pid for c in p.children(recursive=False)]
                })
            except Exception:continue
        return out

    def lineage(self,pid,process_map):
        chain=[];seen=set();cur=process_map.get(pid)
        while cur and cur["pid"] not in seen and len(chain)<12:
            seen.add(cur["pid"]);chain.append(cur)
            cur=process_map.get(cur.get("ppid"))
        return chain

    def classify(self,row,lineage):
        texts=" ".join((x.get("cmdline") or "") for x in lineage).casefold()
        own=(row.get("cmdline") or "").casefold()
        if " --help" in texts or "functional_capability_proof" in texts:
            return "BOUNDED_PROBE"
        if any(x in own for x in self.cfg["service_commands"]):
            return "SERVICE"
        if any(x in own for x in ("devtools\\","devtools/","pytest","pip check","python -c")):
            return "BOUNDED_TASK"
        if "resource_quarantine" in own:
            return "BOUNDED_TASK"
        return "UNKNOWN"

    def update_baseline(self,row,kind):
        k=self._cmd_key(row["cmdline"])
        b=self.baselines.get(k,{"samples":0,"ages":[],"cpu_ema":0.0,"kind":kind})
        b["samples"]+=1
        b["kind"]=kind
        b["cpu_ema"]=0.8*float(b.get("cpu_ema") or 0)+0.2*float(row.get("cpu_percent") or 0)
        ages=list(b.get("ages") or [])
        ages.append(round(float(row.get("age_seconds") or 0),3))
        b["ages"]=ages[-100:]
        self.baselines[k]=b
        return b

    @staticmethod
    def _median(xs):
        if not xs:return 0.0
        s=sorted(float(x) for x in xs);n=len(s)
        return s[n//2] if n%2 else (s[n//2-1]+s[n//2])/2

    def stall_score(self,row,kind,lineage,previous=None):
        if kind=="SERVICE":
            return 0.0,{"reason":"service_exempt"}
        age=float(row.get("age_seconds") or 0)
        cpu=policy_dynamic_value('dyn_ad2271e56bf3d17fa9aee065', float(row.get("cpu_percent") or 0))
        prev=previous or {}
        rss_delta=abs(float(row.get("rss_bytes") or 0)-float(prev.get("rss_bytes") or row.get("rss_bytes") or 0))
        cpu_idle=1.0 if cpu<0.5 else max(0.0,1.0-cpu/10.0)
        no_memory_motion=1.0 if rss_delta<512*1024 else 0.0

        texts=" ".join((x.get("cmdline") or "") for x in lineage).casefold()
        help_overrun=1.0 if (" --help" in texts and age>self.cfg["help_command_max_seconds"]) else 0.0
        bounded_overrun=1.0 if (kind.startswith("BOUNDED") and age>self.cfg["bounded_task_min_seconds"]) else 0.0

        b=self.baselines.get(self._cmd_key(row["cmdline"]),{})
        hist=self._median(b.get("ages") or [])
        historical_overrun=0.0
        if hist>0 and age>max(hist*2.5,hist+30):
            historical_overrun=1.0

        orphan_child=0.0
        if len(lineage)>1 and any("functional_capability_proof" in (x.get("cmdline") or "").casefold() for x in lineage[1:]):
            orphan_child=0.8

        score=min(1.0,
            0.24*cpu_idle+
            0.16*no_memory_motion+
            0.28*help_overrun+
            0.18*bounded_overrun+
            0.08*historical_overrun+
            0.06*orphan_child
        )
        return round(score,6),{
          "cpu_idle":cpu_idle,"no_memory_motion":no_memory_motion,
          "help_overrun":help_overrun,"bounded_overrun":bounded_overrun,
          "historical_overrun":historical_overrun,"orphan_child":orphan_child,
          "historical_median_age":hist
        }

    def direct_python_targets(self,lineage):
        targets=[]
        for row in lineage:
            cmd=row.get("cmdline") or ""
            # Extract absolute NovelFinder Python paths from command line.
            for m in re.findall(r'([A-Za-z]:[\\/][^"\']+?\.py)\b',cmd):
                try:
                    p=Path(m)
                    rp=p.resolve().relative_to(self.root)
                    rel=rp.as_posix()
                    if rel.startswith("novelfinder/"):
                        targets.append(rel)
                    elif rel.startswith("devtools/"):
                        targets.extend(self.import_targets_from_script(self.root/rp))
                except Exception:pass
            # common bare runner
            for token in re.findall(r'([\w.-]+\.py)\b',cmd):
                for base in (self.root/"devtools",self.root/"novelfinder/services"):
                    p=base/token
                    if p.is_file():
                        if base.name=="devtools":
                            targets.extend(self.import_targets_from_script(p))
                        else:
                            targets.append(p.resolve().relative_to(self.root).as_posix())
        return list(dict.fromkeys(targets))

    def import_targets_from_script(self,path):
        out=[]
        try:
            text=Path(path).read_text(encoding="utf-8",errors="replace")
            tree=ast.parse(text)
        except Exception:return out
        for n in ast.walk(tree):
            mods=[]
            if isinstance(n,ast.Import):
                mods=[a.name for a in n.names]
            elif isinstance(n,ast.ImportFrom) and n.module:
                mods=[n.module]
            for mod in mods:
                if mod.startswith("novelfinder."):
                    p=self.root/(mod.replace(".","/")+".py")
                    if p.is_file():
                        out.append(p.resolve().relative_to(self.root).as_posix())
        return list(dict.fromkeys(out))

    def source_search_targets(self,lineage):
        needles=[]
        for r in lineage:
            cmd=(r.get("cmdline") or "")
            for t in re.findall(r'[\w.-]{5,}',cmd):
                low=t.casefold()
                if any(x in low for x in ("functional_capability_proof","global_capability_broker","resource_quarantine","mcp-server")):
                    needles.append(t)
        if not needles:return []
        scores={}
        roots=[self.root/"novelfinder/services",self.root/"devtools"]
        for base in roots:
            if not base.is_dir():continue
            for p in base.rglob("*.py"):
                try:
                    text=p.read_text(encoding="utf-8",errors="replace")
                except Exception:continue
                s=sum(1 for n in needles if n.casefold() in text.casefold())
                if s:
                    rel=p.resolve().relative_to(self.root).as_posix()
                    scores[rel]=scores.get(rel,0)+s
        return [k for k,v in sorted(scores.items(),key=lambda kv:(-kv[1],kv[0]))[:6]]

    def unified_code_target(self,incident):
        try:
            from novelfinder.services.completion_unified_code_intelligence_a113 import UnifiedCodeIntelligence
            u=UnifiedCodeIntelligence(self.root)
            item={
              "work_id":"a51-"+incident["incident_id"],"domain":"code","state":"failed",
              "stage":"runtime_watchdog","summary":incident["summary"],
              "metadata":{"diagnostic":json.dumps(incident,ensure_ascii=False),
                          "error":json.dumps(incident,ensure_ascii=False),
                          "raw_excerpt":incident.get("cmdline","")}
            }
            fusion=u.fuse(item,use_arise=True,arise_timeout=30.0)
            return fusion.get("target_files") or [],fusion
        except Exception as e:
            return [],{"error":type(e).__name__+":"+str(e)}

    def resolve_targets(self,incident,lineage):
        direct=self.direct_python_targets(lineage)
        if direct:return direct,{"source":"process_lineage","confidence":0.99}
        searched=self.source_search_targets(lineage)
        if searched:return searched,{"source":"source_search","confidence":0.88}
        fused,evidence=self.unified_code_target(incident)
        if fused:return fused,{"source":"unified_code_intelligence","confidence":float(evidence.get("confidence") or .8),"fusion":evidence}
        return [],{"source":"unresolved","confidence":0.0,"fusion":evidence}

    def terminate_tree(self,pid):
        if psutil is None:return {"ok":False,"reason":"PSUTIL_UNAVAILABLE"}
        try:
            p=psutil.Process(pid)
            children=p.children(recursive=True)
            for c in reversed(children):
                try:c.terminate()
                except Exception:pass
            gone,alive=psutil.wait_procs(children,timeout=3)
            for c in alive:
                try:c.kill()
                except Exception:pass
            try:p.terminate();p.wait(timeout=3)
            except Exception:
                try:p.kill()
                except Exception:pass
            return {"ok":True,"children":len(children)}
        except psutil.NoSuchProcess:
            return {"ok":True,"reason":"ALREADY_EXITED"}
        except Exception as e:
            return {"ok":False,"reason":type(e).__name__+":"+str(e)}

    def dispatch_codex(self,incident):
        targets=incident.get("ai_target_files") or []
        if not targets:return {"status":"TARGET_UNRESOLVED"}
        item={
          "work_id":"a51-"+incident["incident_id"],
          "domain":"code","state":"failed","stage":"runtime_watchdog",
          "summary":incident["summary"],"source":"engineering_nervous_system_a51",
          "metadata":{
            "ai_action_kind":"code_fix",
            "ai_target_files":targets,
            "target_evidence_confidence":incident["target_evidence"].get("confidence",.8),
            "target_evidence_sources":[incident["target_evidence"].get("source","a51")],
            "diagnostic":json.dumps(incident,ensure_ascii=False),
            "error":json.dumps(incident,ensure_ascii=False)
          }
        }
        try:
            from novelfinder.services.completion_supervisor_a113 import Supervisor
            from novelfinder.services.completion_solo_code_engine_a113 import CodexSoloCodeEngine
            sup=Supervisor(self.root)
            engine=CodexSoloCodeEngine(self.root,sup.store)
            r=engine.prepare(item)
            return {"status":str((r or {}).get("status") or "ENGINE_RESULT"),"result":r}
        except Exception as e:
            return {"status":"DISPATCH_ERROR","error":type(e).__name__+":"+str(e)}

    def incident(self,row,lineage,score,components):
        raw=f'{row["pid"]}:{self._cmd_key(row["cmdline"])}:{int(time.time()//60)}'
        iid=hashlib.sha256(raw.encode()).hexdigest()[:32]
        obj={
          "version":VERSION,"incident_id":iid,
          "created_at":datetime.now(timezone.utc).isoformat(),
          "domain":"code","state":"failed","stage":"runtime_watchdog",
          "summary":"Proven live execution stall requiring autonomous engineering maintenance",
          "pid":row["pid"],"ppid":row.get("ppid"),"cmdline":row["cmdline"],
          "process_kind":row["kind"],"age_seconds":row["age_seconds"],
          "cpu_percent":row["cpu_percent"],"rss_bytes":row["rss_bytes"],
          "stall_score":score,"stall_components":components,
          "lineage":[{"pid":x["pid"],"ppid":x.get("ppid"),"cmdline":x.get("cmdline","")} for x in lineage],
          "urgent_maintenance_lane":True
        }
        targets,te=self.resolve_targets(obj,lineage)
        obj["ai_target_files"]=targets
        obj["target_evidence"]=te
        p=self.inc_dir/(iid+".json")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(p,json.dumps(obj,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        obj["path"]=str(p)
        return obj

    def run_cycle(self,previous=None):
        rows=self.snapshot()
        mp={r["pid"]:r for r in rows}
        prev={r["pid"]:r for r in (previous or [])}
        incidents=[];dispatches=[]
        for r in rows:
            line=self.lineage(r["pid"],mp)
            kind=self.classify(r,line);r["kind"]=kind
            self.update_baseline(r,kind)
            score,parts=self.stall_score(r,kind,line,prev.get(r["pid"]))
            r["stall_score"]=score;r["stall_components"]=parts
            # Three-sample daemon provides persistence; single-cycle strong evidence threshold is high.
            if score>=0.88:
                inc=self.incident(r,line,score,parts)
                # Only kill bounded devtool/probe trees when target is resolved and evidence is very strong.
                kill=None
                if inc["ai_target_files"] and kind in {"BOUNDED_PROBE","BOUNDED_TASK"} and score>=0.94:
                    kill=self.terminate_tree(r["pid"])
                    inc["process_tree_termination"]=kill
                    from novelfinder.services.safe_io import atomic_write_text
                    atomic_write_text(Path(inc["path"]),json.dumps(inc,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
                d=self.dispatch_codex(inc)
                incidents.append(inc);dispatches.append(d)
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.baseline_path,json.dumps(self.baselines,ensure_ascii=False,indent=2),encoding="utf-8")
        report={
          "version":VERSION,"created_at":datetime.now(timezone.utc).isoformat(),
          "processes_observed":len(rows),
          "services_exempt":sum(1 for r in rows if r.get("kind")=="SERVICE"),
          "bounded_tasks":sum(1 for r in rows if str(r.get("kind","")).startswith("BOUNDED")),
          "incidents_created":len(incidents),
          "targets_resolved":sum(1 for i in incidents if i.get("ai_target_files")),
          "dispatches":dispatches,"incidents":incidents,
          "urgent_incident_bypasses_periodic_worker_due":True
        }
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.latest_path,json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        return report,rows

    def daemon(self):
        samples=[]
        while True:
            from novelfinder.services.safe_io import atomic_write_text
            atomic_write_text(self.heartbeat_path,json.dumps({
              "version":VERSION,"pid":os.getpid(),"at":datetime.now(timezone.utc).isoformat(),
              "state":"running"
            },indent=2),encoding="utf-8")
            rep,rows=self.run_cycle(samples[-1] if samples else None)
            samples.append(rows);samples=samples[-3:]
            time.sleep(float(self.cfg.get("sample_seconds",5)))
