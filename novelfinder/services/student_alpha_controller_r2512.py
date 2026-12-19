from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
import argparse, hashlib, importlib.util, json, os, shutil, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence, Callable

VERSION='LCF-R2.5.12-student-alpha-activation'
R252_REQUIRED_SHA256='E52E1F49890AE2071E7584D25718B420A3D2F1783A01496129D96AA68F2682B6'
DEFAULT_ROOT= derive_project_root()

def utcnow():return datetime.now(timezone.utc).isoformat()
def sha_file(p:Path)->str:
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def load_json(p:Path,d:Any=None)->Any:
 try:return json.loads(p.read_text(encoding='utf-8-sig'))
 except Exception:return d
def atomic_json(p:Path,o:Mapping[str,Any])->None:
 p.parent.mkdir(parents=True,exist_ok=True);t=p.with_suffix(p.suffix+'.tmp');t.write_text(json.dumps(dict(o),ensure_ascii=False,indent=2),encoding='utf-8');os.replace(t,p)
def load_module(p:Path,n:str):
 s=importlib.util.spec_from_file_location(n,p)
 if s is None or s.loader is None:raise ImportError(p)
 m=importlib.util.module_from_spec(s);sys.modules[n]=m;s.loader.exec_module(m);return m



def _training_timeout()->float:
 try:value=float(os.getenv('NOVELFINDER_TRAINING_TIMEOUT_SECONDS','21600'))
 except ValueError:value=21600.0
 return value if value>0 else 21600.0

def _bounded_training_call(cmd:list[str],*,env:dict[str,str]|None,cwd:str|None)->tuple[int,bool]:
 """run com prazo; estouro mata o treino e vira rc=124, que o fluxo ja grava como FAILED."""
 try:return int(subprocess.run(cmd,env=env,cwd=cwd,timeout=_training_timeout(),check=False).returncode),False
 except subprocess.TimeoutExpired:return 124,True

def read_jsonl(p:Path):
 if not p.exists():return []
 out=[]
 for line in p.read_text(encoding='utf-8',errors='replace').splitlines():
  try:o=json.loads(line)
  except Exception:continue
  if isinstance(o,dict):out.append(o)
 return out

