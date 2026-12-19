
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from pathlib import Path
from datetime import datetime, timezone
import ast, hashlib, json, math, re, sqlite3, time

VERSION="A1.13.12.10.13A.5.4"

def utcnow():
    return datetime.now(timezone.utc).isoformat()

def tokens(text):
    return {x for x in re.findall(r"[a-z0-9_./-]{3,}",(text or "").casefold())}

class ContinuousEngineeringLearning:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/a54_engineering_learning.json").read_text(encoding="utf-8"))
        self.state=self.root/"data/engineering_nervous_system"
        self.state.mkdir(parents=True,exist_ok=True)
        self.db=self._resolve_db()
        self._init_schema()

    def _resolve_db(self):
        for rel in self.cfg["learning"]["db_candidates"]:
            p=self.root/rel
            if p.is_file():
                return p
        return self.state/"engineering_learning_a54.db"

    def _connect(self):
        c=sqlite3.connect(self.db,timeout=30.0)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA busy_timeout=30000")
        return c

    def _init_schema(self):
        with self._connect() as c:
            c.execute("""
            CREATE TABLE IF NOT EXISTS a54_engineering_experiences(
              experience_id TEXT PRIMARY KEY,
              incident_id TEXT,
              mode TEXT NOT NULL,
              target_files TEXT NOT NULL,
              related_tests TEXT NOT NULL,
              problem TEXT NOT NULL,
              root_cause TEXT NOT NULL,
              solution TEXT NOT NULL,
              verification TEXT NOT NULL,
              energy_before REAL NOT NULL DEFAULT 0,
              energy_after REAL NOT NULL DEFAULT 0,
              latency_before REAL NOT NULL DEFAULT 0,
              latency_after REAL NOT NULL DEFAULT 0,
              complexity_before REAL NOT NULL DEFAULT 0,
              complexity_after REAL NOT NULL DEFAULT 0,
              size_before REAL NOT NULL DEFAULT 0,
              size_after REAL NOT NULL DEFAULT 0,
              reliability_before REAL NOT NULL DEFAULT 0,
              reliability_after REAL NOT NULL DEFAULT 0,
              utility_gain REAL NOT NULL DEFAULT 0,
              verified INTEGER NOT NULL DEFAULT 0,
              confidence REAL NOT NULL DEFAULT 0,
              success_count INTEGER NOT NULL DEFAULT 0,
              use_count INTEGER NOT NULL DEFAULT 0,
              learned_at TEXT NOT NULL,
              last_used_at TEXT
            )""")
            c.execute("""
            CREATE TABLE IF NOT EXISTS a54_improvement_candidates(
              candidate_id TEXT PRIMARY KEY,
              mode TEXT NOT NULL,
              target_file TEXT NOT NULL,
              reason TEXT NOT NULL,
              score REAL NOT NULL,
              metrics_json TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'candidate',
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )""")
            c.commit()

    def complexity_metrics(self,rel):
        p=self.root/rel
        if not p.is_file():
            return {"lines":0,"functions":0,"classes":0,"branches":0,"bytes":0,"complexity_proxy":0.0}
        text=p.read_text(encoding="utf-8",errors="replace")
        lines=sum(1 for x in text.splitlines() if x.strip())
        try: tree=ast.parse(text)
        except Exception:
            return {"lines":lines,"functions":0,"classes":0,"branches":0,"bytes":len(text.encode()),"complexity_proxy":float(lines)}
        funcs=sum(isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) for n in ast.walk(tree))
        classes=sum(isinstance(n,ast.ClassDef) for n in ast.walk(tree))
        branches=sum(isinstance(n,(ast.If,ast.For,ast.While,ast.Try,ast.Match,ast.BoolOp)) for n in ast.walk(tree))
        proxy=float(lines)+4.0*funcs+6.0*classes+3.0*branches
        return {"lines":lines,"functions":funcs,"classes":classes,"branches":branches,
                "bytes":len(text.encode("utf-8")),"complexity_proxy":round(proxy,3)}

    def utility(self,before,after):
        w=self.cfg["utility_weights"]
        def improve(a,b,scale=1.0):
            a=float(a or 0);b=float(b or 0)
            if a<=0:return 0.0
            return max(-1.0,min(1.0,(a-b)/max(abs(a),scale)))
        de=improve(before.get("energy"),after.get("energy"))
        dt=improve(before.get("latency"),after.get("latency"))
        dc=improve(before.get("complexity"),after.get("complexity"))
        ds=improve(before.get("size"),after.get("size"))
        # reliability rises, so direction is reversed
        rb=float(before.get("reliability") or 0);ra=float(after.get("reliability") or 0)
        dr=max(-1.0,min(1.0,ra-rb))
        return round(w["error_energy"]*de+w["latency"]*dt+w["complexity"]*dc+w["size"]*ds+w["reliability"]*dr,6)

    def learn_from_a53(self):
        latest=self.root/"data/engineering_nervous_system/repairs/latest.json"
        if not latest.is_file():
            return {"status":"NO_A53_PROMOTION"}
        rep=json.loads(latest.read_text(encoding="utf-8-sig"))
        targets=rep.get("authorized_targets") or []
        tests=rep.get("related_tests") or []
        steps=rep.get("steps") or []
        status=rep.get("promotion_status") or rep.get("status")
        if status not in {"PROMOTED","VERIFIED_READY_TO_PROMOTE"}:
            return {"status":"A53_NOT_PROMOTED","a53_status":status}

        # Extract before/after hashes and derive current structural metrics.
        hash_step=next((x for x in steps if x.get("step")=="hash_verification"),{})
        hash_rows=hash_step.get("results") or []
        changed=any(x.get("changed") for x in hash_rows)

        cur_metrics=[self.complexity_metrics(t) for t in targets]
        complexity=sum(x["complexity_proxy"] for x in cur_metrics)
        size=sum(x["bytes"] for x in cur_metrics)

        energy_after=0.0
        proof_path=self.root/"data/engineering_nervous_system/a522_closed_loop_latest.json"
        proof=json.loads(proof_path.read_text(encoding="utf-8-sig")) if proof_path.is_file() else {}
        energy_before=float(proof.get("pre_recovery_energy") or proof.get("stall_probability") or 0)
        energy_after=float(proof.get("post_recovery_energy") or 0)

        before={"energy":energy_before,"latency":0,"complexity":complexity,"size":size,"reliability":0.5}
        after={"energy":energy_after,"latency":0,"complexity":complexity,"size":size,"reliability":1.0 if status=="PROMOTED" else .9}
        gain=self.utility(before,after)

        problem="Autonomous engineering incident repaired transactionally"
        root_cause="A5 causal incident with explicit target/test authority"
        solution="Codex candidate validated, backed up, applied, tested, rescanned and promoted"
        verification="A5.3 transactional repair PASS"
        raw=json.dumps({"targets":targets,"tests":tests,"hashes":hash_rows,"status":status},sort_keys=True)
        eid=hashlib.sha256(raw.encode()).hexdigest()[:32]

        with self._connect() as c:
            old=c.execute("SELECT success_count,use_count FROM a54_engineering_experiences WHERE experience_id=?",(eid,)).fetchone()
            successes=(int(old["success_count"]) if old else 0)+1
            confidence=min(0.99,0.70+0.10*successes+0.10*max(0,gain))
            verified=1 if status=="PROMOTED" or successes>=self.cfg["learning"]["promote_after_successes"] else 0
            c.execute("""
            INSERT INTO a54_engineering_experiences(
              experience_id,incident_id,mode,target_files,related_tests,problem,root_cause,solution,verification,
              energy_before,energy_after,latency_before,latency_after,complexity_before,complexity_after,
              size_before,size_after,reliability_before,reliability_after,utility_gain,verified,confidence,
              success_count,use_count,learned_at,last_used_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(experience_id) DO UPDATE SET
              utility_gain=excluded.utility_gain,
              verified=excluded.verified,
              confidence=excluded.confidence,
              success_count=excluded.success_count,
              learned_at=excluded.learned_at
            """,(
              eid,"","REPAIR",json.dumps(targets),json.dumps(tests),problem,root_cause,solution,verification,
              before["energy"],after["energy"],before["latency"],after["latency"],
              before["complexity"],after["complexity"],before["size"],after["size"],
              before["reliability"],after["reliability"],gain,verified,confidence,successes,
              int(old["use_count"]) if old else 0,utcnow(),None
            ))
            c.commit()
        return {"status":"LEARNED","experience_id":eid,"utility_gain":gain,"verified":bool(verified),
                "confidence":round(confidence,6),"changed":changed,"targets":targets}

    def search_lessons(self,query,limit=50):
        q=tokens(query)
        if not q:return []
        with self._connect() as c:
            rows=c.execute("SELECT * FROM a54_engineering_experiences WHERE verified=1").fetchall()
        ranked=[]
        for r in rows:
            d=dict(r)
            hay=tokens(" ".join(str(d.get(k) or "") for k in ("mode","target_files","problem","root_cause","solution","verification")))
            if not hay:continue
            sim=len(q&hay)/max(1,len(q|hay))
            if sim>=float(self.cfg["learning"]["similarity_min"]):
                score=sim*float(d.get("confidence") or 0)
                ranked.append((score,d))
        ranked.sort(key=lambda x:(-x[0],x[1]["experience_id"]))
        selected=[x[1] for x in ranked[:limit]]
        if selected:
            with self._connect() as c:
                for d in selected:
                    c.execute("UPDATE a54_engineering_experiences SET use_count=use_count+1,last_used_at=? WHERE experience_id=?",
                              (utcnow(),d["experience_id"]))
                c.commit()
        return selected

    def generate_improvement_candidates(self,limit_files=50):
        roots=[self.root/"novelfinder/services",self.root/"novelfinder"]
        files=[]
        seen=set()
        for base in roots:
            if not base.is_dir():continue
            for p in base.rglob("*.py"):
                try: rel=p.resolve().relative_to(self.root).as_posix()
                except Exception:continue
                if rel in seen:continue
                seen.add(rel);files.append(rel)
                if len(files)>=limit_files:break
            if len(files)>=limit_files:break

        candidates=[]
        for rel in files:
            m=self.complexity_metrics(rel)
            score=0.0;mode=None;reasons=[]
            if m["lines"]>=700:
                score+=.35;mode="SIMPLIFY";reasons.append("large_module")
            if m["branches"]>=80:
                score+=.30;mode=mode or "SIMPLIFY";reasons.append("branch_complexity")
            if m["functions"]>=60:
                score+=.20;mode=mode or "OPTIMIZE";reasons.append("many_functions")
            if m["bytes"]>=150000:
                score+=.15;mode=mode or "SIMPLIFY";reasons.append("large_source_bytes")
            if not mode or score<.35:continue
            cid=hashlib.sha256((mode+":"+rel).encode()).hexdigest()[:32]
            candidates.append({"candidate_id":cid,"mode":mode,"target_file":rel,
                               "reason":",".join(reasons),"score":round(min(1,score),6),"metrics":m})
        candidates.sort(key=lambda x:(-x["score"],x["target_file"]))
        with self._connect() as c:
            for x in candidates[:100]:
                now=utcnow()
                c.execute("""
                INSERT INTO a54_improvement_candidates(candidate_id,mode,target_file,reason,score,metrics_json,status,created_at,updated_at)
                VALUES(?,?,?,?,?,?,'candidate',?,?)
                ON CONFLICT(candidate_id) DO UPDATE SET score=excluded.score,metrics_json=excluded.metrics_json,updated_at=excluded.updated_at
                """,(x["candidate_id"],x["mode"],x["target_file"],x["reason"],x["score"],json.dumps(x["metrics"]),now,now))
            c.commit()
        return candidates[:100]

    def summary(self):
        with self._connect() as c:
            exp=c.execute("SELECT COUNT(*) n, SUM(verified) v FROM a54_engineering_experiences").fetchone()
            cand=c.execute("SELECT COUNT(*) n FROM a54_improvement_candidates WHERE status='candidate'").fetchone()
        return {"experiences":int(exp["n"] or 0),"verified":int(exp["v"] or 0),
                "improvement_candidates":int(cand["n"] or 0),"db":str(self.db)}
