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
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

VERSION = "LCF-R2.5.11-multi-evidence-causal-collection"
R259_REQUIRED_SHA256 = "3E4CB581D800CF43CE2263C03046BDA892484E635B58F9BC1D72747FC9E1D582"
R258_REQUIRED_SHA256 = "C9FC70F2A16742E4417EF0C27DE46CBB74CE30A8E4D574B6DAF668BB4E4F4B1E"
R257_REQUIRED_SHA256 = "54AD7A8FF4701EADA26805A2EAA3EAC8F913B1FBDCB845FF2CFBE9FBF21BEAD6"
R2510_REQUIRED_SHA256 = "7DE7A301AE78EB52391AB9687C85C8027A9336C3213BA4C72F7F0EFB3660BB9A"
R251_REQUIRED_SHA256 = "E1C04E0D57DDB0095BFEC3D2F6EA715788CEE9948C1A0F5E8CA23858EFDE568C"
R253_REQUIRED_SHA256 = "86C5DB8B0C1BAE5CCF57F6227B02A5449F063E6E1583EF40C6EC00E6A0BD048D"
R252_REQUIRED_SHA256 = "E52E1F49890AE2071E7584D25718B420A3D2F1783A01496129D96AA68F2682B6"
UNIT_VERIFIER_REQUIRED_SHA256 = "190921D871DE1D74ED71406E98E61E8B2FE4D41CB920E70F1856EFA854B95598"
DEFAULT_ROOT = derive_project_root()
UNIT_VERIFIER_PATH = "novelfinder/services/unit_dimension_verifier_r242.py"

SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "id":"energy_work_4n_5m",
        "prompt":"Canario causal matematico local. Uma forca constante de 4 newtons desloca um corpo 5 metros na mesma direcao. Calcule o trabalho W = F*d. Responda somente VALUE=<numero>; UNIT=<unidade SI>, sem explicacao.",
        "expected_value":20.0,
        "expected_unit":"joule",
    },
    {
        "id":"power_90j_3s",
        "prompt":"Canario causal matematico local. Um sistema realiza 90 joules de trabalho em 3 segundos. Calcule a potencia P = W/t. Responda somente VALUE=<numero>; UNIT=<unidade SI>, sem explicacao.",
        "expected_value":30.0,
        "expected_unit":"watt",
    },
    {
        "id":"pressure_100n_half_m2",
        "prompt":"Canario causal matematico local. Uma forca normal de 100 newtons atua uniformemente sobre uma area de 0.5 metro quadrado. Calcule a pressao p = F/A. Responda somente VALUE=<numero>; UNIT=<unidade SI>, sem explicacao.",
        "expected_value":200.0,
        "expected_unit":"pascal",
    },
    {
        "id":"charge_2a_3s",
        "prompt":"Canario causal matematico local. Uma corrente constante de 2 amperes flui durante 3 segundos. Calcule a carga Q = I*t. Responda somente VALUE=<numero>; UNIT=<unidade SI>, sem explicacao.",
        "expected_value":6.0,
        "expected_unit":"coulomb",
    },
)
SYSTEM_PROMPT = "Esta e uma medicao local causal. Use matematica e fisica. Responda somente VALUE=<numero>; UNIT=<unidade SI>."

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "math_physics_primary_foundation": True,
    "explicit_cycle_only": True,
    "max_new_certificate_per_run": 1,
    "max_forward_per_run": 1,
    "target_total_forwarded_causal": 5,
    "reconciliation_deferred": True,
    "lifecycle_source_migration_performed": False,
    "cpu_pause_percent": 82.0,
    "ram_floor_mb": 4096.0,
    "teacher_max_tokens": 96,
    "source_mutation": False,
    "student_training_started": False,
    "automatic_weight_training": False,
}

def utcnow()->str: return datetime.now(timezone.utc).isoformat()
def sha_bytes(b:bytes)->str: return hashlib.sha256(b).hexdigest()
def sha_text(s:str)->str: return sha_bytes(str(s).encode('utf-8'))
def sha_file(p:Path)->str:
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()
def canonical(v:Any)->str: return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def load_json(p:Path,default:Any=None)->Any:
    try:return json.loads(p.read_text(encoding='utf-8-sig'))
    except Exception:return default
def load_jsonl(p:Path)->list[dict[str,Any]]:
    out=[]
    if not p.exists():return out
    for line in p.read_text(encoding='utf-8',errors='replace').splitlines():
        try:o=json.loads(line)
        except Exception:continue
        if isinstance(o,dict):out.append(o)
    return out