class StudentAlphaControllerR2512:
 def __init__(self,root:Path|str|None=None,*,training_runner:Callable[[list[str],dict[str,str]],int]|None=None,resource_probe:Callable[[],Mapping[str,Any]]|None=None):
  self.root=Path(root) if root is not None else DEFAULT_ROOT
  self.r252=self.root/'novelfinder/services/verified_experience_engine_r252.py'
  self.cfg=self.root/'data/settings/student_alpha_r2512.json'
  self.runtime=self.root/'data/runtime/student_alpha_r2512';self.diag=self.root/'data/diagnostics/student_alpha_r2512';self.training=policy_dynamic_value('dyn_875d911d70cfe0aac490d355', self.root/'data/training/student_alpha_r2512')
  self.dataset_dir=self.root/'data/training/novelfinder_student_r22';self.dataset=self.dataset_dir/'student_sft_verified_r2512.jsonl';self.dataset_info=self.dataset_dir/'dataset_info.json'
  self.tpy=self.root/'venv_training/Scripts/python.exe';self.hf=self.root/'data/training/hf_cache'
  self.state_path=self.runtime/'student_state.json';self.latest=self.diag/'student_alpha_latest.json';self.profile=self.root/'data/settings/training_profiles/qwen3_06b_lora_verified_r2512.yaml'
  for p in (self.runtime,self.diag,self.training,self.dataset_dir,self.profile.parent):p.mkdir(parents=True,exist_ok=True)
  if not self.r252.is_file() or sha_file(self.r252).casefold()!=R252_REQUIRED_SHA256.casefold():raise RuntimeError('R2.5.2.1 verified engine missing or drifted')
  self.training_runner=policy_dynamic_value('dyn_e427cdc67dacd4b85e5110b8', training_runner);self.resource_probe=policy_dynamic_value('dyn_03b3c0435691b86d490afc3b', resource_probe)
  self.config=self._config()
 def _config(self):
  d={'version':VERSION,'student_enabled':True,'learning_enabled':True,'student_stage':'alpha','base_model':'Qwen/Qwen3-0.6B-Base','student_first_shadow':True,'teacher_fallback':True,'train_only_verified':True,'minimum_verified_examples':5,'automatic_weight_training':False,'promotion_requires_benchmark':True,'math_physics_primary_foundation':True,'cpu_pause_percent':80.0,'ram_floor_mb':4096.0,'min_cuda_free_mb':1800.0}
  old=load_json(self.cfg,{})
  if isinstance(old,dict):
   for k,v in old.items():
    if k in d:d[k]=v
  d.update({'version':VERSION,'student_enabled':True,'learning_enabled':True,'student_first_shadow':True,'teacher_fallback':True,'train_only_verified':True,'automatic_weight_training':False,'promotion_requires_benchmark':True,'math_physics_primary_foundation':True})
  atomic_json(self.cfg,d);return d
 def _engine(self):return load_module(self.r252,f'nf_r252_student_{os.getpid()}_{id(self)}').VerifiedExperienceEngineR252(root=self.root)
 def reconcile_and_prepare(self):
  eng=self._engine();recon=eng.reconcile(run_auto=True);cand=int(recon.get('candidate_for_training') or 0)
  if str(recon.get('status'))!='PASS' or cand<int(self.config.get('minimum_verified_examples',5)):raise RuntimeError(f'not enough verified candidates: {cand}')
  exp=eng.export_dataset();src=Path(str(exp.get('dataset') or ''))
  if not src.is_file():raise RuntimeError('R2.5.2 verified dataset missing')
  rows=[]
  for o in read_jsonl(src):
   msgs=o.get('messages');meta=o.get('metadata') or {}
   if not isinstance(msgs,list) or len(msgs)<2 or str((msgs[-1] or {}).get('role') or '')!='assistant':continue
   if not meta.get('experience_id'):continue
   rows.append({'messages':msgs,'metadata':{**meta,'causal_verified_bootstrap':True,'student_stage':'alpha'}})
  if len(rows)<int(self.config.get('minimum_verified_examples',5)):raise RuntimeError('exported verified dataset below minimum')
  with self.dataset.open('w',encoding='utf-8',newline='\n') as f:
   for r in rows:f.write(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n')
  info={'novelfinder_verified_r2512':{'file_name':str(self.dataset),'formatting':'sharegpt','columns':{'messages':'messages'},'tags':{'role_tag':'role','content_tag':'content','user_tag':'user','assistant_tag':'assistant','system_tag':'system'}}};atomic_json(self.dataset_info,info)
  manifest={'version':VERSION,'created_at':utcnow(),'dataset':str(self.dataset),'verified_examples':len(rows),'r252_candidate_for_training':cand,'operational_smoke_excluded':True,'causal_evidence_required_by_bootstrap':True,'student_enabled':True,'training_started':False};atomic_json(self.dataset.with_suffix('.jsonl.manifest.json'),manifest)
  self._profile()
  st=self._state();st.update({'student_enabled':True,'learning_enabled':True,'dataset_ready':True,'dataset_examples':len(rows),'candidate_for_training':cand,'training_started':False,'training_completed':False,'checkpoint_promoted':False,'student_first_shadow':True,'teacher_fallback':True,'updated_at':utcnow()});atomic_json(self.state_path,st);atomic_json(self.latest,st);return st
 def _model_snapshot(self):
  base=self.hf/'hub/models--Qwen--Qwen3-0.6B-Base/snapshots'
  if not base.is_dir():base=self.hf/'models--Qwen--Qwen3-0.6B-Base/snapshots'
  if not base.is_dir():return None
  xs=sorted([p for p in base.iterdir() if p.is_dir()],key=lambda p:p.stat().st_mtime,reverse=True);return xs[0] if xs else None
 def _profile(self):
  snap=self._model_snapshot();model=str(snap).replace('\\','/') if snap else 'Qwen/Qwen3-0.6B-Base';out=str((self.root/'data/training/checkpoints/student_alpha_r2512').resolve()).replace('\\','/')
  txt=f"""model_name_or_path: {model}\nstage: sft\ndo_train: true\nfinetuning_type: lora\nlora_target: all\ndataset: novelfinder_verified_r2512\ndataset_dir: {str(self.root/'data/training/novelfinder_student_r22').replace(chr(92),'/')}\ntemplate: qwen3\ncutoff_len: 512\nmax_samples: 100000\noverwrite_cache: false\npreprocessing_num_workers: 1\ndataloader_num_workers: 0\noutput_dir: {out}\nlogging_steps: 1\nsave_steps: 5\nplot_loss: true\noverwrite_output_dir: false\nper_device_train_batch_size: 1\ngradient_accumulation_steps: 4\nlearning_rate: 0.00005\nnum_train_epochs: 2.0\nlr_scheduler_type: cosine\nwarmup_ratio: 0.05\nfp16: true\nbf16: false\ngradient_checkpointing: true\nreport_to: none\n""";self.profile.write_text(txt,encoding='utf-8',newline='\n');return self.profile
 def _state(self):
  o=load_json(self.state_path,{})
  return dict(o) if isinstance(o,dict) else {}
 def _resources(self):
  if self.resource_probe is not None:return dict(self.resource_probe())
  out={'cpu_percent':0.0,'available_ram_mb':999999.0,'cuda_available':False,'cuda_free_mb':0.0}
  try:
   import psutil;out['cpu_percent']=float(psutil.cpu_percent(interval=.3));out['available_ram_mb']=round(psutil.virtual_memory().available/1048576,2)
  except Exception:pass
  if self.tpy.is_file():
   cp=subprocess.run([str(self.tpy),'-c','import json,torch; print(json.dumps({"cuda":bool(torch.cuda.is_available()),"free":(torch.cuda.mem_get_info()[0]/1048576 if torch.cuda.is_available() else 0)}))'],capture_output=True,text=True,timeout=30)
   if cp.returncode==0:
    try:j=json.loads((cp.stdout or '').strip().splitlines()[-1]);out['cuda_available']=bool(j.get('cuda'));out['cuda_free_mb']=float(j.get('free') or 0)
    except Exception:pass
  return out
 def train(self):
  st=self._state()
  if not st.get('dataset_ready'):st=self.reconcile_and_prepare()
  if not self.tpy.is_file():
   st.update({'training_started':False,'training_completed':False,'training_status':'TRAINING_VENV_MISSING','updated_at':utcnow()});atomic_json(self.state_path,st);atomic_json(self.latest,st);return st
  snap=self._model_snapshot()
  if snap is None:
   st.update({'training_started':False,'training_completed':False,'training_status':'STUDENT_WEIGHTS_MISSING','updated_at':utcnow()});atomic_json(self.state_path,st);atomic_json(self.latest,st);return st
  rs=self._resources()
  if float(rs.get('cpu_percent') or 0)>=float(self.config.get('cpu_pause_percent',80)) or float(rs.get('available_ram_mb') or 0)<float(self.config.get('ram_floor_mb',4096)) or (rs.get('cuda_available') and float(rs.get('cuda_free_mb') or 0)<float(self.config.get('min_cuda_free_mb',1800))):
   st.update({'training_started':False,'training_completed':False,'training_status':'DEFERRED_RESOURCE_PRESSURE','resource_state':rs,'updated_at':utcnow()});atomic_json(self.state_path,st);atomic_json(self.latest,st);return st
  self._profile();env=dict(os.environ);env.update({'HF_HOME':str(self.hf),'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','TOKENIZERS_PARALLELISM':'false'})
  cmd=[str(self.tpy),'-m','llamafactory.cli','train',str(self.profile)]
  st.update({'training_started':True,'training_completed':False,'training_status':'RUNNING','started_at':utcnow(),'resource_state':rs,'command_sha256':hashlib.sha256(' '.join(cmd).encode()).hexdigest(),'updated_at':utcnow()});atomic_json(self.state_path,st);atomic_json(self.latest,st)
  if self.training_runner is not None:rc,timed_out=int(self.training_runner(cmd,env)),False
  else:rc,timed_out=_bounded_training_call(cmd,env=env,cwd=str(self.root))
  outdir=self.root/'data/training/checkpoints/student_alpha_r2512';adapter=(outdir/'adapter_config.json').is_file()
  st=self._state();st.update({'training_started':True,'training_completed':bool(rc==0 and adapter),'training_status':'COMPLETED' if rc==0 and adapter else 'FAILED','returncode':int(rc),'timed_out':bool(timed_out),'candidate_checkpoint':str(outdir),'checkpoint_promoted':False,'student_first_shadow':True,'teacher_fallback':True,'finished_at':utcnow(),'updated_at':utcnow()});atomic_json(self.state_path,st);atomic_json(self.latest,st);return st
 def audit(self):
  st=self._state();errors=[]
  if not st.get('student_enabled'):errors.append('student_disabled')
  if not self.dataset.is_file():errors.append('dataset_missing')
  rows=read_jsonl(self.dataset);n=len(rows)
  if n<int(self.config.get('minimum_verified_examples',5)):errors.append('verified_dataset_below_minimum')
  recon=load_json(self.root/'data/diagnostics/verified_experience_r252/reconciliation_latest.json',{})
  if int((recon or {}).get('candidate_for_training') or 0)<int(self.config.get('minimum_verified_examples',5)):errors.append('r252_candidates_below_minimum')
  return {'version':VERSION,'status':'PASS' if not errors else 'FAIL','student_enabled':bool(st.get('student_enabled')),'learning_enabled':bool(st.get('learning_enabled')),'dataset_examples':n,'r252_candidate_for_training':int((recon or {}).get('candidate_for_training') or 0),'training_started':bool(st.get('training_started')),'training_completed':bool(st.get('training_completed')),'training_status':st.get('training_status'),'student_first_shadow':True,'teacher_fallback':True,'checkpoint_promoted':bool(st.get('checkpoint_promoted')),'automatic_weight_training':False,'errors':errors}
 def status(self):
  a=self.audit();return {'version':VERSION,'enabled':a['student_enabled'],'learning_enabled':a['learning_enabled'],'student_stage':'alpha','base_model':'Qwen/Qwen3-0.6B-Base','dataset_examples':a['dataset_examples'],'candidate_for_training':a['r252_candidate_for_training'],'training_started':a['training_started'],'training_completed':a['training_completed'],'training_status':a['training_status'],'student_first_shadow':True,'teacher_fallback':True,'checkpoint_promoted':a['checkpoint_promoted'],'automatic_weight_training':False,'audit':a}

def main(argv:Sequence[str]|None=None):
 p=argparse.ArgumentParser();p.add_argument('command',choices=['prepare','train','status','audit']);p.add_argument('--root',default=str(DEFAULT_ROOT));a=p.parse_args(argv);s=StudentAlphaControllerR2512(a.root);o=s.reconcile_and_prepare() if a.command=='prepare' else s.train() if a.command=='train' else s.status() if a.command=='status' else s.audit();print(json.dumps(o,ensure_ascii=False,indent=2));return 0 if str(o.get('status') or o.get('training_status') or '') not in {'FAIL','FAILED','TRAINING_VENV_MISSING','STUDENT_WEIGHTS_MISSING'} else 4
if __name__=='__main__':raise SystemExit(main())
