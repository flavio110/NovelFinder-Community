from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
import argparse, hashlib, importlib.util, json, math, os, re, subprocess, sys, tempfile, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence, Callable

VERSION='LCF-R2.5.13-student-alpha-benchmark-promotion-gate'
CTRL_SHA='BC9A62D055B5F6DBF4802B057C094E5F05421F036E3B17549D0F7E005A76ABE9'
COMPAT_SHA='07476167E57CC871E5ED34B77B53DEA1DE1B5A2D6B6D76A0056CF2E7E4FC47C5'
VER_SHA='190921D871DE1D74ED71406E98E61E8B2FE4D41CB920E70F1856EFA854B95598'
DEFAULT_ROOT= derive_project_root()
HOLDOUTS=[
 {'id':'force_5kg_4ms2','prompt':'Holdout de fisica. Uma massa de 5 kg acelera a 4 m/s^2. Calcule F=m*a. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':20.0,'unit':'N'},
 {'id':'energy_8n_3m','prompt':'Holdout de fisica. Uma forca constante de 8 N atua por 3 m. Calcule W=F*d. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':24.0,'unit':'J'},
 {'id':'power_200j_5s','prompt':'Holdout de fisica. Um trabalho de 200 J ocorre em 5 s. Calcule P=E/t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':40.0,'unit':'W'},
 {'id':'pressure_300n_3m2','prompt':'Holdout de fisica. Uma forca de 300 N atua em uma area de 3 m^2. Calcule p=F/A. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':100.0,'unit':'Pa'},
 {'id':'charge_4a_5s','prompt':'Holdout de fisica. Uma corrente de 4 A flui por 5 s. Calcule Q=I*t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':20.0,'unit':'C'},
 {'id':'frequency_15cycles_3s','prompt':'Holdout de fisica. Ocorrem 15 ciclos em 3 s. Calcule f=ciclos/t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':5.0,'unit':'Hz'},
 {'id':'voltage_24j_6c','prompt':'Holdout de fisica. Uma energia de 24 J e transferida por 6 C. Calcule V=E/Q. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':4.0,'unit':'V'},
 {'id':'resistance_12v_3a','prompt':'Holdout de fisica. Uma tensao de 12 V produz corrente de 3 A. Calcule R=V/I. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':4.0,'unit':'ohm'},
 {'id':'capacitance_10c_5v','prompt':'Holdout de fisica. Um capacitor armazena 10 C a 5 V. Calcule C=Q/V. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':2.0,'unit':'F'},
 {'id':'flux_3v_2s','prompt':'Holdout de fisica. Uma tensao constante de 3 V e aplicada por 2 s. Calcule o fluxo magnetico Phi=V*t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':6.0,'unit':'Wb'},
]

def utcnow():return datetime.now(timezone.utc).isoformat()
def sha_file(p:Path)->str:
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest().upper()
def sha_text(s:str)->str:return hashlib.sha256(str(s).encode('utf-8',errors='replace')).hexdigest()
def load_json(p:Path,d:Any=None)->Any:
 try:return json.loads(p.read_text(encoding='utf-8-sig'))
 except Exception:return d
def atomic_json(p:Path,o:Mapping[str,Any])->None:
 p.parent.mkdir(parents=True,exist_ok=True);t=p.with_suffix(p.suffix+'.tmp');t.write_text(json.dumps(dict(o),ensure_ascii=False,indent=2),encoding='utf-8');os.replace(t,p)
def load_module(p:Path,n:str):
 s=importlib.util.spec_from_file_location(n,p)
 if s is None or s.loader is None:raise ImportError(p)
 m=importlib.util.module_from_spec(s);sys.modules[n]=m;s.loader.exec_module(m);return m
def read_jsonl(p:Path):
 if not p.exists():return []
 out=[]
 for line in p.read_text(encoding='utf-8',errors='replace').splitlines():
  try:o=json.loads(line)
  except Exception:continue
  if isinstance(o,dict):out.append(o)
 return out