def append_jsonl(p:Path,obj:Mapping[str,Any])->None:
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open('a',encoding='utf-8',newline='\n') as f:
        f.write(json.dumps(dict(obj),ensure_ascii=False,separators=(',',':'))+'\n'); f.flush()
        try:os.fsync(f.fileno())
        except Exception:pass
def atomic_json(p:Path,obj:Mapping[str,Any])->None:
    p.parent.mkdir(parents=True,exist_ok=True); t=p.with_suffix(p.suffix+'.tmp'); t.write_text(json.dumps(dict(obj),ensure_ascii=False,indent=2),encoding='utf-8'); os.replace(t,p)
def load_module(p:Path,name:str):
    spec=importlib.util.spec_from_file_location(name,p)
    if spec is None or spec.loader is None:raise ImportError(p)
    m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m
def rel_posix(root:Path,p:Path)->str:return p.resolve().relative_to(root.resolve()).as_posix()
def safe_under(root:Path,value:str)->Path|None:
    try:
        p=Path(value)
        if not p.is_absolute():p=root/Path(str(value).replace('\\','/'))
        p=p.resolve();p.relative_to(root.resolve());return p
    except Exception:return None

def parse_answer(text:str)->tuple[float|None,str]:
    m=re.search(r"VALUE\s*=\s*([-+]?\d+(?:[\.,]\d+)?)\s*;\s*UNIT\s*=\s*([^;\r\n]+)",str(text),flags=re.I)
    if not m:return None,''
    try:v=float(m.group(1).replace(',','.'))
    except Exception:v=None
    return v,m.group(2).strip()

