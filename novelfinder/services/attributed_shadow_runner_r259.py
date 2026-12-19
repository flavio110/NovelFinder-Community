from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

VERSION = "LCF-R2.5.9-attributed-shadow-runner"
R258_REQUIRED_SHA256 = "C9FC70F2A16742E4417EF0C27DE46CBB74CE30A8E4D574B6DAF668BB4E4F4B1E"
R257_REQUIRED_SHA256 = "54AD7A8FF4701EADA26805A2EAA3EAC8F913B1FBDCB845FF2CFBE9FBF21BEAD6"
R251_REQUIRED_SHA256 = "E1C04E0D57DDB0095BFEC3D2F6EA715788CEE9948C1A0F5E8CA23858EFDE568C"
UNIT_VERIFIER_REQUIRED_SHA256 = "190921D871DE1D74ED71406E98E61E8B2FE4D41CB920E70F1856EFA854B95598"
R257_VERSION = "LCF-R2.5.7-shadow-evidence-bindings"
R258_VERSION = "LCF-R2.5.8-causal-experience-artifact-attribution"
DEFAULT_ROOT = derive_project_root()
UNIT_VERIFIER_PATH = "novelfinder/services/unit_dimension_verifier_r242.py"

CANARY_PROMPT = (
    "Canario causal matematico local. Um corpo de massa 2 kg possui aceleracao de 6 m/s^2. "
    "Calcule a forca pela relacao F = m*a. Responda somente no formato VALUE=<numero>; UNIT=<unidade SI>, sem explicacao."
)
CANARY_SYSTEM = (
    "Esta e uma medicao local atribuida. Use matematica/fisica. "
    "Responda somente uma linha no formato VALUE=<numero>; UNIT=<unidade SI>."
)

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "math_physics_primary_foundation": True,
    "source_mutation": False,
    "production_binding_activation": False,
    "r253_forwarding": False,
    "student_training_started": False,
    "automatic_weight_training": False,
    "fixed_math_canary_only": True,
    "proof_mode": "wrapper_hash_bound_input",
    "relation_mode": "exact_response_utf8",
    "cpu_pause_percent": 82.0,
    "ram_floor_mb": 4096.0,
    "teacher_max_tokens": 96,
}

def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()

def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def sha_text(text: str) -> str:
    return sha_bytes(str(text).encode("utf-8"))

def sha_file(path: Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024), b''): h.update(b)
    return h.hexdigest()

def canonical_json(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def load_json(path: Path, default: Any=None) -> Any:
    try: return json.loads(path.read_text(encoding='utf-8-sig'))
    except Exception: return default

def load_jsonl(path: Path) -> list[dict[str, Any]]:
    out=[]
    if not path.exists(): return out
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        try: obj=json.loads(line)
        except Exception: continue
        if isinstance(obj,dict): out.append(obj)
    return out

def append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a',encoding='utf-8',newline='\n') as f:
        f.write(json.dumps(dict(payload),ensure_ascii=False,separators=(",",":"))+'\n')
        f.flush()
        try: os.fsync(f.fileno())
        except Exception: pass

def atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True,exist_ok=True)
    t=path.with_suffix(path.suffix+'.tmp')
    t.write_text(json.dumps(dict(payload),ensure_ascii=False,indent=2),encoding='utf-8')
    os.replace(t,path)

def load_module(path: Path, name: str):
    spec=importlib.util.spec_from_file_location(name,path)
    if spec is None or spec.loader is None: raise ImportError(path)
    mod=importlib.util.module_from_spec(spec)
    sys.modules[name]=mod
    spec.loader.exec_module(mod)
    return mod

def safe_under(root: Path, value: str) -> Path | None:
    try:
        p=Path(value)
        if not p.is_absolute(): p=root/Path(str(value).replace('\\','/'))
        p=p.resolve(); p.relative_to(root.resolve()); return p
    except Exception: return None

def rel_posix(root: Path, p: Path) -> str:
    return p.resolve().relative_to(root.resolve()).as_posix()

def _parse_canary(text: str) -> tuple[float | None, str]:
    m=re.search(r"VALUE\s*=\s*([-+]?\d+(?:[\.,]\d+)?)\s*;\s*UNIT\s*=\s*([^;\r\n]+)",str(text),flags=re.I)
    if not m: return None,''
    try: value=float(m.group(1).replace(',','.'))
    except Exception: value=None
    return value,m.group(2).strip()

