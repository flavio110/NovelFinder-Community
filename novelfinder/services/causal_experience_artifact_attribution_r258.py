from __future__ import annotations
from novelfinder.core.config import derive_project_root

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

VERSION = "LCF-R2.5.8-causal-experience-artifact-attribution"
R257_VERSION = "LCF-R2.5.7-shadow-evidence-bindings"
R257_REQUIRED_SHA256 = "54AD7A8FF4701EADA26805A2EAA3EAC8F913B1FBDCB845FF2CFBE9FBF21BEAD6"
R253_REQUIRED_SHA256 = "86C5DB8B0C1BAE5CCF57F6227B02A5449F063E6E1583EF40C6EC00E6A0BD048D"
R254_REQUIRED_SHA256 = "6ED4E4811E24B75CAE2D2F1D866E88DC65CB78DAAF1F15E950E6ECDC61A13967"
DEFAULT_ROOT = derive_project_root()

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "math_physics_primary_foundation": True,
    "source_mutation": False,
    "r253_forwarding": False,
    "student_training_started": False,
    "automatic_weight_training": False,
    "allow_operational_smoke": False,
    "raw_experience_text_persisted": False,
    "strong_proof_modes": ["wrapper_hash_bound_input", "producer_echoed_input_hash", "verified_sandbox_mount"],
    "relation_modes": ["direct_consumer_hash", "exact_response_utf8", "deterministic_transform_manifest"],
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
        if isinstance(obj, dict): out.append(obj)
    return out

def atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    t=path.with_suffix(path.suffix+'.tmp')
    t.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(t,path)

def append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":"))+'\n')
        f.flush()
        try: os.fsync(f.fileno())
        except Exception: pass

def load_module(path: Path, name: str):
    spec=importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None: raise ImportError(path)
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod

def safe_under(root: Path, value: str) -> Path | None:
    try:
        p=Path(value)
        if not p.is_absolute(): p=root/Path(str(value).replace('\\','/'))
        p=p.resolve(); p.relative_to(root.resolve()); return p
    except Exception: return None

def rel_posix(root: Path, p: Path) -> str:
    return p.resolve().relative_to(root.resolve()).as_posix()