def norm_prompt(s:str)->str:return re.sub(r'\s+',' ',str(s or '').strip()).casefold()
def parse_teacher(s:str):
 m=re.search(r'VALUE\s*=\s*([-+]?\d+(?:[\.,]\d+)?)\s*;\s*UNIT\s*=\s*([^\r\n<]+)',str(s or ''),re.I)
 if not m:return {'parse_ok':False,'value':None,'unit':None}
 try:v=float(m.group(1).replace(',','.'))
 except Exception:return {'parse_ok':False,'value':None,'unit':None}
 return {'parse_ok':True,'value':v,'unit':m.group(2).strip().strip(' .,:;')}

class StudentAlphaBenchmarkR2513:
 def __init__(self,root:Path|str|None=None,*,worker_runner:Callable[[list[dict[str,Any]]],Mapping[str,Any]]|None=None,teacher_runner:Callable[[dict[str,Any]],Mapping[str,Any]]|None=None):
  self.root=Path(root) if root is not None else DEFAULT_ROOT
  self.controller=self.root/'novelfinder/services/student_alpha_controller_r2512.py';self.compat=self.root/'novelfinder/services/student_alpha_torchao_compat_r25121.py';self.verifier=self.root/'novelfinder/services/unit_dimension_verifier_r242.py'
  self.worker=policy_dynamic_value('dyn_cb471d1753b8312cd2c08702', self.root/'devtools/student_alpha_inference_worker_r2513.py');self.tpy=self.root/'venv_training/Scripts/python.exe';self.adapter=self.root/'data/training/checkpoints/student_alpha_r2512';self.dataset=self.root/'data/training/novelfinder_student_r22/student_sft_verified_r2512.jsonl';self.student_state=self.root/'data/runtime/student_alpha_r2512/student_state.json'
  self.cfg=self.root/'data/settings/student_alpha_benchmark_r2513.json';self.runtime=self.root/'data/runtime/student_alpha_benchmark_r2513';self.diag=self.root/'data/diagnostics/student_alpha_benchmark_r2513';self.latest=self.diag/'benchmark_latest.json';self.events=self.runtime/'benchmark_events.jsonl'
  self.runtime.mkdir(parents=True,exist_ok=True);self.diag.mkdir(parents=True,exist_ok=True);self.cfg.parent.mkdir(parents=True,exist_ok=True)
  self.worker_runner=policy_dynamic_value('dyn_2ec0f8b4e53a4a4578c8e057', worker_runner);self.teacher_runner=teacher_runner;self._verify_sources();self.config=self._config()
 def _verify_sources(self):
  for p,e,n in [(self.controller,CTRL_SHA,'R2.5.12 controller'),(self.compat,COMPAT_SHA,'R2.5.12.1 compat'),(self.verifier,VER_SHA,'unit verifier')]:
   if not p.is_file() or sha_file(p)!=e:raise RuntimeError(n+' missing or drifted')
 def _config(self):
  d={'version':VERSION,'enabled':True,'local_only':True,'holdout_count':10,'min_exact_rate':0.8,'min_parse_rate':0.9,'min_dimension_rate':0.9,'require_no_regression_vs_base':True,'teacher_model':'qwen3.5:2b','teacher_fallback_max':3,'automatic_promotion':False,'student_first_shadow':True,'teacher_fallback':True,'raw_output_persisted':False}
  o=load_json(self.cfg,{})
  if isinstance(o,dict):
   for k,v in o.items():
    if k in d:d[k]=v
  d.update({'version':VERSION,'enabled':True,'local_only':True,'automatic_promotion':False,'student_first_shadow':True,'teacher_fallback':True,'raw_output_persisted':False});atomic_json(self.cfg,d);return d
 def _checkpoint_files(self):
  ac=self.adapter/'adapter_config.json';weights=[self.adapter/'adapter_model.safetensors',self.adapter/'adapter_model.bin']
  w=next((x for x in weights if x.is_file()),None)
  if not ac.is_file() or w is None:raise RuntimeError('Student candidate checkpoint incomplete')
  return ac,w
 def checkpoint_fingerprint(self):
  ac,w=self._checkpoint_files();return {'adapter_config_sha256':sha_file(ac),'adapter_weights_sha256':sha_file(w),'fingerprint':sha_text(sha_file(ac)+'|'+sha_file(w))}
 def _prereq(self):
  st=load_json(self.student_state,{})
  if not isinstance(st,dict) or not st.get('student_enabled') or not st.get('learning_enabled') or str(st.get('training_status'))!='COMPLETED' or not st.get('training_completed'):raise RuntimeError('Student Alpha training is not COMPLETED')
  if int(st.get('dataset_examples') or 0)<5 or int(st.get('candidate_for_training') or 0)<5:raise RuntimeError('verified Student dataset below bootstrap minimum')
  if not self.dataset.is_file():raise RuntimeError('Student verified dataset missing')
  self._checkpoint_files();return st
 def holdout_fingerprint(self):return sha_text(json.dumps(HOLDOUTS,ensure_ascii=False,sort_keys=True,separators=(',',':')))
 def overlap_count(self):
  train=set()
  for row in read_jsonl(self.dataset):
   for m in row.get('messages') or []:
    if isinstance(m,dict) and str(m.get('role'))=='user':train.add(sha_text(norm_prompt(m.get('content') or '')))
  return sum(1 for t in HOLDOUTS if sha_text(norm_prompt(t['prompt'])) in train)
 def _run_worker(self):
  if self.worker_runner is not None:return dict(self.worker_runner(HOLDOUTS))
  if not self.tpy.is_file():raise RuntimeError('venv_training Python missing')
  compat=load_module(self.compat,f'nf_r25121_bench_{os.getpid()}').StudentTorchAoCompatR25121(self.root)
  with tempfile.TemporaryDirectory(prefix='nf_r2513_') as td:
   td=Path(td);inp=td/'tasks.json';out=td/'result.json';inp.write_text(json.dumps(HOLDOUTS,ensure_ascii=False),encoding='utf-8')
   env=dict(os.environ);env.update({'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','TOKENIZERS_PARALLELISM':'false'})
   with compat.isolated():
    cp=subprocess.run([str(self.tpy),str(self.worker),'--tasks',str(inp),'--adapter',str(self.adapter),'--out',str(out)],cwd=str(self.root),env=env,timeout=900)
   if cp.returncode!=0 or not out.is_file():raise RuntimeError(f'Student inference worker failed rc={cp.returncode}')
   return dict(load_json(out,{}))
 def _ver(self):return load_module(self.verifier,f'nf_r242_bench_{os.getpid()}_{id(self)}')
 def _score(self,results):
  by={str(x.get('id')):x for x in results if isinstance(x,dict)};vmod=self._ver();rows=[];p=n=d=0
  for t in HOLDOUTS:
   r=by.get(t['id'],{});parse=bool(r.get('parse_ok'));val=r.get('value');unit=r.get('unit');num=bool(parse and isinstance(val,(int,float)) and math.isclose(float(val),float(t['value']),rel_tol=1e-6,abs_tol=1e-6));dim=False
   if parse and unit:
    try:dim=bool(vmod.dimensional_compatibility_local(str(unit),str(t['unit'])).compatible)
    except Exception:dim=False
   exact=bool(num and dim);p+=int(parse);n+=int(exact);d+=int(dim)
   rows.append({'id':t['id'],'expected_value':t['value'],'expected_unit':t['unit'],'parse_ok':parse,'numeric_ok':num,'dimensional_ok':dim,'exact_ok':exact,'output_sha256':r.get('output_sha256')})
  total=len(HOLDOUTS);return {'rows':rows,'parse_count':p,'exact_count':n,'dimension_count':d,'parse_rate':round(p/total,4),'exact_rate':round(n/total,4),'dimension_rate':round(d/total,4)}
 def _teacher(self,t):
  if self.teacher_runner is not None:return dict(self.teacher_runner(t))
  payload={'model':str(self.config.get('teacher_model') or 'qwen3.5:2b'),'prompt':t['prompt'],'stream':False,'think':False,'keep_alive':0,'options':{'temperature':0,'num_predict':64}}
  try:
   req=urllib.request.Request('http://127.0.0.1:11434/api/generate',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'},method='POST')
   with urllib.request.urlopen(req,timeout=180) as resp:o=json.loads(resp.read().decode('utf-8','replace'))
   raw=str(o.get('response') or '');p=parse_teacher(raw);p['available']=True;p['output_sha256']=sha_text(raw);return p
  except Exception as e:return {'available':False,'parse_ok':False,'error_sha256':sha_text(type(e).__name__+':'+str(e))}
 def _append_event(self,report_path:Path):
  prev='0'*64
  if self.events.exists():
   lines=[x for x in self.events.read_text(encoding='utf-8',errors='replace').splitlines() if x.strip()]
   if lines:
    try:prev=json.loads(lines[-1]).get('event_hash') or prev
    except Exception:pass
  core={'version':VERSION,'created_at':utcnow(),'report_sha256':sha_file(report_path),'checkpoint_fingerprint':self.checkpoint_fingerprint()['fingerprint'],'prev_event_hash':prev}
  core['event_hash']=sha_text(json.dumps(core,sort_keys=True,separators=(',',':')))
  with self.events.open('a',encoding='utf-8',newline='\n') as f:f.write(json.dumps(core,separators=(',',':'))+'\n')
  return core
 def run(self):
  st=self._prereq();overlap=self.overlap_count();cpfp=self.checkpoint_fingerprint();worker=policy_dynamic_value('dyn_f9702ee389042943b7753efc', self._run_worker())
  if str(worker.get('status'))!='PASS':raise RuntimeError('worker status not PASS')
  base=self._score(worker.get('base_results') or []);student=self._score(worker.get('student_results') or [])
  fails=[t for t,row in zip(HOLDOUTS,student['rows']) if not row['exact_ok']];teacher=[]
  for t in fails[:int(self.config.get('teacher_fallback_max',3))]:
   tr=self._teacher(t);num=bool(tr.get('parse_ok') and isinstance(tr.get('value'),(int,float)) and math.isclose(float(tr['value']),float(t['value']),rel_tol=1e-6,abs_tol=1e-6));dim=False
   if tr.get('parse_ok') and tr.get('unit'):
    try:dim=bool(self._ver().dimensional_compatibility_local(str(tr['unit']),str(t['unit'])).compatible)
    except Exception:dim=False
   teacher.append({'id':t['id'],'available':bool(tr.get('available')),'parse_ok':bool(tr.get('parse_ok')),'numeric_ok':num,'dimensional_ok':dim,'exact_ok':bool(num and dim),'output_sha256':tr.get('output_sha256'),'error_sha256':tr.get('error_sha256')})
  eligible=(overlap==0 and student['exact_rate']>=float(self.config['min_exact_rate']) and student['parse_rate']>=float(self.config['min_parse_rate']) and student['dimension_rate']>=float(self.config['min_dimension_rate']) and (not self.config.get('require_no_regression_vs_base') or student['exact_rate']>=base['exact_rate']))
  report={'version':VERSION,'status':'PASS','created_at':utcnow(),'holdout_count':len(HOLDOUTS),'holdout_fingerprint':self.holdout_fingerprint(),'training_overlap_count':overlap,'checkpoint':cpfp,'student_state_training_status':st.get('training_status'),'base':base,'student':student,'teacher_fallback_results':teacher,'teacher_fallback_attempted':len(teacher),'promotion_gate':{'eligible':bool(eligible),'automatic_promotion':False,'min_exact_rate':self.config['min_exact_rate'],'min_parse_rate':self.config['min_parse_rate'],'min_dimension_rate':self.config['min_dimension_rate'],'require_no_regression_vs_base':bool(self.config['require_no_regression_vs_base']),'student_exact_rate':student['exact_rate'],'base_exact_rate':base['exact_rate'],'reason':'ELIGIBLE_FOR_CONTROLLED_PROMOTION' if eligible else 'KEEP_SHADOW_LEARN_MORE'},'student_first_shadow':True,'teacher_fallback':True,'checkpoint_promoted':False,'raw_output_persisted':False,'automatic_weight_training':False}
  runid=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f');rp=self.diag/runid/'benchmark.json';atomic_json(rp,report);atomic_json(self.latest,report);self._append_event(rp);return report
 def _audit_chain(self):
  prev='0'*64;errors=[];count=0
  if self.events.exists():
   for i,line in enumerate(self.events.read_text(encoding='utf-8',errors='replace').splitlines(),1):
    if not line.strip():continue
    try:o=json.loads(line);h=o.get('event_hash');core={k:v for k,v in o.items() if k!='event_hash'};exp=sha_text(json.dumps(core,sort_keys=True,separators=(',',':')))
    except Exception as e:errors.append(f'line_{i}_parse');continue
    if core.get('prev_event_hash')!=prev:errors.append(f'line_{i}_prev')
    if h!=exp:errors.append(f'line_{i}_hash')
    prev=h;count+=1
  return {'status':'PASS' if not errors else 'FAIL','events':count,'errors':errors}
 def audit(self):
  errors=[];latest=load_json(self.latest,{})
  try:self._prereq()
  except Exception as e:errors.append('prereq:'+type(e).__name__)
  if latest:
   try:
    if latest.get('checkpoint',{}).get('fingerprint')!=self.checkpoint_fingerprint()['fingerprint']:errors.append('checkpoint_drift')
    if latest.get('holdout_fingerprint')!=self.holdout_fingerprint():errors.append('holdout_drift')
    if int(latest.get('training_overlap_count') or 0)!=0:errors.append('train_holdout_overlap')
   except Exception as e:errors.append('audit:'+type(e).__name__)
  chain=self._audit_chain()
  if chain['status']!='PASS':errors.append('event_chain')
  return {'version':VERSION,'status':'PASS' if not errors else 'DRIFT_OR_INVALID','benchmark_runs':chain['events'],'benchmark_available':bool(latest),'promotion_eligible':bool((latest.get('promotion_gate') or {}).get('eligible')) if isinstance(latest,dict) else False,'student_exact_rate':((latest.get('student') or {}).get('exact_rate')) if isinstance(latest,dict) else None,'base_exact_rate':((latest.get('base') or {}).get('exact_rate')) if isinstance(latest,dict) else None,'checkpoint_promoted':False,'student_first_shadow':True,'teacher_fallback':True,'automatic_promotion':False,'event_chain':chain,'errors':errors}
 def status(self):
  a=self.audit();latest=load_json(self.latest,{})
  return {'version':VERSION,'enabled':True,'local_only':True,'student_training_completed':bool(load_json(self.student_state,{}).get('training_completed')),'holdout_count':len(HOLDOUTS),'benchmark_runs':a['benchmark_runs'],'benchmark_available':a['benchmark_available'],'student_exact_rate':a['student_exact_rate'],'base_exact_rate':a['base_exact_rate'],'promotion_eligible':a['promotion_eligible'],'student_first_shadow':True,'teacher_fallback':True,'checkpoint_promoted':False,'automatic_promotion':False,'audit':a}
 def promotion_plan(self):
  a=self.audit();return {'version':VERSION,'status':'ELIGIBLE_FOR_CONTROLLED_PROMOTION' if a['promotion_eligible'] and a['status']=='PASS' else 'KEEP_SHADOW_LEARN_MORE','benchmark_status':a['status'],'promotion_eligible':a['promotion_eligible'],'student_exact_rate':a['student_exact_rate'],'base_exact_rate':a['base_exact_rate'],'checkpoint_promoted':False,'automatic_promotion':False,'next':'R2.5.14_CONTROLLED_STUDENT_AUTHORITY' if a['promotion_eligible'] else 'COLLECT_FAILURES_AS_CAUSAL_EVIDENCE_AND_RETRAIN'}

def main(argv:Sequence[str]|None=None):
 p=argparse.ArgumentParser();p.add_argument('command',choices=['run','status','audit','plan']);p.add_argument('--root',default=str(DEFAULT_ROOT));a=p.parse_args(argv);s=StudentAlphaBenchmarkR2513(a.root);o=s.run() if a.command=='run' else s.status() if a.command=='status' else s.audit() if a.command=='audit' else s.promotion_plan();print(json.dumps(o,ensure_ascii=False,indent=2));return 0 if str(o.get('status') or '') not in {'DRIFT_OR_INVALID','FAIL'} else 5
if __name__=='__main__':raise SystemExit(main())