class AttributedShadowRunnerR259:
    def __init__(self, root: Path | str | None=None, *, teacher_runner: Callable[[Path], Mapping[str,Any]] | None=None, resource_probe: Callable[[], Mapping[str,Any]] | None=None):
        self.root=Path(root) if root is not None else DEFAULT_ROOT
        self.r258_path=self.root/'novelfinder/services/causal_experience_artifact_attribution_r258.py'
        self.r257_path=self.root/'novelfinder/services/shadow_evidence_bindings_r257.py'
        self.r251_path=self.root/'novelfinder/services/cognitive_integration_r25.py'
        self.unit_path=self.root/UNIT_VERIFIER_PATH
        self.registry_path=self.root/'data/runtime/shadow_evidence_bindings_r257/shadow_binding_registry.json'
        self.observation_ledger=self.root/'data/runtime/shadow_evidence_bindings_r257/shadow_observations.jsonl'
        self.shadow_event_ledger=self.root/'data/runtime/shadow_evidence_bindings_r257/shadow_binding_events.jsonl'
        self.pending_ledger=self.root/'data/experience/cognitive_integration_r25/pending_experiences.jsonl'
        self.config_path=self.root/'data/settings/attributed_shadow_runner_r259.json'
        self.runtime_dir=self.root/'data/runtime/attributed_shadow_runner_r259'
        self.diag_dir=self.root/'data/diagnostics/attributed_shadow_runner_r259'
        self.artifact_dir=self.runtime_dir/'artifacts'
        self.run_ledger=self.runtime_dir/'attributed_runs.jsonl'
        self.event_ledger=self.runtime_dir/'events.jsonl'
        self.latest_path=self.diag_dir/'attributed_shadow_runner_latest.json'
        self.config=self._load_config()
        self.teacher_runner=teacher_runner
        self.resource_probe=policy_dynamic_value('dyn_7ae76123dbd0a9759adee2e2', resource_probe)
        for p in (self.runtime_dir,self.diag_dir,self.artifact_dir): p.mkdir(parents=True,exist_ok=True)
        self._check_base_integrity()
        r258m=load_module(self.r258_path,f'nf_r258_for_r259_{os.getpid()}_{id(self)}')
        self.r258=r258m.CausalExperienceArtifactAttributionR258(root=self.root)

    def _load_config(self)->dict[str,Any]:
        cfg=json.loads(json.dumps(DEFAULT_CONFIG)); old=load_json(self.config_path,{})
        if isinstance(old,dict): cfg.update({k:v for k,v in old.items() if k in cfg})
        cfg.update({"version":VERSION,"local_only":True,"candidate_only":True,"source_mutation":False,"production_binding_activation":False,"r253_forwarding":False,"student_training_started":False,"automatic_weight_training":False,"fixed_math_canary_only":True})
        return cfg

    def _check_base_integrity(self)->None:
        for label,path,expected in (
            ('r258',self.r258_path,R258_REQUIRED_SHA256),('r257',self.r257_path,R257_REQUIRED_SHA256),('r251',self.r251_path,R251_REQUIRED_SHA256),('unit_verifier',self.unit_path,UNIT_VERIFIER_REQUIRED_SHA256)):
            if not path.is_file(): raise RuntimeError(f'{label} service missing')
            got=sha_file(path)
            if got.casefold()!=expected.casefold(): raise RuntimeError(f'{label} source drift: {got} != {expected}')
        reg=load_json(self.registry_path,{})
        if not isinstance(reg,dict) or str(reg.get('version') or '')!=R257_VERSION: raise RuntimeError('R2.5.7 registry missing')
        if int(reg.get('shadow_binding_active_count') or 0)!=20 or int(reg.get('production_binding_active_count') or 0)!=0: raise RuntimeError('R2.5.7 registry is not the selected 20 shadow-only state')
        matches=[b for b in reg.get('bindings') or [] if isinstance(b,dict) and str(b.get('source_path') or '').replace('\\','/')==UNIT_VERIFIER_PATH]
        if len(matches)!=1: raise RuntimeError('selected unit-dimension verifier binding is missing or ambiguous')
        b=matches[0]
        if str(b.get('source_sha256') or '').casefold()!=UNIT_VERIFIER_REQUIRED_SHA256.casefold() or b.get('kind')!='math_physics_verifier' or b.get('shadow_active') is not True or b.get('production_active') is True: raise RuntimeError('unit verifier shadow binding contract mismatch')

    def _binding(self)->dict[str,Any]:
        reg=load_json(self.registry_path,{})
        for b in reg.get('bindings') or []:
            if isinstance(b,dict) and str(b.get('source_path') or '').replace('\\','/')==UNIT_VERIFIER_PATH:
                if sha_file(self.unit_path).casefold()!=str(b.get('source_sha256') or '').casefold(): raise RuntimeError('unit verifier source drift')
                return b
        raise KeyError('unit verifier binding not found')

    def _last_hash(self,path:Path,field:str)->str|None:
        rows=load_jsonl(path); return (str(rows[-1].get(field) or '') or None) if rows else None

    def _event(self,payload:Mapping[str,Any])->dict[str,Any]:
        row={"schema":"novelfinder.attributed_shadow_runner_event.r259","created_at":utcnow(),**dict(payload),"previous_event_hash":self._last_hash(self.event_ledger,'event_hash'),"r253_forwarded":False,"student_training_started":False}
        clone=dict(row); row['event_hash']=sha_text(canonical_json(clone)); append_jsonl(self.event_ledger,row); return row

    def _append_shadow_event(self,payload:Mapping[str,Any])->dict[str,Any]:
        row={"schema":"novelfinder.shadow_binding_event.r257","created_at":utcnow(),**dict(payload),"previous_event_hash":self._last_hash(self.shadow_event_ledger,'event_hash'),"r253_forwarded":False,"student_training_started":False}
        clone=dict(row); row['event_hash']=sha_text(canonical_json(clone)); append_jsonl(self.shadow_event_ledger,row); return row

    def _resource_state(self)->dict[str,Any]:
        if self.resource_probe is not None: return dict(self.resource_probe())
        try:
            import psutil
            return {"cpu_percent":float(psutil.cpu_percent(interval=0.35)),"available_ram_mb":round(float(psutil.virtual_memory().available)/(1024*1024),2)}
        except Exception as exc:
            return {"cpu_percent":0.0,"available_ram_mb":999999.0,"probe_error":type(exc).__name__}

    def _prior_pass(self)->dict[str,Any]|None:
        for r in reversed(load_jsonl(self.run_ledger)):
            if r.get('verdict')=='PASS' and r.get('certificate_status')=='CERTIFIED' and r.get('causal_attribution_valid') is True: return r
        return None

    def _run_teacher(self)->dict[str,Any]:
        if self.teacher_runner is not None: return dict(self.teacher_runner(self.root))
        mod=load_module(self.r251_path,f'nf_r251_for_r259_{os.getpid()}_{id(self)}')
        svc=mod.CognitiveIntegrationR25(root=self.root)
        return dict(svc.run(CANARY_PROMPT,system=CANARY_SYSTEM,max_tokens=int(self.config.get('teacher_max_tokens',96))))

    def _pending(self,eid:str)->dict[str,Any]:
        for row in load_jsonl(self.pending_ledger):
            if str(row.get('id') or '')==str(eid): return row
        raise KeyError('new teacher experience not found in pending ledger')

    def _record_causal_observation(self,*,binding:Mapping[str,Any],experience_id:str,verdict:str,details:Mapping[str,Any],run_id:str)->dict[str,Any]:
        verdict=str(verdict).upper()
        if verdict not in {'PASS','FAIL'}: raise ValueError('causal canary must be conclusive PASS or FAIL')
        clean=dict(details)
        core={"binding_id":str(binding.get('binding_id') or ''),"verdict":verdict,"details":clean,"experience_id":str(experience_id),"origin":"r259_attributed_math_canary"}
        oid=sha_text('r259-observation:'+canonical_json(core))[:32]
        fp=sha_text(canonical_json(core))
        for old in load_jsonl(self.observation_ledger):
            if str(old.get('observation_id') or '')==oid:
                if str(old.get('fingerprint') or '')!=fp: raise RuntimeError('observation_id collision')
                return old
        row={"schema":"novelfinder.shadow_observation.r257","created_at":utcnow(),"observation_id":oid,"fingerprint":fp,"binding_id":binding.get('binding_id'),"candidate_id":binding.get('candidate_id'),"source_path":binding.get('source_path'),"source_sha256":binding.get('source_sha256'),"kind":binding.get('kind'),"verdict":verdict,"details":clean,"experience_id":str(experience_id),"origin":"r259_attributed_math_canary","producer_run_id":run_id,"raw_output_persisted":False,"production_binding_active":False,"r253_forwarded":False,"r253_forwarding_block_reason":"R259_CERTIFICATE_ONLY_NO_FORWARDING","candidate_for_training":False,"student_training_started":False}
        append_jsonl(self.observation_ledger,row)
        self._append_shadow_event({"event":"ATTRIBUTED_SHADOW_OBSERVATION_RECORDED","observation_id":oid,"binding_id":binding.get('binding_id'),"kind":binding.get('kind'),"verdict":verdict,"observation_fingerprint":fp,"experience_id_sha256":sha_text(str(experience_id)),"attribution_id":clean.get('attribution_id'),"consumer_artifact_sha256":clean.get('consumer_artifact_sha256'),"raw_output_persisted":False})
        return row

    def run_math_canary(self)->dict[str,Any]:
        prior=self._prior_pass()
        if prior:
            out={"version":VERSION,"status":"ALREADY_PROVEN","run_id":prior.get('run_id'),"experience_id":prior.get('experience_id'),"certificate_id":prior.get('certificate_id'),"verdict":"PASS","r253_forwarded":False,"candidate_for_training":0,"student_training_started":False}
            atomic_json(self.latest_path,out); return out
        state=self._resource_state(); cpu=policy_dynamic_value('dyn_985fd96580946d51357c10a8', float(state.get('cpu_percent') or 0.0)); ram=float(state.get('available_ram_mb') or 0.0)
        if cpu>=policy_dynamic_value('dyn_4b22daa7aa9cbc15741ce248', float(self.config.get('cpu_pause_percent',82.0))) or ram<policy_dynamic_value('dyn_999be83dda282121fe6cac32', float(self.config.get('ram_floor_mb',4096.0))):
            out={"version":VERSION,"status":"DEFERRED_RESOURCE_PRESSURE","resource_state":state,"r253_forwarded":False,"candidate_for_training":0,"student_training_started":False}
            atomic_json(self.latest_path,out); return out
        run_id=uuid.uuid4().hex
        self._event({"event":"ATTRIBUTED_CANARY_STARTED","run_id":run_id,"prompt_sha256":sha_text(CANARY_PROMPT),"raw_prompt_persisted_by_r259":False})
        teacher=self._run_teacher()
        if str(teacher.get('status') or '')=='deferred_for_action':
            out={"version":VERSION,"status":"DEFERRED_FOR_ACTION","run_id":run_id,"r253_forwarded":False,"candidate_for_training":0,"student_training_started":False}; atomic_json(self.latest_path,out); return out
        if str(teacher.get('status') or '')!='ok' or not teacher.get('experience_id'):
            out={"version":VERSION,"status":"TEACHER_FAILED","run_id":run_id,"teacher_status":teacher.get('status'),"r253_forwarded":False,"candidate_for_training":0,"student_training_started":False}; atomic_json(self.latest_path,out); return out
        eid=str(teacher['experience_id']); pending=self._pending(eid); response=str(pending.get('assistant_response') or '')
        if not response.strip(): raise RuntimeError('pending experience response is empty')
        artifact=self.artifact_dir/f'{eid}.txt'; artifact.write_bytes(response.encode('utf-8'))
        artifact_sha=sha_file(artifact)
        exp_binding=self.r258.bridge.experience_binding(eid)
        if artifact_sha.casefold()!=str(exp_binding.get('response_sha256') or '').casefold(): raise RuntimeError('materialized artifact is not byte-exact pending response')
        binding=self._binding()
        ticket=self.r258.create_ticket(experience_id=eid,artifact_path=str(artifact),binding_id=str(binding.get('binding_id')),relation_mode='exact_response_utf8',artifact_role='fixed_math_canary_teacher_response')
        aid=str(ticket.get('attribution_id') or ''); token=str(ticket.get('attribution_token') or '')
        if not aid or not token: raise RuntimeError('R2.5.8 did not issue attribution ticket/token')
        consumed=artifact.read_bytes(); consumed_sha=sha_bytes(consumed)
        if consumed_sha.casefold()!=artifact_sha.casefold(): raise RuntimeError('consumer read did not match ticket artifact')
        decoded=consumed.decode('utf-8',errors='strict'); value,unit=_parse_canary(decoded)
        verifier=load_module(self.unit_path,f'nf_unit_r242_for_r259_{os.getpid()}_{run_id[:8]}')
        check=verifier.dimensional_compatibility_local(unit,'newton')
        numeric_ok=bool(value is not None and math.isfinite(value) and abs(float(value)-12.0)<=1e-9)
        dimensional_ok=bool(getattr(check,'known',False) and getattr(check,'compatible',False))
        symbolic_ok=bool(numeric_ok and dimensional_ok)
        verdict='PASS' if symbolic_ok else 'FAIL'
        verifier_fp=sha_text(canonical_json({"verifier_source_sha256":sha_file(self.unit_path),"artifact_sha256":artifact_sha,"numeric_ok":numeric_ok,"dimensional_ok":dimensional_ok,"expected_value":12.0,"expected_unit":"newton","parsed_value_sha256":sha_text(str(value)) if value is not None else None,"parsed_unit_sha256":sha_text(unit) if unit else None}))
        details={"verifier_status":"PASS" if verdict=='PASS' else "FAIL","numeric_ok":numeric_ok,"dimensional_ok":dimensional_ok,"symbolic_ok":symbolic_ok,"verifier_fingerprint":verifier_fp,"elapsed_seconds":0.0,"attribution_id":aid,"consumer_artifact_sha256":consumed_sha,"attribution_token_sha256":sha_text(token),"causal_proof_mode":"wrapper_hash_bound_input"}
        obs=self._record_causal_observation(binding=binding,experience_id=eid,verdict=verdict,details=details,run_id=run_id)
        oid=str(obs.get('observation_id') or '')
        receipt_id=sha_text('r259-receipt:'+aid+':'+oid+':'+run_id)[:40]
        receipt={"schema":"novelfinder.causal_outcome_receipt.r258","receipt_id":receipt_id,"attribution_id":aid,"observation_id":oid,"experience_id":eid,"binding_id":binding.get('binding_id'),"consumer_artifact_sha256":consumed_sha,"proof_mode":"wrapper_hash_bound_input","attribution_token":token,"producer_run_id":run_id}
        cert=self.r258.ingest_receipt(receipt,origin='r259_direct_attributed_runner')
        row={"schema":"novelfinder.attributed_shadow_run.r259","version":VERSION,"created_at":utcnow(),"run_id":run_id,"experience_id":eid,"role":pending.get('role'),"teacher_model":pending.get('teacher_model'),"artifact_path":rel_posix(self.root,artifact),"artifact_sha256":artifact_sha,"binding_id":binding.get('binding_id'),"binding_source_path":binding.get('source_path'),"binding_source_sha256":binding.get('source_sha256'),"attribution_id":aid,"observation_id":oid,"certificate_id":cert.get('certificate_id'),"certificate_status":cert.get('status'),"causal_attribution_valid":cert.get('causal_attribution_valid') is True,"verdict":verdict,"numeric_ok":numeric_ok,"dimensional_ok":dimensional_ok,"proof_mode":"wrapper_hash_bound_input","raw_prompt_persisted_by_r259":False,"raw_response_persisted_in_run_ledger":False,"artifact_scope":"fixed_math_canary_only","forward_eligible":bool(cert.get('forward_eligible')),"r253_forwarded":False,"candidate_for_training":0,"student_training_started":False}
        append_jsonl(self.run_ledger,row)
        self._event({"event":"ATTRIBUTED_CANARY_CERTIFIED","run_id":run_id,"experience_id_sha256":sha_text(eid),"artifact_sha256":artifact_sha,"binding_id":binding.get('binding_id'),"observation_id":oid,"certificate_id":cert.get('certificate_id'),"verdict":verdict,"forward_eligible":bool(cert.get('forward_eligible')),"r253_forwarded":False})
        out={"version":VERSION,"status":"PASS" if str(cert.get('status'))=='CERTIFIED' else "PARTIAL","run_id":run_id,"experience_id":eid,"teacher_model":pending.get('teacher_model'),"role":pending.get('role'),"artifact_sha256":artifact_sha,"binding_id":binding.get('binding_id'),"binding_source_path":binding.get('source_path'),"attribution_id":aid,"observation_id":oid,"certificate_id":cert.get('certificate_id'),"certificate_status":cert.get('status'),"verdict":verdict,"numeric_ok":numeric_ok,"dimensional_ok":dimensional_ok,"causal_attribution_valid":cert.get('causal_attribution_valid') is True,"forward_eligible":bool(cert.get('forward_eligible')),"r253_forwarded":False,"candidate_for_training":0,"student_training_started":False,"raw_output_persisted":False}
        atomic_json(self.latest_path,out); return out

    def audit_chain(self,path:Path)->dict[str,Any]:
        rows=load_jsonl(path); prev=None; errors=[]
        for i,row in enumerate(rows):
            if row.get('previous_event_hash')!=prev: errors.append({"index":i,"error":"previous_hash_mismatch"})
            clone=dict(row); expected=str(clone.pop('event_hash','')); actual=sha_text(canonical_json(clone))
            if expected!=actual: errors.append({"index":i,"error":"event_hash_mismatch"})
            prev=expected or None
        return {"status":"PASS" if not errors else "FAIL","events":len(rows),"errors":errors}

    def audit(self)->dict[str,Any]:
        errors=[]
        try: self._check_base_integrity()
        except Exception as exc: errors.append({"error":"base_integrity","detail":f'{type(exc).__name__}: {exc}'})
        try:
            r258_a=self.r258.audit()
            if r258_a.get('status')!='PASS': errors.append({"error":"r258_audit","detail":r258_a.get('errors')})
        except Exception as exc: r258_a={"status":"ERROR"}; errors.append({"error":"r258_audit_exception","detail":f'{type(exc).__name__}: {exc}'})
        try:
            m=load_module(self.r257_path,f'nf_r257_audit_for_r259_{os.getpid()}_{id(self)}')
            r257_a=m.ShadowEvidenceBindingsR257(root=self.root).audit()
            if r257_a.get('status')!='PASS': errors.append({"error":"r257_audit","detail":r257_a.get('errors')})
        except Exception as exc: r257_a={"status":"ERROR"}; errors.append({"error":"r257_audit_exception","detail":f'{type(exc).__name__}: {exc}'})
        chain=self.audit_chain(self.event_ledger)
        if chain['status']!='PASS': errors.append({"error":"r259_event_chain"})
        certs={str(c.get('certificate_id') or ''):c for c in load_jsonl(self.r258.certificate_ledger)}
        runs=load_jsonl(self.run_ledger)
        for r in runs:
            p=safe_under(self.root,str(r.get('artifact_path') or ''))
            if p is None or not p.is_file() or sha_file(p).casefold()!=str(r.get('artifact_sha256') or '').casefold(): errors.append({"run_id":r.get('run_id'),"error":"artifact_drift_or_missing"})
            cid=str(r.get('certificate_id') or '')
            if cid and cid not in certs: errors.append({"run_id":r.get('run_id'),"error":"certificate_missing"})
            elif cid and certs[cid].get('r253_forwarded') is True: errors.append({"run_id":r.get('run_id'),"error":"unexpected_r253_forwarding"})
        report={"version":VERSION,"status":"PASS" if not errors else "DRIFT_OR_INVALID","runs":len(runs),"certified_runs":sum(1 for r in runs if r.get('certificate_status')=='CERTIFIED'),"passed_certified_runs":sum(1 for r in runs if r.get('certificate_status')=='CERTIFIED' and r.get('verdict')=='PASS'),"r258_status":r258_a.get('status'),"r257_status":r257_a.get('status'),"r259_event_chain":chain,"r253_forwarding_count":0,"candidate_for_training":0,"errors":errors,"student_training_started":False,"automatic_weight_training":False}
        atomic_json(self.diag_dir/'audit_latest.json',report); return report

    def status(self)->dict[str,Any]:
        a=self.audit(); prior=self._prior_pass(); return {"version":VERSION,"enabled":True,"local_only":True,"candidate_only":True,"math_physics_primary_foundation":True,"fixed_math_canary_only":True,"proof_mode":"wrapper_hash_bound_input","relation_mode":"exact_response_utf8","selected_binding_source":UNIT_VERIFIER_PATH,"runs":a['runs'],"certified_runs":a['certified_runs'],"passed_certified_runs":a['passed_certified_runs'],"first_causal_certificate_proven":bool(prior),"r253_forwarding":False,"r253_forwarding_count":0,"candidate_for_training":0,"audit":a,"student_training_started":False,"automatic_weight_training":False}

def main(argv:Sequence[str]|None=None)->int:
    p=argparse.ArgumentParser(); p.add_argument('command',choices=['status','audit','run-math-canary']); p.add_argument('--root',default=str(DEFAULT_ROOT)); a=p.parse_args(argv)
    svc=AttributedShadowRunnerR259(a.root)
    out=svc.status() if a.command=='status' else svc.audit() if a.command=='audit' else svc.run_math_canary()
    print(json.dumps(out,ensure_ascii=False,indent=2))
    status=str(out.get('status') or out.get('audit',{}).get('status') or 'PASS')
    return 0 if status in {'PASS','ALREADY_PROVEN','DEFERRED_RESOURCE_PRESSURE','DEFERRED_FOR_ACTION','TEACHER_FAILED','PARTIAL'} else 4
if __name__=='__main__': raise SystemExit(main())