class CausalExperienceArtifactAttributionR258:
    def __init__(self, root: Path | str | None=None):
        self.root=Path(root) if root is not None else DEFAULT_ROOT
        self.r257_path=self.root/'novelfinder/services/shadow_evidence_bindings_r257.py'
        self.r253_path=self.root/'novelfinder/services/ground_truth_outcome_bridge_r253.py'
        self.r254_path=self.root/'novelfinder/services/real_producer_adapters_r254.py'
        self.r257_runtime=self.root/'data/runtime/shadow_evidence_bindings_r257'
        self.registry_path=self.r257_runtime/'shadow_binding_registry.json'
        self.observation_ledger=self.r257_runtime/'shadow_observations.jsonl'
        self.config_path=self.root/'data/settings/causal_experience_artifact_attribution_r258.json'
        self.runtime_dir=self.root/'data/runtime/causal_experience_artifact_attribution_r258'
        self.diag_dir=self.root/'data/diagnostics/causal_experience_artifact_attribution_r258'
        self.ticket_ledger=self.runtime_dir/'attribution_tickets.jsonl'
        self.certificate_ledger=self.runtime_dir/'causal_certificates.jsonl'
        self.event_ledger=self.runtime_dir/'causal_events.jsonl'
        self.receipt_inbox=self.runtime_dir/'receipts_inbox'
        self.receipt_archive=self.runtime_dir/'receipts_archive'
        self.receipt_rejected=self.runtime_dir/'receipts_rejected'
        self.latest_path=self.diag_dir/'causal_attribution_latest.json'
        self.config=self._load_config()
        for p in (self.runtime_dir,self.diag_dir,self.receipt_inbox,self.receipt_archive,self.receipt_rejected): p.mkdir(parents=True,exist_ok=True)
        self._check_base_integrity()
        mod=load_module(self.r253_path, f'nf_r253_for_r258_{os.getpid()}_{id(self)}')
        self.bridge=mod.GroundTruthOutcomeBridgeR253(root=self.root)

    def _load_config(self) -> dict[str, Any]:
        cfg=json.loads(json.dumps(DEFAULT_CONFIG)); old=load_json(self.config_path,{})
        if isinstance(old,dict):
            for k in ('strong_proof_modes','relation_modes'):
                if k in old and isinstance(old[k],list): cfg[k]=old[k]
        cfg.update({"version":VERSION,"local_only":True,"candidate_only":True,"source_mutation":False,"r253_forwarding":False,"student_training_started":False,"automatic_weight_training":False,"raw_experience_text_persisted":False})
        return cfg

    def _check_base_integrity(self) -> None:
        for label,path,expected in (("r257",self.r257_path,R257_REQUIRED_SHA256),("r253",self.r253_path,R253_REQUIRED_SHA256),("r254",self.r254_path,R254_REQUIRED_SHA256)):
            if not path.is_file(): raise RuntimeError(f'{label} service missing')
            got=sha_file(path)
            if got.casefold()!=expected.casefold(): raise RuntimeError(f'{label} source drift: {got} != {expected}')
        reg=load_json(self.registry_path,{})
        if not isinstance(reg,dict) or str(reg.get('version') or '')!=R257_VERSION: raise RuntimeError('R2.5.7 registry missing or wrong version')
        if int(reg.get('shadow_binding_active_count') or 0)!=int(reg.get('selected_count') or 0) or int(reg.get('selected_count') or 0)<=0: raise RuntimeError('R2.5.7 shadow registry not fully active')
        if int(reg.get('production_binding_active_count') or 0)!=0 or bool(reg.get('source_mutation')): raise RuntimeError('R2.5.7 production/source mutation contract violated')
        for b in reg.get('bindings') or []:
            if isinstance(b,dict) and b.get('r253_forwarding_allowed') is True: raise RuntimeError('R2.5.7 forwarding unexpectedly enabled')

    def _registry_map(self) -> dict[str,dict[str,Any]]:
        reg=load_json(self.registry_path,{})
        return {str(x['binding_id']):x for x in reg.get('bindings') or [] if isinstance(x,dict) and x.get('binding_id')}
    def _tickets(self) -> dict[str,dict[str,Any]]:
        return {str(x['attribution_id']):x for x in load_jsonl(self.ticket_ledger) if x.get('attribution_id')}
    def _certs(self) -> dict[str,dict[str,Any]]:
        return {str(x['certificate_id']):x for x in load_jsonl(self.certificate_ledger) if x.get('certificate_id')}
    def _observations(self) -> dict[str,dict[str,Any]]:
        return {str(x['observation_id']):x for x in load_jsonl(self.observation_ledger) if x.get('observation_id')}
    def _last_hash(self, path: Path, field: str) -> str | None:
        rows=load_jsonl(path); return str(rows[-1].get(field) or '') or None if rows else None
    def _event(self,payload: Mapping[str,Any]) -> dict[str,Any]:
        row={"schema":"novelfinder.causal_attribution_event.r258","created_at":utcnow(),**dict(payload),"previous_event_hash":self._last_hash(self.event_ledger,'event_hash'),"r253_forwarded":False,"student_training_started":False}
        clone=dict(row); row['event_hash']=sha_text(canonical_json(clone)); append_jsonl(self.event_ledger,row); return row

    def _binding(self,binding_id:str)->dict[str,Any]:
        b=self._registry_map().get(str(binding_id));
        if not b: raise KeyError('shadow binding not found')
        if b.get('shadow_active') is not True or b.get('production_active') is True or b.get('source_mutation') is True: raise ValueError('binding not eligible shadow-only')
        src=safe_under(self.root,str(b.get('source_path') or ''))
        if src is None or not src.is_file(): raise ValueError('binding source missing/escape')
        if sha_file(src).casefold()!=str(b.get('source_sha256') or '').casefold(): raise ValueError('binding source hash drift')
        return b

    def _artifact(self,artifact_path:str)->tuple[Path,str,int]:
        p=safe_under(self.root,artifact_path)
        if p is None or not p.is_file(): raise ValueError('artifact must be an existing file under NovelFinder root')
        rel=rel_posix(self.root,p)
        parts={x.casefold() for x in Path(rel).parts}
        if any(x in parts for x in {'.git','venv','venv_training','__pycache__'}): raise ValueError('artifact path is not an allowed project artifact surface')
        low=p.name.casefold()
        if any(t in low for t in ('credential','secret','token','password','.env')): raise ValueError('sensitive artifact names are not accepted')
        return p,sha_file(p),p.stat().st_size

    def create_ticket(self,*,experience_id:str,artifact_path:str,binding_id:str,relation_mode:str='direct_consumer_hash',artifact_role:str='teacher_derived_candidate',derivation_manifest:str|None=None)->dict[str,Any]:
        exp=self.bridge.experience_binding(str(experience_id))
        if exp.get('operational_smoke') and not bool(self.config.get('allow_operational_smoke',False)): raise ValueError('operational smoke experiences cannot receive causal learning tickets')
        b=self._binding(binding_id); p,artifact_sha,size=self._artifact(artifact_path)
        mode=str(relation_mode)
        if mode not in set(self.config.get('relation_modes') or []): raise ValueError('unsupported relation_mode')
        derivation={"mode":mode,"manifest_sha256":None,"validated":False}
        if mode=='exact_response_utf8':
            if artifact_sha.casefold()!=str(exp.get('response_sha256') or '').casefold(): raise ValueError('artifact is not exact UTF-8 teacher response')
            derivation['validated']=True
        elif mode=='deterministic_transform_manifest':
            if not derivation_manifest: raise ValueError('derivation manifest required')
            mp,ms,_=self._artifact(derivation_manifest); m=load_json(mp,{})
            if not isinstance(m,dict) or str(m.get('schema') or '')!='novelfinder.deterministic_derivation_manifest.r258': raise ValueError('invalid derivation manifest schema')
            if str(m.get('input_response_sha256') or '').casefold()!=str(exp.get('response_sha256') or '').casefold() or str(m.get('output_artifact_sha256') or '').casefold()!=artifact_sha.casefold(): raise ValueError('derivation manifest hashes do not match')
            derivation.update({"manifest_sha256":ms,"validated":True})
        core={"experience_id":str(experience_id),"prompt_sha256":str(exp.get('prompt_sha256') or ''),"response_sha256":str(exp.get('response_sha256') or ''),"artifact_path":rel_posix(self.root,p),"artifact_sha256":artifact_sha,"artifact_size":size,"artifact_role":str(artifact_role),"binding_id":str(binding_id),"binding_kind":str(b.get('kind') or ''),"binding_source_path":str(b.get('source_path') or ''),"binding_source_sha256":str(b.get('source_sha256') or ''),"relation_mode":mode,"derivation":derivation}
        attribution_id=sha_text('r258-ticket:'+canonical_json(core))[:40]
        token=sha_text('r258-token:'+attribution_id+':'+artifact_sha+':'+str(exp.get('response_sha256') or '')+':'+str(binding_id))
        fp=sha_text(canonical_json({**core,"attribution_id":attribution_id,"attribution_token_sha256":sha_text(token)}))
        old=self._tickets().get(attribution_id)
        if old:
            if str(old.get('fingerprint') or '')!=fp: raise RuntimeError('attribution_id collision')
            return {"version":VERSION,"status":"DUPLICATE","attribution_id":attribution_id,"artifact_sha256":artifact_sha,"forward_eligible":False,"r253_forwarded":False,"student_training_started":False}
        row={"schema":"novelfinder.causal_attribution_ticket.r258","version":VERSION,"created_at":utcnow(),"attribution_id":attribution_id,"attribution_token_sha256":sha_text(token),**core,"fingerprint":fp,"operational_smoke":False,"certificate_issued":False,"forward_eligible":False,"r253_forwarded":False,"student_training_started":False}
        append_jsonl(self.ticket_ledger,row); self._event({"event":"ATTRIBUTION_TICKET_CREATED","attribution_id":attribution_id,"fingerprint":fp,"artifact_sha256":artifact_sha,"binding_id":binding_id,"experience_id_sha256":sha_text(str(experience_id))})
        return {"version":VERSION,"status":"CREATED","attribution_id":attribution_id,"attribution_token":token,"artifact_sha256":artifact_sha,"binding_id":binding_id,"relation_mode":mode,"derivation_validated":derivation['validated'],"forward_eligible":False,"r253_forwarded":False,"student_training_started":False}

    def _validate_ticket_live(self,t:Mapping[str,Any])->list[dict[str,Any]]:
        errors=[]
        try:
            exp=self.bridge.experience_binding(str(t.get('experience_id') or ''))
            for field in ('prompt_sha256','response_sha256'):
                if str(exp.get(field) or '').casefold()!=str(t.get(field) or '').casefold(): errors.append({"error":field+'_drift'})
            if exp.get('operational_smoke'): errors.append({"error":"operational_smoke"})
        except Exception as exc: errors.append({"error":"experience_invalid","detail":f'{type(exc).__name__}: {exc}'})
        try: self._binding(str(t.get('binding_id') or ''))
        except Exception as exc: errors.append({"error":"binding_invalid","detail":f'{type(exc).__name__}: {exc}'})
        p=safe_under(self.root,str(t.get('artifact_path') or ''))
        if p is None or not p.is_file(): errors.append({"error":"artifact_missing"})
        elif sha_file(p).casefold()!=str(t.get('artifact_sha256') or '').casefold(): errors.append({"error":"artifact_hash_drift"})
        return errors

    def ingest_receipt(self,raw:Mapping[str,Any],*,origin:str='receipt')->dict[str,Any]:
        if not isinstance(raw,Mapping) or str(raw.get('schema') or '')!='novelfinder.causal_outcome_receipt.r258': raise ValueError('invalid causal receipt schema')
        rid=str(raw.get('receipt_id') or '').strip(); aid=str(raw.get('attribution_id') or '').strip(); oid=str(raw.get('observation_id') or '').strip()
        if not rid or not aid or not oid: raise ValueError('receipt_id, attribution_id and observation_id are required')
        t=self._tickets().get(aid)
        if not t: raise KeyError('attribution ticket not found')
        live_errors=self._validate_ticket_live(t)
        if live_errors: raise ValueError('ticket live validation failed: '+canonical_json(live_errors))
        if str(raw.get('experience_id') or '')!=str(t.get('experience_id') or '') or str(raw.get('binding_id') or '')!=str(t.get('binding_id') or ''): raise ValueError('receipt identity does not match attribution ticket')
        if str(raw.get('consumer_artifact_sha256') or '').casefold()!=str(t.get('artifact_sha256') or '').casefold(): raise ValueError('consumer artifact hash mismatch')
        proof_mode=str(raw.get('proof_mode') or '')
        if proof_mode not in set(self.config.get('strong_proof_modes') or []): raise ValueError('proof mode is not strong enough')
        token=str(raw.get('attribution_token') or '')
        if sha_text(token).casefold()!=str(t.get('attribution_token_sha256') or '').casefold(): raise ValueError('attribution token mismatch')
        obs=self._observations().get(oid)
        if not obs: raise KeyError('shadow observation not found')
        if str(obs.get('binding_id') or '')!=str(t.get('binding_id') or ''): raise ValueError('observation binding mismatch')
        if str(obs.get('experience_id') or '')!=str(t.get('experience_id') or ''): raise ValueError('observation was not created for this experience')
        verdict=str(obs.get('verdict') or '').upper()
        if verdict not in {'PASS','FAIL'}: raise ValueError('UNKNOWN observation cannot be certified')
        details=obs.get('details') if isinstance(obs.get('details'),dict) else {}
        if str(details.get('attribution_id') or '')!=aid: raise ValueError('observation lacks attribution_id proof')
        if str(details.get('consumer_artifact_sha256') or '').casefold()!=str(t.get('artifact_sha256') or '').casefold(): raise ValueError('observation lacks consumer artifact hash proof')
        if str(details.get('attribution_token_sha256') or '').casefold()!=str(t.get('attribution_token_sha256') or '').casefold(): raise ValueError('observation lacks attribution token proof')
        if str(details.get('causal_proof_mode') or '')!=proof_mode: raise ValueError('observation proof mode mismatch')
        receipt_core={"receipt_id":rid,"attribution_id":aid,"observation_id":oid,"experience_id":str(t.get('experience_id') or ''),"binding_id":str(t.get('binding_id') or ''),"consumer_artifact_sha256":str(t.get('artifact_sha256') or ''),"proof_mode":proof_mode,"producer_run_id":str(raw.get('producer_run_id') or ''),"verdict":verdict,"observation_fingerprint":str(obs.get('fingerprint') or '')}
        receipt_fp=sha_text(canonical_json(receipt_core))
        for c in self._certs().values():
            if str(c.get('receipt_id') or '')==rid:
                if str(c.get('receipt_fingerprint') or '')!=receipt_fp: raise RuntimeError('receipt_id collision')
                return {"version":VERSION,"status":"DUPLICATE","certificate_id":c.get('certificate_id'),"forward_eligible":bool(c.get('forward_eligible')),"r253_forwarded":False,"student_training_started":False}
        cert_core={**receipt_core,"prompt_sha256":str(t.get('prompt_sha256') or ''),"response_sha256":str(t.get('response_sha256') or ''),"artifact_path":str(t.get('artifact_path') or ''),"binding_source_path":str(t.get('binding_source_path') or ''),"binding_source_sha256":str(t.get('binding_source_sha256') or '')}
        cid=sha_text('r258-cert:'+canonical_json(cert_core))[:40]
        prev=self._last_hash(self.certificate_ledger,'certificate_hash')
        cert={"schema":"novelfinder.causal_attribution_certificate.r258","version":VERSION,"created_at":utcnow(),"certificate_id":cid,**cert_core,"receipt_fingerprint":receipt_fp,"previous_certificate_hash":prev,"causal_attribution_valid":True,"forward_eligible":True,"r253_forwarded":False,"candidate_for_training":False,"student_training_started":False}
        clone=dict(cert); cert['certificate_hash']=sha_text(canonical_json(clone)); append_jsonl(self.certificate_ledger,cert)
        self._event({"event":"CAUSAL_CERTIFICATE_ISSUED","certificate_id":cid,"certificate_hash":cert['certificate_hash'],"attribution_id":aid,"observation_id":oid,"verdict":verdict,"forward_eligible":True,"r253_forwarded":False})
        return {"version":VERSION,"status":"CERTIFIED","certificate_id":cid,"attribution_id":aid,"observation_id":oid,"verdict":verdict,"causal_attribution_valid":True,"forward_eligible":True,"r253_forwarded":False,"candidate_for_training":False,"student_training_started":False}

    def process_receipts(self)->dict[str,Any]:
        processed=certified=duplicates=rejected=0; results=[]
        for p in sorted(self.receipt_inbox.glob('*.json')):
            processed+=1
            try:
                raw=load_json(p,{})
                out=self.ingest_receipt(raw,origin='receipt_inbox'); results.append({"file":p.name,"status":out.get('status'),"certificate_id":out.get('certificate_id')})
                certified += int(out.get('status')=='CERTIFIED'); duplicates += int(out.get('status')=='DUPLICATE')
                target=self.receipt_archive/p.name
                if target.exists(): target=self.receipt_archive/f'{p.stem}-{uuid.uuid4().hex[:8]}.json'
                shutil.move(str(p),str(target))
            except Exception as exc:
                rejected+=1; err={"file":p.name,"status":"REJECTED","error":f'{type(exc).__name__}: {exc}'}; results.append(err); self._event({"event":"CAUSAL_RECEIPT_REJECTED","file_name_sha256":sha_text(p.name),"error_sha256":sha_text(err['error'])})
                target=self.receipt_rejected/p.name
                if target.exists(): target=self.receipt_rejected/f'{p.stem}-{uuid.uuid4().hex[:8]}.json'
                shutil.move(str(p),str(target))
        report={"version":VERSION,"status":"PASS" if rejected==0 else "PARTIAL","processed":processed,"certified":certified,"duplicates":duplicates,"rejected":rejected,"results":results,"r253_forwarding_count":0,"student_training_started":False}
        atomic_json(self.diag_dir/'receipt_processing_latest.json',report); return report

    def audit_chain(self,path:Path,hash_field:str,previous_field:str)->dict[str,Any]:
        rows=load_jsonl(path); prev=None; errors=[]
        for i,row in enumerate(rows):
            if row.get(previous_field)!=prev: errors.append({"index":i,"error":"previous_hash_mismatch"})
            clone=dict(row); expected=str(clone.pop(hash_field,'')); actual=sha_text(canonical_json(clone))
            if expected!=actual: errors.append({"index":i,"error":"hash_mismatch"})
            prev=expected or None
        return {"status":"PASS" if not errors else "FAIL","events":len(rows),"errors":errors}

    def audit(self)->dict[str,Any]:
        errors=[]
        try: self._check_base_integrity()
        except Exception as exc: errors.append({"error":"base_integrity","detail":f'{type(exc).__name__}: {exc}'})
        tickets=load_jsonl(self.ticket_ledger); certs=load_jsonl(self.certificate_ledger); observations=load_jsonl(self.observation_ledger)
        for t in tickets:
            le=self._validate_ticket_live(t)
            if le: errors.append({"attribution_id":t.get('attribution_id'),"error":"ticket_drift","detail":le})
        event_chain=self.audit_chain(self.event_ledger,'event_hash','previous_event_hash')
        cert_chain=self.audit_chain(self.certificate_ledger,'certificate_hash','previous_certificate_hash')
        if event_chain['status']!='PASS': errors.append({"error":"event_chain"})
        if cert_chain['status']!='PASS': errors.append({"error":"certificate_chain"})
        cert_obs={str(c.get('observation_id') or '') for c in certs}; attributable_obs=0
        for o in observations:
            d=o.get('details') if isinstance(o.get('details'),dict) else {}
            if o.get('experience_id') and d.get('attribution_id') and d.get('consumer_artifact_sha256'): attributable_obs+=1
        report={"version":VERSION,"status":"PASS" if not errors else "DRIFT_OR_INVALID","tickets":len(tickets),"certificates":len(certs),"shadow_observations":len(observations),"attribution_ready_observations":attributable_obs,"certified_observations":len(cert_obs),"unattributed_shadow_observations":max(0,len(observations)-len(cert_obs)),"forward_eligible_certificates":sum(1 for c in certs if c.get('forward_eligible') is True),"r253_forwarding_count":0,"candidate_for_training":0,"event_chain":event_chain,"certificate_chain":cert_chain,"errors":errors,"student_training_started":False,"automatic_weight_training":False}
        atomic_json(self.latest_path,report); return report

    def status(self)->dict[str,Any]:
        a=self.audit(); return {"version":VERSION,"enabled":True,"local_only":True,"candidate_only":True,"math_physics_primary_foundation":True,"attribution_certificate_required":True,"strong_proof_modes":list(self.config.get('strong_proof_modes') or []),"tickets":a['tickets'],"certificates":a['certificates'],"shadow_observations":a['shadow_observations'],"unattributed_shadow_observations":a['unattributed_shadow_observations'],"forward_eligible_certificates":a['forward_eligible_certificates'],"r253_forwarding":False,"r253_forwarding_count":0,"candidate_for_training":0,"audit":a,"student_training_started":False,"automatic_weight_training":False}

    def inspect_experience(self,experience_id:str)->dict[str,Any]:
        exp=self.bridge.experience_binding(str(experience_id)); tickets=[t for t in load_jsonl(self.ticket_ledger) if str(t.get('experience_id') or '')==str(experience_id)]; aids={str(t.get('attribution_id')) for t in tickets}; certs=[c for c in load_jsonl(self.certificate_ledger) if str(c.get('attribution_id') or '') in aids]
        return {"version":VERSION,"status":"PASS","experience_id":str(experience_id),"role":exp.get('role'),"teacher_model":exp.get('teacher_model'),"prompt_sha256":exp.get('prompt_sha256'),"response_sha256":exp.get('response_sha256'),"operational_smoke":exp.get('operational_smoke'),"tickets":len(tickets),"certificates":len(certs),"forward_eligible_certificates":sum(1 for c in certs if c.get('forward_eligible') is True),"raw_prompt_exposed":False,"raw_response_exposed":False,"r253_forwarded":False,"student_training_started":False}

