from __future__ import annotations
from novelfinder.core.config import derive_project_root

import argparse
import hashlib
import importlib.util
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

VERSION = "LCF-R2.5.10-causal-certificate-forwarding-gate"
R259_REQUIRED_SHA256 = "3E4CB581D800CF43CE2263C03046BDA892484E635B58F9BC1D72747FC9E1D582"
R258_REQUIRED_SHA256 = "C9FC70F2A16742E4417EF0C27DE46CBB74CE30A8E4D574B6DAF668BB4E4F4B1E"
R253_REQUIRED_SHA256 = "86C5DB8B0C1BAE5CCF57F6227B02A5449F063E6E1583EF40C6EC00E6A0BD048D"
R252_REQUIRED_SHA256 = "E52E1F49890AE2071E7584D25718B420A3D2F1783A01496129D96AA68F2682B6"
DEFAULT_ROOT = derive_project_root()

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "math_physics_primary_foundation": True,
    "explicit_forward_only": True,
    "max_forward_per_run": 1,
    "require_certified": True,
    "require_forward_eligible": True,
    "require_live_artifact_hash": True,
    "require_live_binding_source_hash": True,
    "first_wave_source": "math_physics_verifier",
    "defer_r252_reconciliation": True,
    "source_mutation": False,
    "automatic_weight_training": False,
    "student_training_started": False,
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
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(dict(payload),ensure_ascii=False,indent=2),encoding='utf-8')
    os.replace(tmp,path)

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

