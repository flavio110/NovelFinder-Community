
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from pathlib import Path
from datetime import datetime, timezone
import functools, json, os

VERSION="A1.13.12.10.13A.5.6.2.1.1"

def _now():
    return datetime.now(timezone.utc).isoformat()

class WorkerOwnershipPolicy:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.cfg=json.loads((self.root/"data/work_control/a5621_worker_gate.json").read_text(encoding="utf-8"))
        self.audit=self.root/"data/engineering_nervous_system/source_ownership/worker_enforcement.jsonl"
        self.audit.parent.mkdir(parents=True,exist_ok=True)

    def norm(self,p):
        return str(p or "").replace("\\","/").lstrip("./")

    def forbidden(self,p):
        n="/"+self.norm(p).casefold()
        return any(x.casefold() in n for x in self.cfg["ownership"]["forbidden_fragments"])

    def owned(self,p):
        n=self.norm(p).casefold()
        if self.forbidden(n):
            return False
        return any(n==x.casefold() or n.startswith(x.casefold()) for x in self.cfg["ownership"]["allowed_prefixes"])

    def edit_path(self,e):
        if isinstance(e,dict):
            return e.get("path") or e.get("target_file") or e.get("file") or ""
        return ""

    def record(self,obj):
        row={"version":VERSION,"at":_now(),**obj}
        with self.audit.open("a",encoding="utf-8") as f:
            f.write(json.dumps(row,ensure_ascii=False,default=str)+"\n")

    def filter_edits(self,edits,stage):
        kept=[];blocked=[]
        for e in list(edits or []):
            p=self.edit_path(e)
            if not p or not self.owned(p):
                blocked.append({"path":p,"stage":stage})
            else:
                kept.append(e)
        if blocked:
            self.record({"event":"OWNERSHIP_BLOCK","stage":stage,"blocked":blocked})
        return kept,blocked

    def ranked_code_route(self):
        try:
            from novelfinder.services.universal_provider_identity_expansion_a5 import UniversalProviderIdentityExpansion
            rows=UniversalProviderIdentityExpansion(self.root).ranked(
                self.cfg["ai"]["required_capabilities"]
            )
            return rows[0] if rows else None
        except Exception as e:
            self.record({"event":"AI_ROUTE_ERROR","error":type(e).__name__+":"+str(e)})
            return None

    def apply_ai_env_hints(self):
        route=self.ranked_code_route()
        if not route:
            return None,{}
        old={}
        if str(route.get("provider_hint") or "")=="ollama":
            model=str(route.get("model_id") or "")
            for key in self.cfg["ai"]["set_env_hints"]:
                old[key]=os.environ.get(key)
                os.environ[key]=model
        self.record({"event":"AI_ROUTE_PREFLIGHT","provider":route.get("provider_hint"),
                     "model":route.get("model_id"),"protocol":route.get("protocol"),
                     "effective_score":route.get("effective_score")})
        return route,old

    def restore_env(self,old):
        for k,v in old.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v

def install_worker_guards(worker_cls):
    if getattr(worker_cls,"_nf_a5621_installed",False):
        return worker_cls

    original_validate=getattr(worker_cls,"_validate_edits",None)
    original_apply=getattr(worker_cls,"_apply",None)
    original_ask_ai=getattr(worker_cls,"_ask_ai",None)

    if callable(original_validate):
        @functools.wraps(original_validate)
        def validate_guard(self,edits,*args,**kwargs):
            policy=policy_dynamic_value('dyn_6700d45e0a0c0563df8c0a4e', WorkerOwnershipPolicy(Path(self.root)))
            kept,_=policy.filter_edits(edits,"before_validate")
            return original_validate(self,kept,*args,**kwargs)
        worker_cls._validate_edits=policy_dynamic_value('dyn_901acf6f8c7092a9f561c4af', validate_guard)

    if callable(original_apply):
        @functools.wraps(original_apply)
        def apply_guard(self,edits,*args,**kwargs):
            policy=policy_dynamic_value('dyn_98531de309767962fbeadfbd', WorkerOwnershipPolicy(Path(self.root)))
            kept,blocked=policy.filter_edits(edits,"before_apply")
            if blocked and not kept:
                policy.record({"event":"APPLY_ABORTED_ALL_TARGETS_FORBIDDEN"})
                return {"status":"OWNERSHIP_BLOCKED","changed":[],"blocked":blocked,
                        "third_party_source_mutation":False}
            return original_apply(self,kept,*args,**kwargs)
        worker_cls._apply=policy_dynamic_value('dyn_64053d35eb44ed7a15399e04', apply_guard)

    if callable(original_ask_ai):
        @functools.wraps(original_ask_ai)
        def ask_ai_guard(self,*args,**kwargs):
            policy=policy_dynamic_value('dyn_bbd36ae84ef781acb9be0d3e', WorkerOwnershipPolicy(Path(self.root)))
            route,old=policy.apply_ai_env_hints()
            try:
                result=original_ask_ai(self,*args,**kwargs)
                if isinstance(result,dict):
                    result.setdefault("_a5621_ai_route",route)
                return result
            finally:
                policy.restore_env(old)
        worker_cls._ask_ai=policy_dynamic_value('dyn_0dea5988daa000d9acdf1d9f', ask_ai_guard)

    worker_cls._nf_a5621_installed=True
    return worker_cls
