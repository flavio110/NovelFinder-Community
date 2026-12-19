
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from pathlib import Path
from datetime import datetime, timezone
import hashlib,json,re,subprocess,sys,tempfile

VERSION="A1.13.12.10.13A.5.5.3.1"

class StructuredExactEditBridge:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/a553_exact_edit_contract.json").read_text(encoding="utf-8"))
        from novelfinder.services.local_ai_provider_recovery_router_a5 import LocalAIProviderRecoveryRouter
        self.provider=policy_dynamic_value('dyn_bcec6461d398a9fa799db104', LocalAIProviderRecoveryRouter(self.root))
        self.out=self.root/"data/engineering_nervous_system/improvement/exact_edit"
        self.out.mkdir(parents=True,exist_ok=True)

    @staticmethod
    def sha(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def latest_micro(self):
        p=self.root/"data/engineering_nervous_system/improvement/micro_refactor_latest.json"
        if not p.is_file():raise RuntimeError("A553_REQUIRES_A5521_LIVE_REPORT")
        return json.loads(p.read_text(encoding="utf-8-sig"))

    def candidate_micros(self):
        report=self.latest_micro()
        out=[]
        for a in report.get("attempts") or []:
            m=a.get("micro") or {};d=a.get("dispatch") or {}
            if d.get("status")=="SOLO_CODE_PROPOSAL_REJECTED":out.append(m)
        return out

    def prompt(self,m):
        target=m["target_file"];p=self.root/target
        text=p.read_text(encoding="utf-8",errors="replace");block=m["block"]
        old_excerpt="\n".join(text.splitlines()[block["start_line"]-1:block["end_line"]])
        return f"""
Return JSON only:
{{"old_text":"...","new_text":"...","rationale":"..."}}

Prepare ONE exact minimal Python replacement.
target={target}
symbol={m["symbol"]}
allowed_lines={block["start_line"]}-{block["end_line"]}
source_sha256={self.sha(p)}

old_text MUST:
- be copied exactly from SOURCE_EXCERPT;
- be contiguous;
- occur exactly once in the full file;
- preferably span 3-40 lines.

new_text MUST:
- preserve behavior and public API;
- not touch unrelated code;
- add no dependency;
- be no larger than 105% of old_text.

If there is no unquestionably safe improvement:
{{"old_text":"","new_text":"","rationale":"NO_SAFE_EDIT"}}

SOURCE_EXCERPT:
<<<
{old_excerpt}
>>>
""".strip()

    def validate(self,m,proposal):
        target=m["target_file"];p=self.root/target
        current=p.read_text(encoding="utf-8",errors="replace")
        old=str(proposal.get("old_text") or "");new=str(proposal.get("new_text") or "")
        if not old or not new:return {"ok":False,"reason":"EMPTY_OR_NO_SAFE_EDIT"}
        if old==new:return {"ok":False,"reason":"NO_CHANGE"}
        count=current.count(old)
        if count!=1:return {"ok":False,"reason":"OLD_TEXT_OCCURRENCE_"+str(count)}
        pos=current.index(old);start_line=current[:pos].count("\n")+1;end_line=start_line+old.count("\n")
        allowed=policy_dynamic_value('dyn_23dd564d9d4a0c2284715f4d', m["block"])
        if start_line<int(allowed["start_line"]) or end_line>int(allowed["end_line"]):
            return {"ok":False,"reason":"EDIT_OUTSIDE_ALLOWED_SPAN","actual_lines":[start_line,end_line]}
        growth=len(new)/max(1,len(old))
        if growth>1.05:return {"ok":False,"reason":"NEW_TEXT_GROWTH","ratio":growth}
        return {"ok":True,"old_text":old,"new_text":new,"start_line":start_line,"end_line":end_line,
                "source_sha256":self.sha(p),"candidate_text":current.replace(old,new,1),
                "new_text_ratio":round(growth,6)}

    def compile_candidate(self,target,candidate_text):
        with tempfile.TemporaryDirectory(prefix="a5531_") as td:
            p=Path(td)/Path(target).name;p.write_text(candidate_text,encoding="utf-8")
            r=subprocess.run([sys.executable,"-m","py_compile",str(p)],capture_output=True,text=True,
                             encoding="utf-8",errors="replace",timeout=60)
            return {"ok":r.returncode==0,"rc":r.returncode,"stderr":(r.stderr or "")[-4000:]}

    def prepare_candidate(self,m,v,provider):
        target=m["target_file"]
        work="a5531-"+hashlib.sha256(
            f'{target}:{m["symbol"]}:{v["start_line"]}:{v["end_line"]}:{v["source_sha256"]}'.encode()
        ).hexdigest()[:24]
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        cdir=self.root/"data/work_control/codex_solo_candidates"/work/stamp
        out=cdir/target;out.parent.mkdir(parents=True,exist_ok=True);out.write_text(v["candidate_text"],encoding="utf-8")
        receipt={
          "version":VERSION,"work_id":work,"status":"A5531_EXACT_EDIT_CANDIDATE_PREPARED",
          "created_at":datetime.now(timezone.utc).isoformat(),"target_files":[target],
          "related_tests":m.get("tests") or [],"source_sha256":v["source_sha256"],
          "candidate_sha256":self.sha(out),"provider":provider,
          "edit":{"old_text_sha256":hashlib.sha256(v["old_text"].encode()).hexdigest(),
                  "new_text_sha256":hashlib.sha256(v["new_text"].encode()).hexdigest(),
                  "start_line":v["start_line"],"end_line":v["end_line"],"unique_occurrence":True},
          "automatic_paid_purchase":False
        }
        rp=cdir/"candidate_receipt.json";rp.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
        return {"candidate":str(cdir),"receipt":str(rp),"work_id":work}

    def run(self):
        results=[];accepted=None
        for m in self.candidate_micros():
            pr=self.provider.infer_json(self.prompt(m))
            row={"target":m.get("target_file"),"symbol":m.get("symbol"),
                 "lines":[m.get("block",{}).get("start_line"),m.get("block",{}).get("end_line")],
                 "provider_status":pr.get("status"),"provider_attempts":pr.get("attempts") or [],
                 "provider_recovery":pr.get("recovery")}
            if not pr.get("ok"):
                row["status"]="PROVIDER_FAILED";results.append(row);continue
            v=self.validate(m,pr["proposal"])
            row["validation"]={k:v for k,v in v.items() if k!="candidate_text"}
            if not v.get("ok"):
                row["status"]="PROPOSAL_REJECTED";results.append(row);continue
            comp=self.compile_candidate(m["target_file"],v["candidate_text"]);row["compile"]=comp
            if not comp.get("ok"):
                row["status"]="COMPILE_REJECTED";results.append(row);continue
            cand=self.prepare_candidate(m,v,{"provider":"ollama","model":pr.get("model"),"route":pr.get("route")})
            row["status"]="EXACT_EDIT_CANDIDATE_PREPARED";row["candidate"]=cand
            results.append(row);accepted=row;break
        report={"version":VERSION,"created_at":datetime.now(timezone.utc).isoformat(),
                "attempts":results,"accepted":accepted,"exact_edit_contract":True,
                "automatic_paid_purchase":False,"automatic_remote_inference":False}
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.out/f"exact_edit_{stamp}.json";p.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.out/"latest.json",json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        report["report_path"]=str(p);return report
