from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json, os, re, subprocess
from pathlib import Path
from typing import Any

VERSION="A1.13.12.10.13A.4.1.7.1.2-unified-code-intelligence-fast-path-1"

class UnifiedCodeIntelligence:
    def __init__(self, root: Path):
        self.root=Path(root).resolve()
        from novelfinder.services.completion_code_graph_a113 import CodeGraph
        self.graph=CodeGraph(self.root).build()
        self.last_arise_diagnostic={}

    def _text(self,item:dict[str,Any])->str:
        md=item.get("metadata") if isinstance(item.get("metadata"),dict) else {}
        parts=[
            item.get("summary"), item.get("source"), item.get("stage"),
            md.get("raw_excerpt"), md.get("ai_next_action"), md.get("error"),
            md.get("traceback"), md.get("diagnostic")
        ]
        return "\n".join(str(x) for x in parts if x)

    def _authorized(self, rel:str)->bool:
        from novelfinder.services.completion_autonomy_authority_a113 import authoritative_python_target
        return authoritative_python_target(rel)

    def _normalize_project_path(self,value:str)->str:
        s=str(value or "").strip().strip('"').strip("'").replace("\\","/")
        low=s.casefold()
        marker="/novelfinder/"
        idx=low.find(marker)
        if idx>=0:
            rel=s[idx+1:]
        elif low.endswith("/app.py") or low=="app.py":
            rel="app.py"
        elif low.startswith(("novelfinder/","pages/","devtools/")):
            rel=s
        else:
            return ""
        rel=rel.split("#",1)[0].split("?",1)[0]
        if "," in rel:
            rel=rel.split(",",1)[0]
        return rel

    def _traceback_paths(self,text:str)->list[str]:
        hits=[]
        for m in re.finditer(r'File\s+["\']([^"\']+\.py)["\']', str(text), flags=re.I):
            rel=self._normalize_project_path(m.group(1))
            if rel and self._authorized(rel) and (self.root/rel).is_file() and rel not in hits:
                hits.append(rel)
        return hits[:8]

    def _explicit_paths(self,text:str)->list[str]:
        hits=[]
        patterns=[
            r'(?i)([A-Za-z]:[\\/][^\r\n"\'<>|]+?\.py)',
            r'(?i)\b((?:novelfinder|pages|devtools)[\\/][A-Za-z0-9_./\\-]+?\.py)\b',
            r'(?i)\b(app\.py)\b',
        ]
        for pat in patterns:
            for m in re.finditer(pat,str(text)):
                rel=self._normalize_project_path(m.group(1))
                if rel and self._authorized(rel) and (self.root/rel).is_file() and rel not in hits:
                    hits.append(rel)
        return hits[:8]

    def direct_candidates(self,item:dict[str,Any])->list[dict[str,Any]]:
        text=self._text(item)
        out=[]
        tb=self._traceback_paths(text)
        for rel in tb:
            out.append({"file":rel,"source":"traceback","score":1.0,"direct":True})
        for rel in self._explicit_paths(text):
            if rel not in tb:
                out.append({"file":rel,"source":"explicit_path","score":0.96,"direct":True})
        return out

    def code_graph_candidates(self,item:dict[str,Any])->list[dict[str,Any]]:
        text=self._text(item)
        out=[]
        for row in self.graph.suspects(text,top_k=12):
            rel=str(row.get("file") or "")
            if self._authorized(rel):
                score=min(0.82,0.40+0.08*float(row.get("score") or 0))
                out.append({"file":rel,"source":"code_graph","score":score,"symbol":row.get("name"),"line":row.get("line"),"direct":False})
        return out[:12]

    def arise_candidates(self,item:dict[str,Any], timeout:float=2.0)->list[dict[str,Any]]:
        py=self.root/"tools"/"coding_helpers"/"arise"/".venv_novelfinder"/"Scripts"/"python.exe"
        if not py.is_file():
            self.last_arise_diagnostic={"status":"MISSING_VENV","python":str(py)}
            return []
        text=self._text(item)[:4000]
        code=r"""
import json,sys,traceback
from pathlib import Path
root=Path(sys.argv[1]); issue=sys.stdin.read()
diag={}
try:
    import arise
    diag["arise_file"]=getattr(arise,"__file__",None)
    diag["exports"]=[x for x in ("RetrievalSession","rank_suspect_regions","search_entities") if hasattr(arise,x)]
    try:
        from arise import RetrievalSession
        s=RetrievalSession.build(str(root))
        diag["session_ok"]=True
    except Exception as e:
        diag["session_error"]=type(e).__name__+":"+str(e)
        print(json.dumps({"diagnostic":diag,"rows":[]},ensure_ascii=False))
        raise SystemExit(0)
    rows=[]
    try:
        from arise import rank_suspect_regions
        rows=rank_suspect_regions(s.graph,s.entity_index,s.scope_index,issue_text=issue,top_k=8)
        diag["mode"]="rank_suspect_regions"
    except Exception as e:
        diag["rank_error"]=type(e).__name__+":"+str(e)
        try:
            from arise import search_entities
            rows=search_entities(s.graph,s.entity_index,issue,top_k=8)
            diag["mode"]="search_entities_fallback"
        except Exception as e2:
            diag["search_error"]=type(e2).__name__+":"+str(e2)
            rows=[]
    out=[]
    for r in rows:
        if hasattr(r,"to_dict"): d=r.to_dict()
        elif hasattr(r,"__dict__"): d=dict(r.__dict__)
        else: d={"repr":repr(r)}
        out.append(d)
    print(json.dumps({"diagnostic":diag,"rows":out},ensure_ascii=False,default=str))
except Exception as e:
    diag["fatal"]=type(e).__name__+":"+str(e)
    diag["traceback_tail"]=traceback.format_exc()[-3000:]
    print(json.dumps({"diagnostic":diag,"rows":[]},ensure_ascii=False))
"""
        try:
            p=subprocess.run([str(py),"-c",code,str(self.root)],input=text,capture_output=True,text=True,timeout=timeout)
            obj=json.loads((p.stdout or "").strip() or '{"diagnostic":{"status":"EMPTY"},"rows":[]}')
            self.last_arise_diagnostic={
                **(obj.get("diagnostic") or {}),
                "returncode":p.returncode,
                "stderr_tail":(p.stderr or "")[-2000:]
            }
            out=[]
            for r in obj.get("rows") or []:
                rel=str(r.get("file_path") or r.get("file") or "").replace("\\","/")
                try:
                    if os.path.isabs(rel):
                        rel=Path(rel).resolve().relative_to(self.root).as_posix()
                except Exception:
                    continue
                if self._authorized(rel):
                    score=float(r.get("score") or 0.0)
                    out.append({"file":rel,"source":"arise","score":max(0.0,min(0.95,score)),"symbol":r.get("name"),"line":r.get("start_line"),"direct":False})
            return out[:8]
        except subprocess.TimeoutExpired:
            self.last_arise_diagnostic={"status":"TIMEOUT","timeout_seconds":timeout}
            return []
        except Exception as e:
            self.last_arise_diagnostic={"status":"BRIDGE_EXCEPTION","error":type(e).__name__+":"+str(e)}
            return []

    def _finish(self,item,direct,graph,arise,arise_diag):
        by={}
        for row in direct+graph+arise:
            rel=row["file"]
            rec=by.setdefault(rel,{"file":rel,"sources":[],"scores":[],"evidence":[]})
            rec["sources"].append(row["source"])
            rec["scores"].append(float(row["score"]))
            rec["evidence"].append({k:v for k,v in row.items() if k!="file"})
        fused=[]
        for rel,rec in by.items():
            srcs=set(rec["sources"])
            independent=("code_graph" in srcs and "arise" in srcs)
            if "traceback" in srcs:
                confidence=1.0; authority=True; reason="direct_traceback"
            elif "explicit_path" in srcs:
                confidence=0.96; authority=True; reason="explicit_authoritative_path"
            elif independent:
                confidence=min(0.94,max(rec["scores"] or [0])+0.12); authority=confidence>=0.90; reason="independent_source_agreement"
            else:
                confidence=min(0.69,max(rec["scores"] or [0])); authority=False; reason="single_indirect_source_not_authoritative"
            rec["confidence"]=round(confidence,4)
            rec["authority_evidence"]=authority
            rec["authority_reason"]=reason
            fused.append(rec)
        fused.sort(key=lambda x:-x["confidence"])
        chosen=[x for x in fused if x["authority_evidence"] and x["confidence"]>=0.90][:3]
        return {
            "version":VERSION,
            "work_id":item.get("work_id"),
            "candidates":fused[:10],
            "target_files":[x["file"] for x in chosen],
            "confidence":chosen[0]["confidence"] if chosen else 0.0,
            "sources_used":sorted({s for x in fused for s in x["sources"]}),
            "authority_ready":bool(chosen),
            "arise_diagnostic":arise_diag,
            "authority_rule":"traceback_or_explicit_path_or_code_graph_plus_arise_agreement"
        }

    def fuse(self,item:dict[str,Any], *, use_arise:bool=True, **compat_options)->dict[str,Any]:
        # A1.13.13A.7: compatibilidade; timeout continua limitado pelo chamador.
        compat_options.pop("arise_timeout", None)
        if compat_options:
            raise TypeError("unsupported fuse options: " + ", ".join(sorted(compat_options)))
        direct=self.direct_candidates(item)
        graph=self.code_graph_candidates(item)

        # Fast path: direct evidence is already sufficient; never wait for ARISE.
        if direct:
            return self._finish(item,direct,graph,[],{"status":"SKIPPED_DIRECT_AUTHORITY"})

        arise=[]
        if use_arise:
            arise=self.arise_candidates(item)
        else:
            self.last_arise_diagnostic={"status":"SKIPPED_BY_CALLER"}
        return self._finish(item,direct,graph,arise,self.last_arise_diagnostic)