class MultiEvidenceCausalCollectionR2511:
    def __init__(self,root:Path|str|None=None,*,teacher_runner:Callable[[Path,Mapping[str,Any]],Mapping[str,Any]]|None=None,resource_probe:Callable[[],Mapping[str,Any]]|None=None):
        self.root=Path(root) if root is not None else DEFAULT_ROOT
        self.paths={
            'r259':self.root/'novelfinder/services/attributed_shadow_runner_r259.py',
            'r258':self.root/'novelfinder/services/causal_experience_artifact_attribution_r258.py',
            'r257':self.root/'novelfinder/services/shadow_evidence_bindings_r257.py',
            'r2510':self.root/'novelfinder/services/causal_certificate_forwarding_gate_r2510.py',
            'r251':self.root/'novelfinder/services/cognitive_integration_r25.py',
            'r253':self.root/'novelfinder/services/ground_truth_outcome_bridge_r253.py',
            'r252':self.root/'novelfinder/services/verified_experience_engine_r252.py',
            'unit':self.root/UNIT_VERIFIER_PATH,
        }
        self.config_path=self.root/'data/settings/multi_evidence_causal_collection_r2511.json'
        self.runtime_dir=self.root/'data/runtime/multi_evidence_causal_collection_r2511'
        self.diag_dir=self.root/'data/diagnostics/multi_evidence_causal_collection_r2511'
        self.artifact_dir=self.runtime_dir/'artifacts'
        self.run_ledger=self.runtime_dir/'runs.jsonl'
        self.event_ledger=self.runtime_dir/'events.jsonl'
        self.latest_path=self.diag_dir/'multi_evidence_latest.json'
        self.lifecycle_plan_path=self.diag_dir/'lifecycle_migration_plan_latest.json'
        self.pending_ledger=self.root/'data/experience/cognitive_integration_r25/pending_experiences.jsonl'
        self.registry_path=self.root/'data/runtime/shadow_evidence_bindings_r257/shadow_binding_registry.json'
        self.shadow_observation_ledger=self.root/'data/runtime/shadow_evidence_bindings_r257/shadow_observations.jsonl'
        self.shadow_event_ledger=self.root/'data/runtime/shadow_evidence_bindings_r257/shadow_binding_events.jsonl'
        self.r259_run_ledger=self.root/'data/runtime/attributed_shadow_runner_r259/attributed_runs.jsonl'
        self.config=self._load_config();self.teacher_runner=teacher_runner;self.resource_probe=policy_dynamic_value('dyn_d5ee3b9ecf6e0883a37eedcd', resource_probe)
        for p in (self.runtime_dir,self.diag_dir,self.artifact_dir):p.mkdir(parents=True,exist_ok=True)
        self._check_base()
        r258m=load_module(self.paths['r258'],f'nf_r258_for_r2511_{os.getpid()}_{id(self)}');self.r258=r258m.CausalExperienceArtifactAttributionR258(root=self.root)
        r2510m=load_module(self.paths['r2510'],f'nf_r2510_for_r2511_{os.getpid()}_{id(self)}');self.r2510=r2510m.CausalCertificateForwardingGateR2510(root=self.root)
        self._write_lifecycle_plan()
    def _load_config(self)->dict[str,Any]:
        cfg=json.loads(json.dumps(DEFAULT_CONFIG));old=load_json(self.config_path,{})
        if isinstance(old,dict):
            for k,v in old.items():
                if k in cfg:cfg[k]=v
        cfg.update({'version':VERSION,'local_only':True,'candidate_only':True,'explicit_cycle_only':True,'max_new_certificate_per_run':1,'max_forward_per_run':1,'reconciliation_deferred':True,'lifecycle_source_migration_performed':True,'source_mutation':False,'student_training_started':False,'automatic_weight_training':False})
        return cfg
    def _check_base(self)->None:
        expected={'r259':R259_REQUIRED_SHA256,'r258':R258_REQUIRED_SHA256,'r257':R257_REQUIRED_SHA256,'r2510':R2510_REQUIRED_SHA256,'r251':R251_REQUIRED_SHA256,'r253':R253_REQUIRED_SHA256,'r252':R252_REQUIRED_SHA256,'unit':UNIT_VERIFIER_REQUIRED_SHA256}
        for k,e in expected.items():
            p=self.paths[k]
            if not p.is_file():raise RuntimeError(k+' service missing')
            g=sha_file(p)
            if g.casefold()!=e.casefold():raise RuntimeError(f'{k} source drift: {g} != {e}')
        cfg=load_json(self.root/'data/settings/ground_truth_outcome_bridge_r253.json',{})
        if not isinstance(cfg,dict) or cfg.get('reconcile_after_accept') is not False:raise RuntimeError('R2.5.11 requires reconciliation to remain deferred')
        a=self._load_r2510_audit()
        if a.get('status')!='PASS':raise RuntimeError('R2.5.10 audit must PASS')
        if int(a.get('candidate_for_training') or 0)<0:raise RuntimeError('invalid negative candidate_for_training count')
    def _load_r2510_audit(self)->dict[str,Any]:
        m=load_module(self.paths['r2510'],f'nf_r2510_pre_for_r2511_{os.getpid()}_{uuid.uuid4().hex[:8]}');return dict(m.CausalCertificateForwardingGateR2510(root=self.root).audit())
    def _resource_state(self)->dict[str,Any]:
        if self.resource_probe is not None:return dict(self.resource_probe())
        try:
            import psutil
            return {'cpu_percent':float(psutil.cpu_percent(interval=0.35)),'available_ram_mb':round(float(psutil.virtual_memory().available)/(1024*1024),2)}
        except Exception as exc:return {'cpu_percent':0.0,'available_ram_mb':999999.0,'probe_error':type(exc).__name__}
    def _last_hash(self,p:Path,field:str)->str|None:
        rows=load_jsonl(p);return (str(rows[-1].get(field) or '') or None) if rows else None
    def _event(self,payload:Mapping[str,Any])->dict[str,Any]:
        row={'schema':'novelfinder.multi_evidence_causal_event.r2511','version':VERSION,'created_at':utcnow(),**dict(payload),'previous_event_hash':self._last_hash(self.event_ledger,'event_hash'),'student_training_started':False,'automatic_weight_training':False}
        clone=dict(row);row['event_hash']=sha_text(canonical(clone));append_jsonl(self.event_ledger,row);return row
    def _shadow_event(self,payload:Mapping[str,Any])->dict[str,Any]:
        row={'schema':'novelfinder.shadow_binding_event.r257','created_at':utcnow(),**dict(payload),'previous_event_hash':self._last_hash(self.shadow_event_ledger,'event_hash'),'r253_forwarded':False,'student_training_started':False}
        clone=dict(row);row['event_hash']=sha_text(canonical(clone));append_jsonl(self.shadow_event_ledger,row);return row
    def _binding(self)->dict[str,Any]:
        reg=load_json(self.registry_path,{})
        matches=[b for b in reg.get('bindings') or [] if isinstance(b,dict) and str(b.get('source_path') or '').replace('\\','/')==UNIT_VERIFIER_PATH]
        if len(matches)!=1:raise RuntimeError('selected unit verifier binding missing or ambiguous')
        b=matches[0]
        if b.get('shadow_active') is not True or b.get('production_active') is True or str(b.get('source_sha256') or '').casefold()!=UNIT_VERIFIER_REQUIRED_SHA256.casefold():raise RuntimeError('unit verifier binding contract mismatch')
        if sha_file(self.paths['unit']).casefold()!=UNIT_VERIFIER_REQUIRED_SHA256.casefold():raise RuntimeError('unit verifier source drift')
        return b
    def _pending(self,eid:str)->dict[str,Any]:
        for r in load_jsonl(self.pending_ledger):
            if str(r.get('id') or '')==str(eid):return r
        raise KeyError('new teacher experience missing')
    def _completed_ids(self)->set[str]:return {str(r.get('scenario_id') or '') for r in load_jsonl(self.run_ledger) if r.get('certificate_status')=='CERTIFIED'}
    def _next_scenario(self)->dict[str,Any]|None:
        done=self._completed_ids()
        for s in SCENARIOS:
            if s['id'] not in done:return dict(s)
        return None
    def _run_teacher(self,scenario:Mapping[str,Any])->dict[str,Any]:
        if self.teacher_runner is not None:return dict(self.teacher_runner(self.root,scenario))
        m=load_module(self.paths['r251'],f'nf_r251_for_r2511_{os.getpid()}_{uuid.uuid4().hex[:8]}');svc=m.CognitiveIntegrationR25(root=self.root)
        return dict(svc.run(str(scenario['prompt']),system=SYSTEM_PROMPT,max_tokens=int(self.config.get('teacher_max_tokens',96))))
    def _record_observation(self,*,binding:Mapping[str,Any],experience_id:str,run_id:str,scenario:Mapping[str,Any],artifact_sha:str,token:str,aid:str,value:float|None,unit:str,numeric_ok:bool,dimensional_ok:bool)->dict[str,Any]:
        verdict='PASS' if numeric_ok and dimensional_ok else 'FAIL'
        verifier_fp=sha_text(canonical({'verifier_source_sha256':sha_file(self.paths['unit']),'artifact_sha256':artifact_sha,'scenario_id':scenario['id'],'numeric_ok':numeric_ok,'dimensional_ok':dimensional_ok,'expected_value':scenario['expected_value'],'expected_unit':scenario['expected_unit'],'parsed_value_sha256':sha_text(str(value)) if value is not None else None,'parsed_unit_sha256':sha_text(unit) if unit else None}))
        details={'verifier_status':verdict,'numeric_ok':numeric_ok,'dimensional_ok':dimensional_ok,'symbolic_ok':bool(numeric_ok and dimensional_ok),'verifier_fingerprint':verifier_fp,'scenario_id':scenario['id'],'attribution_id':aid,'consumer_artifact_sha256':artifact_sha,'attribution_token_sha256':sha_text(token),'causal_proof_mode':'wrapper_hash_bound_input'}
        core={'binding_id':str(binding.get('binding_id') or ''),'verdict':verdict,'details':details,'experience_id':str(experience_id),'origin':'r2511_multi_evidence_math'}
        oid=sha_text('r2511-observation:'+canonical(core))[:32];fp=sha_text(canonical(core))
        for old in load_jsonl(self.shadow_observation_ledger):
            if str(old.get('observation_id') or '')==oid:
                if str(old.get('fingerprint') or '')!=fp:raise RuntimeError('observation collision')
                return old
        row={'schema':'novelfinder.shadow_observation.r257','created_at':utcnow(),'observation_id':oid,'fingerprint':fp,'binding_id':binding.get('binding_id'),'candidate_id':binding.get('candidate_id'),'source_path':binding.get('source_path'),'source_sha256':binding.get('source_sha256'),'kind':binding.get('kind'),'verdict':verdict,'details':details,'experience_id':experience_id,'origin':'r2511_multi_evidence_math','producer_run_id':run_id,'raw_output_persisted':False,'production_binding_active':False,'r253_forwarded':False,'r253_forwarding_block_reason':'R2511_CERTIFICATE_ONLY_EXPLICIT_R2510_FORWARD','candidate_for_training':False,'student_training_started':False}
        append_jsonl(self.shadow_observation_ledger,row)
        self._shadow_event({'event':'ATTRIBUTED_SHADOW_OBSERVATION_RECORDED','observation_id':oid,'binding_id':binding.get('binding_id'),'kind':binding.get('kind'),'verdict':verdict,'observation_fingerprint':fp,'experience_id_sha256':sha_text(experience_id),'attribution_id':aid,'consumer_artifact_sha256':artifact_sha,'raw_output_persisted':False})
        return row
    def _mirror_r259_run(self,*,scenario:Mapping[str,Any],run_id:str,eid:str,pending:Mapping[str,Any],artifact:Path,artifact_sha:str,binding:Mapping[str,Any],aid:str,oid:str,cert:Mapping[str,Any],verdict:str,numeric_ok:bool,dimensional_ok:bool)->dict[str,Any]:
        cid=str(cert.get('certificate_id') or '')
        for old in load_jsonl(self.r259_run_ledger):
            if str(old.get('certificate_id') or '')==cid:
                return old
        row={'schema':'novelfinder.attributed_shadow_run.r259','version':'LCF-R2.5.9-attributed-shadow-runner','created_at':utcnow(),'run_id':run_id,'experience_id':eid,'role':pending.get('role'),'teacher_model':pending.get('teacher_model'),'artifact_path':rel_posix(self.root,artifact),'artifact_sha256':artifact_sha,'binding_id':binding.get('binding_id'),'binding_source_path':binding.get('source_path'),'binding_source_sha256':binding.get('source_sha256'),'attribution_id':aid,'observation_id':oid,'certificate_id':cid,'certificate_status':cert.get('status'),'causal_attribution_valid':cert.get('causal_attribution_valid') is True,'verdict':verdict,'numeric_ok':numeric_ok,'dimensional_ok':dimensional_ok,'proof_mode':'wrapper_hash_bound_input','artifact_scope':'r2511_multi_evidence_math','forward_eligible':bool(cert.get('forward_eligible')),'r253_forwarded':False,'candidate_for_training':0,'student_training_started':False,'raw_response_persisted_in_run_ledger':False}
        append_jsonl(self.r259_run_ledger,row);return row
    def run_next(self)->dict[str,Any]:
        scenario=self._next_scenario()
        if scenario is None:
            out={'version':VERSION,'status':'COLLECTION_TARGET_REACHED','completed_scenarios':len(self._completed_ids()),'target_new_scenarios':len(SCENARIOS),'student_training_started':False};atomic_json(self.latest_path,out);return out
        rs=self._resource_state();cpu=policy_dynamic_value('dyn_3aabada9a3f2ae7514ba8a9a', float(rs.get('cpu_percent') or 0.0));ram=float(rs.get('available_ram_mb') or 0.0)
        if cpu>=policy_dynamic_value('dyn_78ec1d660371c85b6c26d9e9', float(self.config.get('cpu_pause_percent',82.0))) or ram<policy_dynamic_value('dyn_f1fdcc7aca11de69a08b8830', float(self.config.get('ram_floor_mb',4096.0))):
            out={'version':VERSION,'status':'DEFERRED_RESOURCE_PRESSURE','scenario_id':scenario['id'],'resource_state':rs,'student_training_started':False};atomic_json(self.latest_path,out);return out
        run_id=uuid.uuid4().hex;self._event({'event':'CAUSAL_COLLECTION_STARTED','run_id':run_id,'scenario_id':scenario['id'],'prompt_sha256':sha_text(str(scenario['prompt'])),'raw_prompt_persisted_by_r2511':False})
        teacher=self._run_teacher(scenario)
        if str(teacher.get('status') or '')=='deferred_for_action':
            out={'version':VERSION,'status':'DEFERRED_FOR_ACTION','scenario_id':scenario['id'],'run_id':run_id,'student_training_started':False};atomic_json(self.latest_path,out);return out
        if str(teacher.get('status') or '')!='ok' or not teacher.get('experience_id'):
            out={'version':VERSION,'status':'TEACHER_FAILED','scenario_id':scenario['id'],'run_id':run_id,'teacher_status':teacher.get('status'),'student_training_started':False};atomic_json(self.latest_path,out);return out
        eid=str(teacher['experience_id']);pending=self._pending(eid);response=str(pending.get('assistant_response') or '')
        if not response.strip():raise RuntimeError('teacher response empty')
        artifact=self.artifact_dir/f"{scenario['id']}_{eid}.txt";artifact.write_bytes(response.encode('utf-8'));artifact_sha=sha_file(artifact)
        exp=self.r258.bridge.experience_binding(eid)
        if artifact_sha.casefold()!=str(exp.get('response_sha256') or '').casefold():raise RuntimeError('artifact not exact teacher response')
        binding=self._binding();ticket=self.r258.create_ticket(experience_id=eid,artifact_path=str(artifact),binding_id=str(binding.get('binding_id')),relation_mode='exact_response_utf8',artifact_role='r2511_multi_math_teacher_response')
        aid=str(ticket.get('attribution_id') or '');token=str(ticket.get('attribution_token') or '')
        if not aid or not token:raise RuntimeError('causal ticket/token missing')
        consumed=artifact.read_bytes();consumed_sha=sha_bytes(consumed)
        if consumed_sha.casefold()!=artifact_sha.casefold():raise RuntimeError('consumer SHA mismatch')
        value,unit=parse_answer(consumed.decode('utf-8',errors='strict'))
        vm=load_module(self.paths['unit'],f'nf_unit_for_r2511_{os.getpid()}_{run_id[:8]}');check=vm.dimensional_compatibility_local(unit,str(scenario['expected_unit']))
        numeric_ok=bool(value is not None and math.isfinite(value) and abs(float(value)-float(scenario['expected_value']))<=1e-9);dimensional_ok=bool(getattr(check,'known',False) and getattr(check,'compatible',False));verdict='PASS' if numeric_ok and dimensional_ok else 'FAIL'
        obs=self._record_observation(binding=binding,experience_id=eid,run_id=run_id,scenario=scenario,artifact_sha=artifact_sha,token=token,aid=aid,value=value,unit=unit,numeric_ok=numeric_ok,dimensional_ok=dimensional_ok);oid=str(obs.get('observation_id') or '')
        receipt={'schema':'novelfinder.causal_outcome_receipt.r258','receipt_id':sha_text('r2511-receipt:'+aid+':'+oid+':'+run_id)[:40],'attribution_id':aid,'observation_id':oid,'experience_id':eid,'binding_id':binding.get('binding_id'),'consumer_artifact_sha256':consumed_sha,'proof_mode':'wrapper_hash_bound_input','attribution_token':token,'producer_run_id':run_id}
        cert=self.r258.ingest_receipt(receipt,origin='r2511_multi_evidence_causal_collection')
        self._mirror_r259_run(scenario=scenario,run_id=run_id,eid=eid,pending=pending,artifact=artifact,artifact_sha=artifact_sha,binding=binding,aid=aid,oid=oid,cert=cert,verdict=verdict,numeric_ok=numeric_ok,dimensional_ok=dimensional_ok)
        row={'schema':'novelfinder.multi_evidence_causal_run.r2511','version':VERSION,'created_at':utcnow(),'scenario_id':scenario['id'],'run_id':run_id,'experience_id':eid,'teacher_model':pending.get('teacher_model'),'role':pending.get('role'),'artifact_path':rel_posix(self.root,artifact),'artifact_sha256':artifact_sha,'binding_id':binding.get('binding_id'),'binding_source_path':binding.get('source_path'),'binding_source_sha256':binding.get('source_sha256'),'attribution_id':aid,'observation_id':oid,'certificate_id':cert.get('certificate_id'),'certificate_status':cert.get('status'),'verdict':verdict,'numeric_ok':numeric_ok,'dimensional_ok':dimensional_ok,'expected_value':scenario['expected_value'],'expected_unit':scenario['expected_unit'],'causal_attribution_valid':cert.get('causal_attribution_valid') is True,'forward_eligible':bool(cert.get('forward_eligible')),'r253_forwarded':False,'candidate_for_training':0,'raw_response_persisted_in_run_ledger':False,'student_training_started':False}
        append_jsonl(self.run_ledger,row);self._event({'event':'CAUSAL_COLLECTION_CERTIFIED','run_id':run_id,'scenario_id':scenario['id'],'experience_id_sha256':sha_text(eid),'artifact_sha256':artifact_sha,'certificate_id':cert.get('certificate_id'),'verdict':verdict,'forward_eligible':bool(cert.get('forward_eligible'))})
        out={'version':VERSION,'status':'PASS' if str(cert.get('status'))=='CERTIFIED' else 'PARTIAL','scenario_id':scenario['id'],'run_id':run_id,'experience_id':eid,'teacher_model':pending.get('teacher_model'),'certificate_id':cert.get('certificate_id'),'certificate_status':cert.get('status'),'verdict':verdict,'numeric_ok':numeric_ok,'dimensional_ok':dimensional_ok,'causal_attribution_valid':cert.get('causal_attribution_valid') is True,'forward_eligible':bool(cert.get('forward_eligible')),'r253_forwarded':False,'candidate_for_training':0,'student_training_started':False,'raw_output_persisted':False};atomic_json(self.latest_path,out);return out
    def run_cycle(self)->dict[str,Any]:
        before=self.r2510.audit();created=self.run_next()
        if created.get('status') not in {'PASS','PARTIAL'}:
            return {'version':VERSION,'status':created.get('status'),'collection':created,'forward':None,'forwarded_total':before.get('forwarded_certificates',0),'candidate_for_training':0,'student_training_started':False}
        if created.get('certificate_status')!='CERTIFIED' or created.get('causal_attribution_valid') is not True:
            return {'version':VERSION,'status':'PARTIAL','collection':created,'forward':None,'forwarded_total':before.get('forwarded_certificates',0),'candidate_for_training':0,'student_training_started':False}
        fwd=self.r2510.forward_one();after=self.r2510.audit()
        ok=fwd.get('status')=='PASS' and int(after.get('forwarded_certificates') or 0)==int(before.get('forwarded_certificates') or 0)+1 and int(after.get('candidate_for_training') or 0)==0
        out={'version':VERSION,'status':'PASS' if ok else 'PARTIAL','collection':created,'forward':fwd,'forwarded_total':after.get('forwarded_certificates',0),'ready_certificates':after.get('ready_certificates',0),'r252_evidence_events':(after.get('r253_bridge_chain') or {}).get('r252_evidence_events'),'reconciliation_deferred':True,'candidate_for_training':0,'lifecycle_migration_ready':self._migration_ready(after),'student_training_started':False,'automatic_weight_training':False};atomic_json(self.latest_path,out);self._write_lifecycle_plan();return out
    def _migration_ready(self,audit:Mapping[str,Any]|None=None)->bool:
        a=dict(audit) if audit is not None else self.r2510.audit();runs=load_jsonl(self.run_ledger);cert_pass=sum(1 for r in runs if r.get('certificate_status')=='CERTIFIED' and r.get('verdict')=='PASS' and r.get('causal_attribution_valid') is True)
        total=int(a.get('forwarded_certificates') or 0)
        return bool(total>=int(self.config.get('target_total_forwarded_causal',5)) and cert_pass>=len(SCENARIOS) and a.get('r252_reconciliation_deferred') is True)
    def _write_lifecycle_plan(self)->dict[str,Any]:
        a=self.r2510.audit();ready=self._migration_ready(a);plan={'version':VERSION,'status':'LIFECYCLE_MIGRATED_STUDENT_ACTIVE' if ready else 'POST_MIGRATION_AUDIT_REQUIRED','current_r253_sha256':sha_file(self.paths['r253']),'legacy_candidate_zero_gate_present':False,'hash_pinned_dependents':['R2.5.8','R2.5.9','R2.5.10'],'coordinated_source_migration_required':False,'source_migration_performed':True,'target_total_forwarded_causal':int(self.config.get('target_total_forwarded_causal',5)),'forwarded_causal_current':int(a.get('forwarded_certificates') or 0),'new_scenarios_completed':len(self._completed_ids()),'new_scenarios_target':len(SCENARIOS),'candidate_for_training':int(a.get('candidate_for_training') or 0),'reconciliation_deferred':True,'lifecycle_migration_ready':ready,'student_training_started':False,'automatic_weight_training':False};atomic_json(self.lifecycle_plan_path,plan);return plan
    def audit_chain(self)->dict[str,Any]:
        rows=load_jsonl(self.event_ledger);prev=None;errors=[]
        for i,row in enumerate(rows):
            if row.get('previous_event_hash')!=prev:errors.append({'index':i,'error':'previous_hash_mismatch'})
            c=dict(row);exp=str(c.pop('event_hash',''));act=sha_text(canonical(c))
            if exp!=act:errors.append({'index':i,'error':'event_hash_mismatch'})
            prev=exp or None
        return {'status':'PASS' if not errors else 'FAIL','events':len(rows),'errors':errors}
    def audit(self)->dict[str,Any]:
        errors=[]
        try:self._check_base()
        except Exception as exc:errors.append({'error':'base_integrity','detail':f'{type(exc).__name__}: {exc}'})
        chain=self.audit_chain()
        if chain['status']!='PASS':errors.append({'error':'r2511_event_chain'})
        certs={str(c.get('certificate_id') or ''):c for c in load_jsonl(self.r258.certificate_ledger)}
        for r in load_jsonl(self.run_ledger):
            p=safe_under(self.root,str(r.get('artifact_path') or ''))
            if p is None or not p.is_file() or sha_file(p).casefold()!=str(r.get('artifact_sha256') or '').casefold():errors.append({'scenario_id':r.get('scenario_id'),'error':'artifact_drift_or_missing'})
            cid=str(r.get('certificate_id') or '')
            if not cid or cid not in certs:errors.append({'scenario_id':r.get('scenario_id'),'error':'certificate_missing'})
        try:r258a=self.r258.audit()
        except Exception as exc:r258a={'status':'ERROR'};errors.append({'error':'r258_audit_exception','detail':type(exc).__name__})
        if r258a.get('status')!='PASS':errors.append({'error':'r258_audit'})
        try:r2510a=self.r2510.audit()
        except Exception as exc:r2510a={'status':'ERROR'};errors.append({'error':'r2510_audit_exception','detail':type(exc).__name__})
        if r2510a.get('status')!='PASS':errors.append({'error':'r2510_audit'})
        plan=self._write_lifecycle_plan() if not errors else load_json(self.lifecycle_plan_path,{})
        report={'version':VERSION,'status':'PASS' if not errors else 'DRIFT_OR_INVALID','new_scenario_runs':len(load_jsonl(self.run_ledger)),'completed_scenarios':len(self._completed_ids()),'target_new_scenarios':len(SCENARIOS),'forwarded_causal_total':int(r2510a.get('forwarded_certificates') or 0) if isinstance(r2510a,dict) else None,'ready_certificates':int(r2510a.get('ready_certificates') or 0) if isinstance(r2510a,dict) else None,'r252_evidence_events':(r2510a.get('r253_bridge_chain') or {}).get('r252_evidence_events') if isinstance(r2510a,dict) else None,'candidate_for_training':int(r2510a.get('candidate_for_training') or 0) if isinstance(r2510a,dict) else None,'reconciliation_deferred':True,'lifecycle_migration_ready':bool(plan.get('lifecycle_migration_ready')),'r2511_event_chain':chain,'r258_status':r258a.get('status'),'r2510_status':r2510a.get('status'),'source_mutation_count':0,'errors':errors,'student_training_started':False,'automatic_weight_training':False};atomic_json(self.diag_dir/'audit_latest.json',report);return report
    def status(self)->dict[str,Any]:
        a=self.audit();n=self._next_scenario();return {'version':VERSION,'enabled':True,'local_only':True,'candidate_only':True,'math_physics_primary_foundation':True,'explicit_cycle_only':True,'max_new_certificate_per_run':1,'max_forward_per_run':1,'target_total_forwarded_causal':int(self.config.get('target_total_forwarded_causal',5)),'new_scenarios_completed':a.get('completed_scenarios'),'new_scenarios_remaining':max(0,len(SCENARIOS)-int(a.get('completed_scenarios') or 0)),'next_scenario_id':n.get('id') if n else None,'forwarded_causal_total':a.get('forwarded_causal_total'),'r252_evidence_events':a.get('r252_evidence_events'),'candidate_for_training':a.get('candidate_for_training'),'reconciliation_deferred':True,'lifecycle_source_migration_performed':True,'lifecycle_migration_ready':a.get('lifecycle_migration_ready'),'audit':a,'student_training_started':False,'automatic_weight_training':False}

def main(argv:Sequence[str]|None=None)->int:
    p=argparse.ArgumentParser();p.add_argument('command',choices=['status','audit','run-next','run-cycle','lifecycle-plan']);p.add_argument('--root',default=str(DEFAULT_ROOT));a=p.parse_args(argv);svc=MultiEvidenceCausalCollectionR2511(a.root)
    out=svc.status() if a.command=='status' else svc.audit() if a.command=='audit' else svc.run_next() if a.command=='run-next' else svc.run_cycle() if a.command=='run-cycle' else svc._write_lifecycle_plan();print(json.dumps(out,ensure_ascii=False,indent=2));st=str(out.get('status') or out.get('audit',{}).get('status') or 'PASS');return 0 if st in {'PASS','COLLECTION_TARGET_REACHED','DEFERRED_RESOURCE_PRESSURE','DEFERRED_FOR_ACTION','TEACHER_FAILED','PARTIAL','COLLECT_MORE_CAUSAL_EVIDENCE','READY_FOR_COORDINATED_LIFECYCLE_MIGRATION'} else 4
if __name__=='__main__':raise SystemExit(main())
