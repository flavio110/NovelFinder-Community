
from __future__ import annotations
from pathlib import Path
from datetime import datetime, timezone
import ast, hashlib, json, re, sqlite3

VERSION="A1.13.12.10.13A.5.5.1"

class BoundedRefactorDecomposer:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/a551_bounded_refactor.json").read_text(encoding="utf-8"))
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

    def pending_candidates(self):
        with self._connect() as c:
            rows=c.execute("""
              SELECT candidate_id,mode,target_file,reason,score,metrics_json,status
              FROM a54_improvement_candidates
              WHERE status IN ('candidate','dispatched','codex_prepared')
              ORDER BY score DESC,target_file
            """).fetchall()
        return [dict(r) for r in rows]

    def latest_qualification(self):
        # Find latest known code qualification in diagnostics/data, without depending on one exact version.
        candidates=[]
        for base in (self.root/"data/diagnostics",self.root/"data"):
            if not base.is_dir():continue
            for p in base.rglob("*code_qualification*.json"):
                try:candidates.append((p.stat().st_mtime,p))
                except Exception:pass
        if not candidates:return {}
        p=max(candidates,key=lambda x:x[0])[1]
        try:return json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception:return {}

    def qualification_for(self,target):
        q=self.latest_qualification()
        rows=[]
        def walk(x):
            if isinstance(x,dict):
                if str(x.get("path") or "").replace("\\","/")==target:
                    rows.append(x)
                for v in x.values():walk(v)
            elif isinstance(x,list):
                for v in x:walk(v)
        walk(q)
        actionable=[r for r in rows if r.get("actionable") is True]
        blocking=[r for r in rows if r.get("actionable") is False]
        return {
          "rows":rows,
          "actionable_evidence":actionable,
          "non_actionable_evidence":blocking,
          "whole_file_actionable":bool(actionable) and not bool(blocking)
        }

    def symbols(self,target):
        p=self.root/target
        text=p.read_text(encoding="utf-8",errors="replace")
        tree=ast.parse(text)
        lines=text.splitlines()
        out=[]
        for n in tree.body:
            if not isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):continue
            start=int(getattr(n,"lineno",1))
            end=int(getattr(n,"end_lineno",start))
            span=end-start+1
            if span<int(self.cfg["selection"]["min_slice_lines"]) or span>int(self.cfg["selection"]["max_slice_lines"]):
                continue
            branches=sum(isinstance(x,(ast.If,ast.For,ast.While,ast.Try,ast.Match,ast.BoolOp))
                         for x in ast.walk(n))
            calls=sum(isinstance(x,ast.Call) for x in ast.walk(n))
            name=getattr(n,"name","")
            private=name.startswith("_")
            score=min(1.0,0.25+min(.35,span/700.0)+min(.25,branches/80.0)+min(.15,calls/120.0))
            if private and self.cfg["selection"].get("prefer_private_helpers"):score=min(1.0,score+.08)
            out.append({
              "symbol":name,
              "kind":"class" if isinstance(n,ast.ClassDef) else "function",
              "start_line":start,"end_line":end,"lines":span,
              "branches":branches,"calls":calls,
              "private":private,"score":round(score,6)
            })
        out.sort(key=lambda x:(-x["score"],x["lines"],x["symbol"]))
        return out

    def test_refs(self,target,symbol):
        test_root=self.root/"tests"
        if not test_root.is_dir():return []
        module=target[:-3].replace("/",".")
        base=Path(target).stem
        scored=[]
        for p in test_root.rglob("test*.py"):
            try:text=p.read_text(encoding="utf-8",errors="replace")
            except Exception:continue
            low=text.casefold();s=0
            if module.casefold() in low:s+=5
            if base.casefold() in low:s+=2
            if symbol and symbol.casefold() in low:s+=6
            if s:
                rel=p.resolve().relative_to(self.root).as_posix()
                scored.append((s,rel))
        scored.sort(key=lambda x:(-x[0],x[1]))
        if not scored:return []
        mx=scored[0][0]
        return [{"test":rel,"score":s,"confidence":round(min(1.0,s/max(5,mx)),6)}
                for s,rel in scored[:int(self.cfg["selection"]["max_tests"])]]

    def build_slices(self):
        slices=[]
        critical=set(self.cfg["runtime"]["critical_modules"])
        for row in self.pending_candidates():
            target=row["target_file"]
            p=self.root/target
            if not p.is_file():continue
            q=self.qualification_for(target)
            metrics=json.loads(row.get("metrics_json") or "{}")
            is_large=("large_module" in str(row.get("reason") or "") or int(metrics.get("lines") or 0)>=700)

            # Existing qualification saying "not actionable" blocks whole-file refactor,
            # but does not block bounded symbol-level analysis.
            whole_blocked=is_large or bool(q["non_actionable_evidence"]) or target in critical
            if not whole_blocked:
                tests=self.test_refs(target,"")
                if tests:
                    slices.append({
                      "candidate_id":row["candidate_id"],"mode":row["mode"],"target_file":target,
                      "scope_kind":"whole_file","symbol":"","start_line":1,
                      "end_line":int(metrics.get("lines") or 0),"score":float(row["score"]),
                      "tests":tests,"qualification":q
                    })
                continue

            for sym in self.symbols(target):
                if sym["score"]<float(self.cfg["selection"]["min_slice_score"]):continue
                tests=self.test_refs(target,sym["symbol"])
                strong=[x for x in tests if x["confidence"]>=float(self.cfg["selection"]["min_test_confidence"])]
                if not strong:continue
                # Blend structural candidate score with bounded-slice score.
                utility=round(min(1.0,.45*float(row["score"])+.55*float(sym["score"])),6)
                slices.append({
                  "candidate_id":row["candidate_id"],"mode":row["mode"],"target_file":target,
                  "scope_kind":"symbol","symbol":sym["symbol"],
                  "start_line":sym["start_line"],"end_line":sym["end_line"],
                  "lines":sym["lines"],"branches":sym["branches"],"calls":sym["calls"],
                  "score":utility,"tests":strong,"qualification":q,
                  "whole_file_edit_forbidden":True
                })
        slices.sort(key=lambda x:(-x["score"],x["target_file"],x.get("symbol","")))
        return slices

    def choose(self):
        slices=self.build_slices()
        return (slices[0] if slices else None),slices

    def dispatch(self,sel):
        if not sel:return {"status":"NO_BOUNDED_ACTIONABLE_SLICE"}
        tests=[x["test"] for x in sel["tests"]]
        scope=(f'symbol {sel["symbol"]} lines {sel["start_line"]}-{sel["end_line"]}'
               if sel["scope_kind"]=="symbol" else "whole file")
        item={
          "work_id":"a551-"+hashlib.sha256((sel["target_file"]+":"+sel.get("symbol","")).encode()).hexdigest()[:24],
          "domain":"code","state":"ready","stage":"bounded_continuous_improvement",
          "summary":f'{sel["mode"]} bounded refactor of {sel["target_file"]} ({scope})',
          "source":"a551_bounded_refactor_decomposer",
          "metadata":{
            "ai_action_kind":"code_fix",
            "ai_target_files":[sel["target_file"]],
            "related_tests":tests,
            "target_evidence_confidence":min(.99,max(.82,float(sel["score"]))),
            "target_evidence_sources":["a54_complexity_scan","code_qualification","symbol_scope","related_tests"],
            "bounded_scope":{
              "kind":sel["scope_kind"],"symbol":sel.get("symbol"),
              "start_line":sel.get("start_line"),"end_line":sel.get("end_line"),
              "whole_file_edit_forbidden":bool(sel.get("whole_file_edit_forbidden"))
            },
            "diagnostic":json.dumps({
              "goal":"simplify or optimize only the bounded symbol while preserving external behavior",
              "scope":scope,
              "whole_file_edit_forbidden":bool(sel.get("whole_file_edit_forbidden")),
              "qualification_non_actionable":bool(sel["qualification"]["non_actionable_evidence"])
            },ensure_ascii=False)
          }
        }
        try:
            from novelfinder.services.completion_supervisor_a113 import Supervisor
            from novelfinder.services.completion_solo_code_engine_a113 import CodexSoloCodeEngine
            sup=Supervisor(self.root);eng=CodexSoloCodeEngine(self.root,sup.store)
            r=eng.prepare(item)
            return {"status":str((r or {}).get("status") or "ENGINE_RESULT"),"result":r,"item":item}
        except Exception as e:
            return {"status":"DISPATCH_ERROR","error":type(e).__name__+":"+str(e),"item":item}

    def run(self):
        selected,slices=self.choose()
        dispatch=self.dispatch(selected)
        report={
          "version":VERSION,"created_at":datetime.now(timezone.utc).isoformat(),
          "slice_count":len(slices),"selected":selected,"top_slices":slices[:30],
          "dispatch":dispatch,"automatic_paid_purchase":False,"external_publication":False
        }
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"bounded_refactor_{stamp}.json"
        p.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.out/"bounded_refactor_latest.json",json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        report["report_path"]=str(p)
        return report
