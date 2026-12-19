
from __future__ import annotations
from pathlib import Path
from datetime import datetime, timezone
import ast, hashlib, json, math, os, re, sqlite3, subprocess, sys, time

VERSION="A1.13.12.10.13A.5.5"

try:
    import psutil
except Exception:
    psutil=None

class ContinuousImprovementOrchestrator:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/a55_continuous_improvement.json").read_text(encoding="utf-8"))
        from novelfinder.services.continuous_engineering_learning_a5 import ContinuousEngineeringLearning
        self.learning=ContinuousEngineeringLearning(self.root)
        self.db=self.learning.db
        self.out=self.root/"data/engineering_nervous_system/improvement"
        self.out.mkdir(parents=True,exist_ok=True)

    def _connect(self):
        c=sqlite3.connect(self.db,timeout=30.0)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA busy_timeout=30000")
        return c

    def active_targets(self):
        active=set()
        if psutil is None:return active
        for p in psutil.process_iter(["cmdline"]):
            try:
                cmd=" ".join(p.info.get("cmdline") or []).replace("\\","/").casefold()
            except Exception:
                continue
            for rel in self.cfg.get("critical_modules",[]):
                if Path(rel).name.casefold() in cmd:
                    active.add(rel)
            # Generic python target detection.
            for m in re.findall(r'([A-Za-z]:/[^\s"\']+?\.py)\b',cmd):
                try:
                    rp=Path(m).resolve().relative_to(self.root).as_posix()
                    if rp.startswith("novelfinder/"):active.add(rp)
                except Exception:pass
        return active

    def candidates(self):
        with self._connect() as c:
            rows=c.execute("""
                SELECT candidate_id,mode,target_file,reason,score,metrics_json,status
                FROM a54_improvement_candidates
                WHERE status='candidate'
                ORDER BY score DESC,target_file ASC
                LIMIT ?
            """,(int(self.cfg["selection"]["max_candidates_considered"]),)).fetchall()
        return [dict(r) for r in rows]

    def _module_name(self,rel):
        s=rel[:-3].replace("/",".").replace("\\",".") if rel.endswith(".py") else rel
        return s

    def _import_refs(self,test_path,target_module,target_basename):
        try:
            text=test_path.read_text(encoding="utf-8",errors="replace")
        except Exception:return 0
        low=text.casefold()
        score=0
        if target_module.casefold() in low: score+=4
        if target_basename.casefold() in low: score+=2
        try:
            tree=ast.parse(text)
        except Exception:return score
        for n in ast.walk(tree):
            if isinstance(n,ast.Import):
                for a in n.names:
                    if a.name==target_module:score+=5
            elif isinstance(n,ast.ImportFrom) and n.module:
                if n.module==target_module:score+=5
        return score

    def resolve_tests(self,target):
        test_root=self.root/"tests"
        if not test_root.is_dir():return []
        target_module=self._module_name(target)
        base=Path(target).stem
        scored=[]
        for p in test_root.rglob("test*.py"):
            s=self._import_refs(p,target_module,base)
            # Filename affinity is weaker evidence.
            if base.replace("_","") in p.stem.replace("_","").casefold():
                s+=2
            if s>0:
                rel=p.resolve().relative_to(self.root).as_posix()
                scored.append((s,rel))
        scored.sort(key=lambda x:(-x[0],x[1]))
        if not scored:return []
        mx=max(x[0] for x in scored)
        out=[]
        for s,rel in scored[:8]:
            conf=min(1.0,s/max(5.0,mx))
            out.append({"test":rel,"score":s,"confidence":round(conf,6)})
        return out

    def verified_lesson_match(self,target,reason):
        q=f"{target} {reason}"
        try:
            lessons=self.learning.search_lessons(q,limit=3)
        except Exception:
            lessons=[]
        if not lessons:return {"matched":False,"lessons":[],"bonus":0.0}
        best=max(float(x.get("confidence") or 0) for x in lessons)
        return {"matched":True,"lessons":[x["experience_id"] for x in lessons],
                "bonus":round(self.cfg["selection"]["verified_lesson_bonus"]*best,6)}

    def structural_utility(self,row,tests,active,lesson):
        raw=float(row.get("score") or 0)
        critical=row["target_file"] in set(self.cfg.get("critical_modules",[]))
        is_active=row["target_file"] in active
        test_conf=max([float(x["confidence"]) for x in tests],default=0.0)
        test_bonus=self.cfg["selection"]["test_coverage_bonus"]*test_conf
        risk=0.0
        if critical:risk+=float(self.cfg["selection"]["critical_module_penalty"])
        if is_active:risk+=float(self.cfg["selection"]["active_runtime_penalty"])
        utility=max(0.0,min(1.0,raw+test_bonus+float(lesson.get("bonus") or 0)-risk))
        return round(utility,6),{
            "raw_improvement_score":raw,
            "test_confidence":round(test_conf,6),
            "test_bonus":round(test_bonus,6),
            "critical":critical,
            "active_runtime":is_active,
            "risk_penalty":round(risk,6),
            "lesson_bonus":lesson.get("bonus",0.0)
        }

    def rank(self):
        active=self.active_targets()
        ranked=[]
        for row in self.candidates():
            if float(row.get("score") or 0)<float(self.cfg["selection"]["min_score"]):continue
            tests=self.resolve_tests(row["target_file"])
            lesson=self.verified_lesson_match(row["target_file"],row.get("reason",""))
            utility,components=self.structural_utility(row,tests,active,lesson)
            ranked.append({
                **row,
                "tests":tests,
                "lesson_match":lesson,
                "utility":utility,
                "components":components
            })
        ranked.sort(key=lambda x:(-x["utility"],x["target_file"]))
        return ranked

    def choose(self):
        for row in self.rank():
            if row["utility"]<float(self.cfg["selection"]["min_total_utility"]):
                continue
            if row["components"]["active_runtime"]:
                continue
            tests=[x for x in row["tests"] if float(x["confidence"])>=float(self.cfg["selection"]["min_test_confidence"])]
            if not tests:
                continue
            row["authoritative_tests"]=[x["test"] for x in tests]
            return row
        return None

    def dispatch_codex(self,row):
        if not row:return {"status":"NO_SAFE_IMPROVEMENT_CANDIDATE"}
        item={
          "work_id":"a55-"+row["candidate_id"],
          "domain":"code",
          "state":"ready",
          "stage":"continuous_self_improvement",
          "summary":f'{row["mode"]} {row["target_file"]}: {row["reason"]}',
          "source":"a55_continuous_improvement",
          "metadata":{
            "ai_action_kind":"code_fix",
            "ai_target_files":[row["target_file"]],
            "related_tests":row["authoritative_tests"],
            "target_evidence_confidence":min(0.99,max(.80,row["utility"])),
            "target_evidence_sources":["a54_complexity_scan","a55_test_binding"],
            "diagnostic":json.dumps({
              "mode":row["mode"],
              "reason":row["reason"],
              "utility":row["utility"],
              "components":row["components"],
              "lesson_match":row["lesson_match"],
              "goal":"reduce complexity/size or improve efficiency without behavior regression"
            },ensure_ascii=False)
          }
        }
        try:
            from novelfinder.services.completion_supervisor_a113 import Supervisor
            from novelfinder.services.completion_solo_code_engine_a113 import CodexSoloCodeEngine
            sup=Supervisor(self.root)
            eng=CodexSoloCodeEngine(self.root,sup.store)
            r=eng.prepare(item)
            return {"status":str((r or {}).get("status") or "ENGINE_RESULT"),"result":r,"item":item}
        except Exception as e:
            return {"status":"DISPATCH_ERROR","error":type(e).__name__+":"+str(e),"item":item}

    def mark_selected(self,row,status):
        if not row:return
        with self._connect() as c:
            c.execute("UPDATE a54_improvement_candidates SET status=?,updated_at=? WHERE candidate_id=?",
                      (status,datetime.now(timezone.utc).isoformat(),row["candidate_id"]))
            c.commit()

    def run(self):
        ranked=self.rank()
        chosen=self.choose()
        dispatch=self.dispatch_codex(chosen)
        if chosen:
            self.mark_selected(chosen,"codex_prepared" if dispatch["status"]=="SOLO_CODE_CANDIDATE_PREPARED" else "dispatched")
        report={
          "version":VERSION,
          "created_at":datetime.now(timezone.utc).isoformat(),
          "ranked_count":len(ranked),
          "top_ranked":ranked[:20],
          "selected":chosen,
          "dispatch":dispatch,
          "automatic_transactional_apply_when_fully_proven":True,
          "automatic_paid_purchase":False,
          "external_publication":False
        }
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"improvement_round_{stamp}.json"
        p.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.out/"latest.json",json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        report["report_path"]=str(p)
        return report