class CausalCertificateForwardingGateR2510:
    def __init__(self, root: Path | str | None=None):
        self.root=Path(root) if root is not None else DEFAULT_ROOT
        self.r259_path=self.root/'novelfinder/services/attributed_shadow_runner_r259.py'
        self.r258_path=self.root/'novelfinder/services/causal_experience_artifact_attribution_r258.py'
        self.r253_path=self.root/'novelfinder/services/ground_truth_outcome_bridge_r253.py'
        self.r252_path=self.root/'novelfinder/services/verified_experience_engine_r252.py'
        self.config_path=self.root/'data/settings/causal_certificate_forwarding_gate_r2510.json'
        self.runtime_dir=self.root/'data/runtime/causal_certificate_forwarding_gate_r2510'
        self.diag_dir=self.root/'data/diagnostics/causal_certificate_forwarding_gate_r2510'
        self.forward_ledger=self.runtime_dir/'forwarded_certificates.jsonl'
        self.event_ledger=self.runtime_dir/'events.jsonl'
        self.latest_path=self.diag_dir/'causal_forwarding_latest.json'
        self.cert_ledger=self.root/'data/runtime/causal_experience_artifact_attribution_r258/causal_certificates.jsonl'
        self.ticket_ledger=self.root/'data/runtime/causal_experience_artifact_attribution_r258/attribution_tickets.jsonl'
        self.run_ledger=self.root/'data/runtime/attributed_shadow_runner_r259/attributed_runs.jsonl'
        self.r253_processed=self.root/'data/runtime/ground_truth_outcome_bridge_r253/processed_outcomes.jsonl'
        self.config=self._load_config()
        for p in (self.runtime_dir,self.diag_dir): p.mkdir(parents=True,exist_ok=True)
        self._check_sources()
        self._check_bridge_mode()
        r253m=load_module(self.r253_path,f'nf_r253_for_r2510_{os.getpid()}_{id(self)}')
        self.bridge=r253m.GroundTruthOutcomeBridgeR253(root=self.root)

    def _load_config(self)->dict[str,Any]:
        cfg=json.loads(json.dumps(DEFAULT_CONFIG)); old=load_json(self.config_path,{})
        if isinstance(old,dict):
            for k,v in old.items():
                if k in cfg: cfg[k]=v
        cfg.update({"version":VERSION,"local_only":True,"candidate_only":True,"explicit_forward_only":True,"max_forward_per_run":1,"defer_r252_reconciliation":True,"source_mutation":False,"automatic_weight_training":False,"student_training_started":False})
        return cfg

    def _check_sources(self)->None:
        for label,path,expected in (
            ('r259',self.r259_path,R259_REQUIRED_SHA256),('r258',self.r258_path,R258_REQUIRED_SHA256),('r253',self.r253_path,R253_REQUIRED_SHA256),('r252',self.r252_path,R252_REQUIRED_SHA256)):
            if not path.is_file(): raise RuntimeError(f'{label} service missing')
            got=sha_file(path)
            if got.casefold()!=expected.casefold(): raise RuntimeError(f'{label} source drift: {got} != {expected}')


    def _check_bridge_mode(self)->None:
        cfg=load_json(self.root/'data/settings/ground_truth_outcome_bridge_r253.json',{})
        if not isinstance(cfg,dict) or cfg.get('reconcile_after_accept') is not False:
            raise RuntimeError('R2.5.10 requires R2.5.3 reconcile_after_accept=false until lifecycle migration')

    def _last_hash(self)->str|None:
        rows=load_jsonl(self.event_ledger)
        return str(rows[-1].get('event_hash') or '') or None if rows else None

    def _event(self,payload:Mapping[str,Any])->dict[str,Any]:
        row={"schema":"novelfinder.causal_forwarding_event.r2510","version":VERSION,"created_at":utcnow(),**dict(payload),"previous_event_hash":self._last_hash(),"student_training_started":False,"automatic_weight_training":False}
        clone=dict(row); row['event_hash']=sha_text(canonical_json(clone)); append_jsonl(self.event_ledger,row); return row

    def _event_chain(self)->dict[str,Any]:
        prev=None; errors=[]; rows=load_jsonl(self.event_ledger)
        for i,row in enumerate(rows):
            if row.get('previous_event_hash')!=prev: errors.append({"index":i,"error":"previous_hash_mismatch"})
            clone=dict(row); expected=str(clone.pop('event_hash','')); actual=sha_text(canonical_json(clone))
            if expected!=actual: errors.append({"index":i,"error":"event_hash_mismatch"})
            prev=expected or None
        return {"status":"PASS" if not errors else "FAIL","events":len(rows),"errors":errors}

    def _cert_chain(self)->dict[str,Any]:
        prev=None; errors=[]; rows=load_jsonl(self.cert_ledger)
        for i,row in enumerate(rows):
            if row.get('previous_certificate_hash')!=prev: errors.append({"index":i,"error":"previous_certificate_hash_mismatch"})
            clone=dict(row); expected=str(clone.pop('certificate_hash','')); actual=sha_text(canonical_json(clone))
            if expected!=actual: errors.append({"index":i,"error":"certificate_hash_mismatch"})
            prev=expected or None
        return {"status":"PASS" if not errors else "FAIL","events":len(rows),"errors":errors}

    def _forward_map(self)->dict[str,dict[str,Any]]:
        return {str(x.get('certificate_id')):x for x in load_jsonl(self.forward_ledger) if x.get('certificate_id')}

    def _find_run(self,certificate_id:str)->dict[str,Any]|None:
        matches=[r for r in load_jsonl(self.run_ledger) if str(r.get('certificate_id') or '')==str(certificate_id)]
        return matches[-1] if matches else None

    def _find_ticket(self,attribution_id:str)->dict[str,Any]|None:
        matches=[t for t in load_jsonl(self.ticket_ledger) if str(t.get('attribution_id') or '')==str(attribution_id)]
        return matches[-1] if matches else None

    def _processed_map(self)->dict[str,dict[str,Any]]:
        return {str(x.get('outcome_id')):x for x in load_jsonl(self.r253_processed) if x.get('outcome_id')}

    def _cert_artifact_sha(self,cert:Mapping[str,Any])->str:
        return str(cert.get('artifact_sha256') or cert.get('consumer_artifact_sha256') or '')

    def _validate_certificate_live(self,cert:Mapping[str,Any])->tuple[dict[str,Any],dict[str,Any]]:
        if str(cert.get('schema') or '')!='novelfinder.causal_attribution_certificate.r258': raise ValueError('unsupported certificate schema')
        if cert.get('causal_attribution_valid') is not True: raise ValueError('certificate is not causally valid')
        if bool(self.config.get('require_forward_eligible',True)) and cert.get('forward_eligible') is not True: raise ValueError('certificate is not forward eligible')
        verdict=str(cert.get('verdict') or '').upper()
        if verdict not in {'PASS','FAIL'}: raise ValueError('certificate verdict must be PASS or FAIL')
        run=self._find_run(str(cert.get('certificate_id') or ''))
        if not run: raise ValueError('R2.5.9 run not found for certificate')
        for field in ('experience_id','binding_id','observation_id'):
            if str(run.get(field) or '').casefold()!=str(cert.get(field) or '').casefold(): raise ValueError(f'run/certificate mismatch: {field}')
        cert_artifact_sha=self._cert_artifact_sha(cert)
        if not cert_artifact_sha or str(run.get('artifact_sha256') or '').casefold()!=cert_artifact_sha.casefold(): raise ValueError('run/certificate mismatch: artifact_sha256')
        if str(run.get('certificate_status') or '')!='CERTIFIED' or run.get('causal_attribution_valid') is not True or run.get('forward_eligible') is not True: raise ValueError('R2.5.9 run is not a certified forward-eligible run')
        if str(run.get('verdict') or '').upper()!=verdict: raise ValueError('run verdict mismatch')
        ticket=self._find_ticket(str(cert.get('attribution_id') or ''))
        if not ticket: raise ValueError('attribution ticket missing')
        if str(ticket.get('experience_id') or '')!=str(cert.get('experience_id') or ''): raise ValueError('ticket experience mismatch')
        if str(ticket.get('artifact_sha256') or '').casefold()!=cert_artifact_sha.casefold(): raise ValueError('ticket artifact mismatch')
        p=safe_under(self.root,str(cert.get('artifact_path') or ''))
        if p is None or not p.is_file(): raise ValueError('artifact missing or outside project')
        if bool(self.config.get('require_live_artifact_hash',True)) and sha_file(p).casefold()!=cert_artifact_sha.casefold(): raise ValueError('artifact hash drift')
        src=safe_under(self.root,str(cert.get('binding_source_path') or ''))
        if src is None or not src.is_file(): raise ValueError('binding source missing or outside project')
        if bool(self.config.get('require_live_binding_source_hash',True)) and sha_file(src).casefold()!=str(cert.get('binding_source_sha256') or '').casefold(): raise ValueError('binding source hash drift')
        exp=self.bridge.experience_binding(str(cert.get('experience_id') or ''))
        if exp.get('operational_smoke'): raise ValueError('operational smoke certificate cannot be forwarded')
        if str(exp.get('prompt_sha256') or '').casefold()!=str(cert.get('prompt_sha256') or '').casefold(): raise ValueError('prompt hash drift')
        if str(exp.get('response_sha256') or '').casefold()!=str(cert.get('response_sha256') or '').casefold(): raise ValueError('response hash drift')
        if str(run.get('binding_source_path') or '')!=str(cert.get('binding_source_path') or ''): raise ValueError('binding source path mismatch')
        return run,exp

    def _payload_for(self,cert:Mapping[str,Any],run:Mapping[str,Any])->dict[str,Any]:
        source=str(self.config.get('first_wave_source') or 'math_physics_verifier')
        if source!='math_physics_verifier': raise ValueError('R2.5.10 first wave is math_physics_verifier only')
        verdict=str(cert.get('verdict') or '').upper()
        outcome_id='r2510-'+sha_text(str(cert.get('certificate_id') or ''))[:32]
        details={
            "verifier_status":verdict,
            "numeric_ok":bool(run.get('numeric_ok')),
            "dimensional_ok":bool(run.get('dimensional_ok')),
            "symbolic_ok":bool(run.get('numeric_ok')) and bool(run.get('dimensional_ok')),
        }
        return {
            "schema":"novelfinder.ground_truth_outcome.r253",
            "outcome_id":outcome_id,
            "experience_id":str(cert.get('experience_id') or ''),
            "source":source,
            "verdict":verdict,
            "producer":"novelfinder.r2510.causal_certificate_forwarding_gate",
            "producer_run_id":str(cert.get('producer_run_id') or run.get('run_id') or ''),
            "prompt_sha256":str(cert.get('prompt_sha256') or ''),
            "response_sha256":str(cert.get('response_sha256') or ''),
            "details":details,
        }

    def ready(self)->list[dict[str,Any]]:
        if self._cert_chain()['status']!='PASS': raise RuntimeError('R2.5.8 certificate chain failed')
        forwarded=self._forward_map(); ready=[]
        for cert in load_jsonl(self.cert_ledger):
            cid=str(cert.get('certificate_id') or '')
            if not cid or cid in forwarded: continue
            try:
                run,_=self._validate_certificate_live(cert)
                ready.append({"certificate_id":cid,"experience_id":cert.get('experience_id'),"verdict":cert.get('verdict'),"artifact_sha256":self._cert_artifact_sha(cert),"binding_source_path":cert.get('binding_source_path'),"run_id":run.get('run_id')})
            except Exception:
                continue
        return ready

    def forward_one(self)->dict[str,Any]:
        audit_before=self.audit(deep=False)
        if audit_before.get('status')!='PASS': raise RuntimeError('R2.5.10 pre-forward audit failed')
        forwarded=self._forward_map(); candidates=[]
        for cert in load_jsonl(self.cert_ledger):
            cid=str(cert.get('certificate_id') or '')
            if cid and cid not in forwarded and cert.get('forward_eligible') is True and cert.get('causal_attribution_valid') is True:
                candidates.append(cert)
        if not candidates:
            out={"version":VERSION,"status":"NO_READY_CERTIFICATE","forwarded_this_run":0,"forwarded_total":len(forwarded),"student_training_started":False,"automatic_weight_training":False}; atomic_json(self.latest_path,out); return out
        cert=candidates[0]
        run,exp=self._validate_certificate_live(cert)
        payload=self._payload_for(cert,run)
        result=self.bridge.ingest(payload,origin='r2510_causal_certificate_forwarding_gate')
        if str(result.get('status') or '') not in {'ACCEPTED','DUPLICATE'}: raise RuntimeError('R2.5.3 did not accept deterministic causal outcome')
        processed=self._processed_map().get(str(payload['outcome_id']))
        if not processed: raise RuntimeError('R2.5.3 processed outcome missing after ingest')
        decision=result.get('decision') if isinstance(result.get('decision'),dict) else None
        if decision is not None:
            raise RuntimeError('R2.5.2 reconciliation unexpectedly ran; lifecycle migration must precede candidate promotion')
        row={
            "schema":"novelfinder.causal_certificate_forward.r2510",
            "version":VERSION,
            "created_at":utcnow(),
            "certificate_id":str(cert.get('certificate_id') or ''),
            "certificate_hash":str(cert.get('certificate_hash') or ''),
            "attribution_id":str(cert.get('attribution_id') or ''),
            "experience_id":str(cert.get('experience_id') or ''),
            "artifact_sha256":self._cert_artifact_sha(cert),
            "binding_source_sha256":str(cert.get('binding_source_sha256') or ''),
            "r259_run_id":str(run.get('run_id') or ''),
            "r253_outcome_id":str(payload['outcome_id']),
            "r253_outcome_fingerprint":str(processed.get('fingerprint') or ''),
            "r253_evidence_event_id":result.get('evidence_event_id') or processed.get('evidence_event_id'),
            "r253_ingest_status":str(result.get('status') or ''),
            "verdict":str(cert.get('verdict') or '').upper(),
            "decision_status":"RECONCILIATION_DEFERRED",
            "posterior_pass_probability":None,
            "candidate_for_training":False,
            "raw_artifact_persisted_by_r2510":False,
            "student_training_started":False,
            "automatic_weight_training":False,
        }
        append_jsonl(self.forward_ledger,row)
        self._event({"event":"CAUSAL_CERTIFICATE_FORWARDED","certificate_id":row['certificate_id'],"certificate_hash":row['certificate_hash'],"r253_outcome_id":row['r253_outcome_id'],"r253_outcome_fingerprint":row['r253_outcome_fingerprint'],"verdict":row['verdict'],"decision_status":row['decision_status'],"candidate_for_training":row['candidate_for_training']})
        out={"version":VERSION,"status":"PASS","forwarded_this_run":1,"forwarded_total":len(self._forward_map()),"certificate_id":row['certificate_id'],"experience_id":row['experience_id'],"r253_outcome_id":row['r253_outcome_id'],"r253_ingest_status":row['r253_ingest_status'],"decision_status":row['decision_status'],"posterior_pass_probability":row['posterior_pass_probability'],"candidate_for_training":0,"r252_reconciliation_deferred":True,"student_training_started":False,"automatic_weight_training":False}
        atomic_json(self.latest_path,out); return out

    def audit(self,*,deep:bool=True)->dict[str,Any]:
        errors=[]
        try:self._check_sources()
        except Exception as exc: errors.append({"error":"source_integrity","detail":f'{type(exc).__name__}: {exc}'})
        cert_chain=self._cert_chain(); event_chain=self._event_chain()
        if cert_chain['status']!='PASS': errors.append({"error":"r258_certificate_chain"})
        if event_chain['status']!='PASS': errors.append({"error":"r2510_event_chain"})
        try:
            bridge_chain=self.bridge.audit_chain()
            if bridge_chain.get('status')!='PASS': errors.append({"error":"r253_bridge_chain"})
        except Exception as exc: bridge_chain={"status":"ERROR"}; errors.append({"error":"r253_bridge_audit_exception","detail":f'{type(exc).__name__}: {exc}'})
        forwards=load_jsonl(self.forward_ledger); certs={str(c.get('certificate_id')):c for c in load_jsonl(self.cert_ledger) if c.get('certificate_id')}; processed=self._processed_map()
        for row in forwards:
            cid=str(row.get('certificate_id') or ''); cert=certs.get(cid)
            if not cert: errors.append({"certificate_id":cid,"error":"certificate_missing"}); continue
            if str(cert.get('certificate_hash') or '')!=str(row.get('certificate_hash') or ''): errors.append({"certificate_id":cid,"error":"certificate_hash_mismatch"})
            oid=str(row.get('r253_outcome_id') or ''); proc=processed.get(oid)
            if not proc: errors.append({"certificate_id":cid,"error":"r253_processed_outcome_missing"})
            elif str(proc.get('fingerprint') or '')!=str(row.get('r253_outcome_fingerprint') or ''): errors.append({"certificate_id":cid,"error":"r253_processed_fingerprint_mismatch"})
            if deep:
                try:self._validate_certificate_live(cert)
                except Exception as exc: errors.append({"certificate_id":cid,"error":"live_certificate_invalid","detail":f'{type(exc).__name__}: {exc}'})
        recon=load_json(self.root/'data/runtime/verified_experience_r252/decisions_latest.json',{})
        candidate_count=int(recon.get('candidate_for_training') or 0) if isinstance(recon,dict) else 0
        report={"version":VERSION,"status":"PASS" if not errors else "DRIFT_OR_INVALID","forwarded_certificates":len(forwards),"ready_certificates":len(self.ready()) if not errors else 0,"r258_certificate_chain":cert_chain,"r2510_event_chain":event_chain,"r253_bridge_chain":bridge_chain,"r252_decision_counts":recon.get('decision_counts',{}) if isinstance(recon,dict) else {},"candidate_for_training":candidate_count,"r252_reconciliation_deferred":True,"student_training_started":False,"automatic_weight_training":False,"errors":errors}
        atomic_json(self.diag_dir/'audit_latest.json',report); return report

    def status(self)->dict[str,Any]:
        a=self.audit(); return {"version":VERSION,"enabled":True,"local_only":True,"candidate_only":True,"math_physics_primary_foundation":True,"explicit_forward_only":True,"max_forward_per_run":1,"ready_certificates":a.get('ready_certificates',0),"forwarded_certificates":a.get('forwarded_certificates',0),"r253_forwarding_enabled_by_r2510":True,"automatic_forwarding":False,"r258_certificate_mutation":False,"source_mutation":False,"r252_reconciliation_deferred":True,"candidate_for_training":a.get('candidate_for_training',0),"audit":a,"student_training_started":False,"automatic_weight_training":False}

def main(argv:Sequence[str]|None=None)->int:
    p=argparse.ArgumentParser(); p.add_argument('command',choices=['status','audit','forward-one']); p.add_argument('--root',default=str(DEFAULT_ROOT)); a=p.parse_args(argv)
    svc=CausalCertificateForwardingGateR2510(a.root)
    out=svc.status() if a.command=='status' else svc.audit() if a.command=='audit' else svc.forward_one()
    print(json.dumps(out,ensure_ascii=False,indent=2))
    status=str(out.get('status') or out.get('audit',{}).get('status') or 'PASS')
    return 0 if status in {'PASS','NO_READY_CERTIFICATE'} else 4
if __name__=='__main__': raise SystemExit(main())
