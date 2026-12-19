
from __future__ import annotations
from pathlib import Path
from datetime import datetime,timezone
import ast,hashlib,json,re,sqlite3

VERSION="A1.13.12.10.13A.5.5.2.1"

class MicroRefactorEvidencePlanner:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/a552_micro_refactor.json").read_text(encoding="utf-8"))
        from novelfinder.services.continuous_engineering_learning_a5 import ContinuousEngineeringLearning
        from novelfinder.services.bounded_refactor_decomposer_a5 import BoundedRefactorDecomposer
        self.learning=ContinuousEngineeringLearning(self.root)
        self.decomposer=BoundedRefactorDecomposer(self.root)
        self.db=self.learning.db
        self.out=self.root/"data/engineering_nervous_system/improvement"
        self.out.mkdir(parents=True,exist_ok=True)
        self._init()

    def _connect(self):
        c=sqlite3.connect(self.db,timeout=30.0);c.row_factory=sqlite3.Row
        c.execute("PRAGMA busy_timeout=30000");return c

    def _init(self):
        with self._connect() as c:
            c.execute("""
            CREATE TABLE IF NOT EXISTS a552_proposal_attempts(
              fingerprint TEXT PRIMARY KEY,
              target_file TEXT NOT NULL,
              symbol TEXT NOT NULL,
              start_line INTEGER NOT NULL,
              end_line INTEGER NOT NULL,
              status TEXT NOT NULL,
              reason TEXT NOT NULL,
              attempts INTEGER NOT NULL DEFAULT 1,
              last_at TEXT NOT NULL
            )""")
            c.commit()

    def rejection_fingerprint(self,target,symbol,start,end,reason):
        raw=f"{target}|{symbol}|{start}|{end}|{reason}".casefold()
        return hashlib.sha256(raw.encode()).hexdigest()[:32]

    def remember(self,target,symbol,start,end,status,reason):
        fp=self.rejection_fingerprint(target,symbol,start,end,reason)
        now=datetime.now(timezone.utc).isoformat()
        with self._connect() as c:
            c.execute("""
            INSERT INTO a552_proposal_attempts(fingerprint,target_file,symbol,start_line,end_line,status,reason,attempts,last_at)
            VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(fingerprint) DO UPDATE SET attempts=attempts+1,status=excluded.status,last_at=excluded.last_at
            """,(fp,target,symbol,int(start),int(end),status,reason,1,now))
            c.commit()
        return fp

    def repeated(self,target,symbol,start,end):
        with self._connect() as c:
            rows=c.execute("""SELECT * FROM a552_proposal_attempts
                              WHERE target_file=? AND symbol=? AND start_line=? AND end_line=? AND status='SOLO_CODE_PROPOSAL_REJECTED'""",
                           (target,symbol,int(start),int(end))).fetchall()
        return bool(rows)

    def source(self,target):
        p=self.root/target
        text=p.read_text(encoding="utf-8",errors="replace")
        return text,text.splitlines(),ast.parse(text)

    def find_symbol(self,target,symbol):
        text,lines,tree=self.source(target)
        for n in tree.body:
            if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and getattr(n,"name","")==symbol:
                return n,lines
        return None,lines

    def fanout(self,node):
        names=[]
        for n in ast.walk(node):
            if isinstance(n,ast.Call):
                f=n.func
                if isinstance(f,ast.Name):names.append(f.id)
                elif isinstance(f,ast.Attribute):names.append(f.attr)
        return sorted(set(names))

    def blocks(self,node,lines):
        start=int(node.lineno);end=int(getattr(node,"end_lineno",start))
        max_lines=int(self.cfg["micro"]["max_block_lines"])
        min_lines=int(self.cfg["micro"]["min_block_lines"])
        body=list(getattr(node,"body",[]) or [])
        chunks=[]

        def add_window(s,e,nodes=None,semantic_kind="window"):
            s=int(s);e=int(e)
            if e < s:
                return
            # HARD CAP: even one oversized AST statement is subdivided.
            pos=s
            while pos<=e:
                we=min(e,pos+max_lines-1)
                if we-pos+1>=min_lines:
                    chunks.append((pos,we,nodes or [],semantic_kind))
                pos=we+1

        cur=[]
        cur_start=None
        cur_end=None
        for stmt in body:
            s=int(getattr(stmt,"lineno",start))
            e=int(getattr(stmt,"end_lineno",s))
            span=e-s+1

            # Flush pending normal chunk before an oversized statement.
            if span>max_lines:
                if cur and cur_start is not None and cur_end is not None:
                    add_window(cur_start,cur_end,cur,"semantic_group")
                    cur=[];cur_start=None;cur_end=None
                add_window(s,e,[stmt],"oversized_statement_window")
                continue

            if cur_start is None:
                cur_start=s
                cur_end=e
                cur=[stmt]
                continue

            if e-cur_start+1>max_lines:
                add_window(cur_start,cur_end,cur,"semantic_group")
                cur=[stmt];cur_start=s;cur_end=e
            else:
                cur.append(stmt);cur_end=e

        if cur and cur_start is not None and cur_end is not None:
            add_window(cur_start,cur_end,cur,"semantic_group")

        if not chunks:
            add_window(start,end,[],"fallback_window")

        out=[]
        for s,e,nodes,semantic_kind in chunks:
            # Defensive invariant: never emit a block above the configured hard cap.
            if e-s+1>max_lines:
                raise AssertionError(f"A5521_BLOCK_CAP_BREACH:{s}-{e}:{e-s+1}>{max_lines}")
            snippet="\n".join(lines[s-1:e])
            branches=0;calls=0
            for obj in nodes:
                branches+=sum(isinstance(x,(ast.If,ast.For,ast.While,ast.Try,ast.Match,ast.BoolOp)) for x in ast.walk(obj))
                calls+=sum(isinstance(x,ast.Call) for x in ast.walk(obj))
            score=min(1.0,.25+min(.35,(e-s+1)/200)+min(.25,branches/30)+min(.15,calls/50))
            out.append({
                "start_line":s,"end_line":e,"lines":e-s+1,
                "branches":branches,"calls":calls,
                "score":round(score,6),"snippet":snippet[:16000],
                "semantic_kind":semantic_kind,
                "hard_cap_lines":max_lines
            })
        out.sort(key=lambda x:(x["calls"]+x["branches"],x["lines"],x["start_line"]))
        return out

    def acceptance(self,target,symbol,block,tests,fanout):
        return {
          "objective":"Reduce local complexity/duplication inside this block only; preserve behavior and public API.",
          "target_file":target,
          "symbol":symbol,
          "allowed_lines":[block["start_line"],block["end_line"]],
          "public_api_unchanged":True,
          "related_tests":tests,
          "compile_required":True,
          "complexity_non_increasing":True,
          "line_count_growth_max_ratio":1.05,
          "fanout_count":len(fanout),
          "forbidden":"Do not rewrite unrelated functions, signatures, imports, public behavior, or the whole module."
        }

    def micro_candidates(self):
        sel,slices=self.decomposer.choose()
        if not sel:return []
        # Walk bounded slices in global order, not only the first one.
        micros=[]
        for bounded in slices:
            if bounded["scope_kind"]!="symbol":continue
            target=bounded["target_file"];symbol=bounded["symbol"]
            node,lines=self.find_symbol(target,symbol)
            if node is None:continue
            fo=self.fanout(node)
            if len(fo)>int(self.cfg["micro"]["max_fanout"]):
                # high fanout is allowed only through smaller micro-blocks; lower priority
                fanout_penalty=min(.35,(len(fo)-self.cfg["micro"]["max_fanout"])/100)
            else:fanout_penalty=0.0
            tests=[x["test"] for x in bounded.get("tests",[])]
            if self.cfg["micro"]["require_tests"] and not tests:continue
            for b in self.blocks(node,lines):
                if self.repeated(target,symbol,b["start_line"],b["end_line"]):continue
                utility=round(max(0.0,min(1.0,.55*float(bounded["score"])+.45*b["score"]-fanout_penalty)),6)
                micros.append({
                  "target_file":target,"symbol":symbol,"bounded_score":bounded["score"],
                  "micro_score":b["score"],"utility":utility,"fanout":fo,
                  "tests":tests,"block":b,
                  "acceptance":self.acceptance(target,symbol,b,tests,fo),
                  "whole_file_edit_forbidden":True
                })
        micros.sort(key=lambda x:(-x["utility"],len(x["fanout"]),x["block"]["lines"],x["target_file"],x["block"]["start_line"]))
        return micros

    def dispatch_one(self,m):
        item={
          "work_id":"a552-"+hashlib.sha256(
              f'{m["target_file"]}:{m["symbol"]}:{m["block"]["start_line"]}:{m["block"]["end_line"]}'.encode()
          ).hexdigest()[:24],
          "domain":"code","state":"failed","stage":"micro_refactor",
          "summary":f'Micro-refactor {m["symbol"]} lines {m["block"]["start_line"]}-{m["block"]["end_line"]}',
          "source":"a552_micro_refactor",
          "metadata":{
            "ai_action_kind":"code_fix",
            "ai_target_files":[m["target_file"]],
            "related_tests":m["tests"],
            "target_evidence_confidence":min(.99,max(.85,m["utility"])),
            "target_evidence_sources":["bounded_symbol_scope","micro_block","related_tests","source_excerpt"],
            "bounded_scope":{
              "kind":"micro_block","symbol":m["symbol"],
              "start_line":m["block"]["start_line"],"end_line":m["block"]["end_line"],
              "whole_file_edit_forbidden":True
            },
            "source_excerpt":m["block"]["snippet"],
            "acceptance_criteria":m["acceptance"],
            "diagnostic":json.dumps(m["acceptance"],ensure_ascii=False)
          }
        }
        try:
            from novelfinder.services.completion_supervisor_a113 import Supervisor
            from novelfinder.services.completion_solo_code_engine_a113 import CodexSoloCodeEngine
            sup=Supervisor(self.root);eng=CodexSoloCodeEngine(self.root,sup.store)
            r=eng.prepare(item)
            status=str((r or {}).get("status") or "ENGINE_RESULT")
            reason=str((r or {}).get("reason") or "")
            self.remember(m["target_file"],m["symbol"],m["block"]["start_line"],m["block"]["end_line"],status,reason)
            return {"status":status,"reason":reason,"result":r,"item":item}
        except Exception as e:
            reason=type(e).__name__+":"+str(e)
            self.remember(m["target_file"],m["symbol"],m["block"]["start_line"],m["block"]["end_line"],"DISPATCH_ERROR",reason)
            return {"status":"DISPATCH_ERROR","reason":reason,"error":reason,"item":item}

    def run(self):
        micros=self.micro_candidates()
        attempts=[]
        accepted=None
        for m in micros[:int(self.cfg["micro"]["max_attempts_per_round"])]:
            d=self.dispatch_one(m)
            attempts.append({"micro":m,"dispatch":d})
            if d["status"] in {"SOLO_CODE_CANDIDATE_PREPARED","SOLO_CODE_AUTO_APPLIED"}:
                accepted=attempts[-1];break
        report={
          "version":VERSION,"created_at":datetime.now(timezone.utc).isoformat(),
          "micro_candidates":len(micros),"attempts":attempts,"accepted":accepted,
          "automatic_paid_purchase":False,"external_publication":False
        }
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"micro_refactor_{stamp}.json"
        p.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.out/"micro_refactor_latest.json",json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        report["report_path"]=str(p)
        return report