def main(argv:Sequence[str]|None=None)->int:
    p=argparse.ArgumentParser(); p.add_argument('command',choices=['status','audit','create-ticket','process-receipts','ingest-receipt','inspect-experience']); p.add_argument('--root',default=str(DEFAULT_ROOT)); p.add_argument('--experience-id',default=''); p.add_argument('--artifact-path',default=''); p.add_argument('--binding-id',default=''); p.add_argument('--relation-mode',default='direct_consumer_hash'); p.add_argument('--artifact-role',default='teacher_derived_candidate'); p.add_argument('--derivation-manifest'); p.add_argument('--receipt-file')
    a=p.parse_args(argv); svc=CausalExperienceArtifactAttributionR258(a.root)
    if a.command=='status': out=svc.status()
    elif a.command=='audit': out=svc.audit()
    elif a.command=='create-ticket': out=svc.create_ticket(experience_id=a.experience_id,artifact_path=a.artifact_path,binding_id=a.binding_id,relation_mode=a.relation_mode,artifact_role=a.artifact_role,derivation_manifest=a.derivation_manifest)
    elif a.command=='process-receipts': out=svc.process_receipts()
    elif a.command=='ingest-receipt':
        if not a.receipt_file: raise SystemExit('--receipt-file required')
        out=svc.ingest_receipt(load_json(Path(a.receipt_file),{}),origin='cli')
    else: out=svc.inspect_experience(a.experience_id)
    print(json.dumps(out,ensure_ascii=False,indent=2)); status=str(out.get('status') or out.get('audit',{}).get('status') or 'PASS')
    return 0 if status in {'PASS','CREATED','CERTIFIED','DUPLICATE','PARTIAL'} else 4
if __name__=='__main__': raise SystemExit(main())
