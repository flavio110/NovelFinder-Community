from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import argparse, hashlib, importlib.util, json, math, os, re, shutil, subprocess, sys, tempfile, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

VERSION='LCF-R2.5.13.1-semantic-benchmark-failure-autolearn'
R2513_SHA='9536C92B0ADC5A4FFA915B8C250AF35C8019EEF84DAAECB8D565F2EEC6F2E21F'
R2513_WORKER_SHA=""
CTRL_SHA='FA006E77AEB20AFFE4D7B709ECA7DEB3CB8499E6C3925FFE206C537DF9D360EF'
COMPAT_SHA='07476167E57CC871E5ED34B77B53DEA1DE1B5A2D6B6D76A0056CF2E7E4FC47C5'
VER_SHA='190921D871DE1D74ED71406E98E61E8B2FE4D41CB920E70F1856EFA854B95598'
DEFAULT_ROOT= derive_project_root()

HOLDOUT_B=[
 {'id':'b_force_6kg_7ms2','prompt':'Fresh holdout B. Uma massa de 6 kg acelera a 7 m/s^2. Calcule F=m*a. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':42.0,'unit':'N'},
 {'id':'b_work_11n_2m','prompt':'Fresh holdout B. Uma forca constante de 11 N atua por 2 m. Calcule W=F*d. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':22.0,'unit':'J'},
 {'id':'b_power_180j_6s','prompt':'Fresh holdout B. Um trabalho de 180 J ocorre em 6 s. Calcule P=E/t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':30.0,'unit':'W'},
 {'id':'b_pressure_420n_7m2','prompt':'Fresh holdout B. Uma forca de 420 N atua em 7 m^2. Calcule p=F/A. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':60.0,'unit':'Pa'},
 {'id':'b_charge_3a_8s','prompt':'Fresh holdout B. Uma corrente de 3 A flui por 8 s. Calcule Q=I*t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':24.0,'unit':'C'},
 {'id':'b_frequency_24cycles_6s','prompt':'Fresh holdout B. Ocorrem 24 ciclos em 6 s. Calcule f=ciclos/t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':4.0,'unit':'Hz'},
 {'id':'b_voltage_35j_7c','prompt':'Fresh holdout B. Uma energia de 35 J e transferida por 7 C. Calcule V=E/Q. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':5.0,'unit':'V'},
 {'id':'b_resistance_18v_6a','prompt':'Fresh holdout B. Uma tensao de 18 V produz corrente de 6 A. Calcule R=V/I. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':3.0,'unit':'ohm'},
 {'id':'b_capacitance_12c_4v','prompt':'Fresh holdout B. Um capacitor armazena 12 C a 4 V. Calcule C=Q/V. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':3.0,'unit':'F'},
 {'id':'b_flux_4v_3s','prompt':'Fresh holdout B. Uma tensao constante de 4 V e aplicada por 3 s. Calcule Phi=V*t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':12.0,'unit':'Wb'},
]
HOLDOUT_C=[
 {'id':'c_force_9kg_2ms2','prompt':'Fresh holdout C. Uma massa de 9 kg acelera a 2 m/s^2. Calcule F=m*a. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':18.0,'unit':'N'},
 {'id':'c_work_7n_6m','prompt':'Fresh holdout C. Uma forca constante de 7 N atua por 6 m. Calcule W=F*d. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':42.0,'unit':'J'},
 {'id':'c_power_144j_8s','prompt':'Fresh holdout C. Um trabalho de 144 J ocorre em 8 s. Calcule P=E/t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':18.0,'unit':'W'},
 {'id':'c_pressure_360n_6m2','prompt':'Fresh holdout C. Uma forca de 360 N atua em 6 m^2. Calcule p=F/A. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':60.0,'unit':'Pa'},
 {'id':'c_charge_6a_3s','prompt':'Fresh holdout C. Uma corrente de 6 A flui por 3 s. Calcule Q=I*t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':18.0,'unit':'C'},
 {'id':'c_frequency_21cycles_7s','prompt':'Fresh holdout C. Ocorrem 21 ciclos em 7 s. Calcule f=ciclos/t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':3.0,'unit':'Hz'},
 {'id':'c_voltage_48j_8c','prompt':'Fresh holdout C. Uma energia de 48 J e transferida por 8 C. Calcule V=E/Q. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':6.0,'unit':'V'},
 {'id':'c_resistance_20v_4a','prompt':'Fresh holdout C. Uma tensao de 20 V produz corrente de 4 A. Calcule R=V/I. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':5.0,'unit':'ohm'},
 {'id':'c_capacitance_18c_6v','prompt':'Fresh holdout C. Um capacitor armazena 18 C a 6 V. Calcule C=Q/V. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':3.0,'unit':'F'},
 {'id':'c_flux_5v_4s','prompt':'Fresh holdout C. Uma tensao constante de 5 V e aplicada por 4 s. Calcule Phi=V*t. Responda somente VALUE=<numero>; UNIT=<unidade SI>.','value':20.0,'unit':'Wb'},
]



def _training_timeout()->float:
 try:value=float(os.getenv('NOVELFINDER_TRAINING_TIMEOUT_SECONDS','21600'))
 except ValueError:value=21600.0
 return value if value>0 else 21600.0

def _bounded_training_call(cmd:list[str],*,env:dict[str,str]|None,cwd:str|None)->tuple[int,bool]:
 """run com prazo; estouro mata o treino e vira rc=124, que o fluxo ja grava como FAILED."""
 try:return int(subprocess.run(cmd,env=env,cwd=cwd,timeout=_training_timeout(),check=False).returncode),False
 except subprocess.TimeoutExpired:return 124,True

def utcnow(): return datetime.now(timezone.utc).isoformat()
def sha_file(p:Path)->str:
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
 return h.hexdigest().upper()
def sha_text(s:str)->str:return hashlib.sha256(str(s).encode('utf-8',errors='replace')).hexdigest()
def load_json(p:Path,d=None):
 try:return json.loads(p.read_text(encoding='utf-8-sig'))
 except Exception:return d
def atomic_json(p:Path,o):
 p.parent.mkdir(parents=True,exist_ok=True);t=p.with_suffix(p.suffix+'.tmp');t.write_text(json.dumps(o,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(t,p)
def read_jsonl(p:Path):
 if not p.exists():return []
 out=[]
 for line in p.read_text(encoding='utf-8',errors='replace').splitlines():
  try:o=json.loads(line)
  except Exception:continue
  if isinstance(o,dict):out.append(o)
 return out
def load_module(p:Path,n:str):
 s=importlib.util.spec_from_file_location(n,p)
 if s is None or s.loader is None:raise ImportError(p)
 m=importlib.util.module_from_spec(s);sys.modules[n]=m;s.loader.exec_module(m);return m
def fmt_num(v):
 f=float(v)
 return str(int(f)) if f.is_integer() else ('%.10g'%f)

class AutoLearnR25131:
 def __init__(self,root=None,*,inference_runner:Callable|None=None,training_runner:Callable|None=None,teacher_runner:Callable|None=None,resource_probe:Callable|None=None):
  self.root=Path(root) if root is not None else DEFAULT_ROOT
  self.r2513=self.root/'novelfinder/services/student_alpha_benchmark_r2513.py';self.r2513_worker=policy_dynamic_value('dyn_6374deaa9ee3de930f40914e', self.root/'devtools/student_alpha_inference_worker_r2513.py');self.controller=self.root/'novelfinder/services/student_alpha_controller_r2512.py';self.compat=self.root/'novelfinder/services/student_alpha_torchao_compat_r25121.py';self.verifier=self.root/'novelfinder/services/unit_dimension_verifier_r242.py'
  self.worker=policy_dynamic_value('dyn_a56fef0f801afd12b879fb71', self.root/'devtools/student_semantic_inference_worker_r25131.py');self.tpy=self.root/'venv_training/Scripts/python.exe';self.hf=self.root/'data/training/hf_cache';self.dataset_dir=self.root/'data/training/novelfinder_student_r22';self.base_dataset=self.dataset_dir/'student_sft_verified_r2512.jsonl';self.dataset_info=self.dataset_dir/'dataset_info.json';self.base_adapter=self.root/'data/training/checkpoints/student_alpha_r2512'
  self.runtime=self.root/'data/runtime/student_autolearn_r25131';self.diag=self.root/'data/diagnostics/student_autolearn_r25131';self.latest=self.diag/'autolearn_latest.json';self.events=self.runtime/'events.jsonl';self.profile_dir=self.root/'data/settings/training_profiles'
  for p in (self.runtime,self.diag,self.profile_dir):p.mkdir(parents=True,exist_ok=True)
  self.inference_runner=inference_runner;self.training_runner=policy_dynamic_value('dyn_2fcf8e8741ed8968fd065dc4', training_runner);self.teacher_runner=teacher_runner;self.resource_probe=policy_dynamic_value('dyn_75a25ca426733880ed999862', resource_probe)
  self._verify()
  self.old=load_module(self.r2513,f'nf_r2513_autolearn_{os.getpid()}_{id(self)}')
  self.holdout_a=list(self.old.HOLDOUTS)
 def _verify(self):
  for p,e,n in [(self.r2513,R2513_SHA,'R2.5.13 service'),(self.r2513_worker,R2513_WORKER_SHA,'R2.5.13 worker'),(self.controller,CTRL_SHA,'Student controller'),(self.compat,COMPAT_SHA,'TorchAO compat'),(self.verifier,VER_SHA,'dimension verifier')]:
   if not p.is_file() or sha_file(p)!=e:raise RuntimeError(n+' missing or drifted')
  st=load_json(self.root/'data/runtime/student_alpha_r2512/student_state.json',{}) or {}
  if not st.get('training_completed') or str(st.get('training_status'))!='COMPLETED':raise RuntimeError('Student R2.5.12 not completed')
  if not (self.base_adapter/'adapter_config.json').is_file():raise RuntimeError('base adapter missing')
 def _vermod(self):return load_module(self.verifier,f'nf_r242_autolearn_{os.getpid()}_{id(self)}')
 def _base_snapshot(self):
  for p in [self.hf/'hub/models--Qwen--Qwen3-0.6B-Base/snapshots',self.hf/'models--Qwen--Qwen3-0.6B-Base/snapshots']:
   if p.is_dir():
    xs=sorted([x for x in p.iterdir() if x.is_dir()],key=lambda x:x.stat().st_mtime,reverse=True)
    if xs:return xs[0]
  return None
 def _resources(self):
  if self.resource_probe:return dict(self.resource_probe())
  out={'cpu_percent':0.0,'available_ram_mb':999999.0,'cuda_available':False,'cuda_free_mb':0.0}
  try:
   import psutil;out['cpu_percent']=float(psutil.cpu_percent(interval=.2));out['available_ram_mb']=round(psutil.virtual_memory().available/1048576,2)
  except Exception:pass
  if self.tpy.is_file():
   cp=subprocess.run([str(self.tpy),'-c','import json,torch; print(json.dumps({"cuda":bool(torch.cuda.is_available()),"free":(torch.cuda.mem_get_info()[0]/1048576 if torch.cuda.is_available() else 0)}))'],capture_output=True,text=True,timeout=30)
   if cp.returncode==0:
    try:j=json.loads((cp.stdout or '').strip().splitlines()[-1]);out['cuda_available']=bool(j.get('cuda'));out['cuda_free_mb']=float(j.get('free') or 0)
    except Exception:pass
  return out
 def _infer(self,tasks,adapters):
  if self.inference_runner:return dict(self.inference_runner(tasks,adapters))
  if not self.tpy.is_file():raise RuntimeError('training Python missing')
  compat=load_module(self.compat,f'nf_r25121_autolearn_{os.getpid()}_{id(self)}').StudentTorchAoCompatR25121(self.root)
  with tempfile.TemporaryDirectory(prefix='nf_r25131_inf_') as td:
   td=Path(td);inp=td/'tasks.json';out=td/'out.json';inp.write_text(json.dumps(tasks,ensure_ascii=False),encoding='utf-8')
   cmd=[str(self.tpy),str(self.worker),'--tasks',str(inp),'--out',str(out)]
   for name,path in adapters.items():cmd += ['--adapter',f'{name}={path}']
   env=dict(os.environ);env.update({'HF_HOME':str(self.hf),'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','TOKENIZERS_PARALLELISM':'false'})
   with compat.isolated():cp=subprocess.run(cmd,cwd=str(self.root),env=env,timeout=1200)
   if cp.returncode!=0 or not out.is_file():raise RuntimeError('semantic inference worker failed rc='+str(cp.returncode))
   return dict(load_json(out,{}) or {})
 def _score(self,tasks,rows):
  by={str(x.get('id')):x for x in rows if isinstance(x,dict)};v=self._vermod();out=[];p=n=d=0
  for t in tasks:
   r=by.get(t['id'],{});parse=bool(r.get('semantic_parse_ok'));val=r.get('value');unit=r.get('unit');num=bool(parse and isinstance(val,(int,float)) and math.isclose(float(val),float(t['value']),rel_tol=1e-6,abs_tol=1e-6));dim=False
   if parse and unit:
    try:dim=bool(v.dimensional_compatibility_local(str(unit),str(t['unit'])).compatible)
    except Exception:dim=False
   exact=bool(num and dim);p+=int(parse);n+=int(exact);d+=int(dim);out.append({'id':t['id'],'parse_ok':parse,'numeric_ok':num,'dimensional_ok':dim,'exact_ok':exact,'strict_parse_ok':bool(r.get('strict_parse_ok')),'output_sha256':r.get('output_sha256')})
  z=len(tasks);return {'rows':out,'parse_rate':round(p/z,4),'exact_rate':round(n/z,4),'dimension_rate':round(d/z,4),'exact_count':n,'total':z}
 def _teacher(self,t):
  if self.teacher_runner:return dict(self.teacher_runner(t))
  payload={'model':'qwen3.5:2b','prompt':t['prompt'],'stream':False,'think':False,'keep_alive':0,'options':{'temperature':0,'num_predict':64}}
  try:
   req=urllib.request.Request('http://127.0.0.1:11434/api/generate',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'},method='POST')
   with urllib.request.urlopen(req,timeout=180) as resp:o=json.loads(resp.read().decode('utf-8','replace'))
   raw=str(o.get('response') or '');m=re.search(r'VALUE\s*=\s*([-+]?\d+(?:[\.,]\d+)?)\s*;\s*UNIT\s*=\s*([^\r\n<]+)',raw,re.I);val=float(m.group(1).replace(',','.')) if m else None;unit=m.group(2).strip().strip(' .,:;') if m else None
   return {'available':True,'parse_ok':bool(m),'value':val,'unit':unit,'output_sha256':sha_text(raw)}
  except Exception as e:return {'available':False,'parse_ok':False,'error_sha256':sha_text(type(e).__name__+':'+str(e))}
 def _collect_corrections(self,tasks,score):
  v=self._vermod();corr=[]
  by={r['id']:r for r in score['rows']}
  for t in tasks:
   if by[t['id']]['exact_ok']:continue
   tr=self._teacher(t);teacher_exact=False
   if tr.get('parse_ok'):
    num=isinstance(tr.get('value'),(int,float)) and math.isclose(float(tr['value']),float(t['value']),rel_tol=1e-6,abs_tol=1e-6)
    try:dim=bool(v.dimensional_compatibility_local(str(tr.get('unit')),str(t['unit'])).compatible)
    except Exception:dim=False
    teacher_exact=bool(num and dim)
   corr.append({'task':t,'teacher_available':bool(tr.get('available')),'teacher_verified':teacher_exact,'teacher_output_sha256':tr.get('output_sha256'),'teacher_error_sha256':tr.get('error_sha256')})
  return corr
 def _build_dataset(self,round_no,corrections,extra_corrections=None):
  rows=read_jsonl(self.base_dataset);seen=set()
  clean=[]
  for row in rows:
   msgs=row.get('messages') or [];u=next((str(m.get('content') or '') for m in msgs if isinstance(m,dict) and m.get('role')=='user'),None)
   if not u:continue
   h=sha_text(re.sub(r'\s+',' ',u.strip()).casefold())
   if h in seen:continue
   seen.add(h);clean.append(row)
  allcorr=list(corrections)+(list(extra_corrections or []))
  for c in allcorr:
   t=c['task'];h=sha_text(re.sub(r'\s+',' ',t['prompt'].strip()).casefold())
   if h in seen:continue
   seen.add(h)
   answer=f"VALUE={fmt_num(t['value'])}; UNIT={t['unit']}"
   clean.append({'messages':[{'role':'system','content':'Mathematics and physics are the primary reasoning foundation. Return the requested verified SI value and unit.'},{'role':'user','content':t['prompt']},{'role':'assistant','content':answer}], 'metadata':{'source':'r25131_failure_autolearn','round':round_no,'strong_authority':'deterministic_math_physics','teacher_checked':True,'teacher_verified':bool(c.get('teacher_verified')),'prompt_sha256':h,'answer_sha256':sha_text(answer),'raw_teacher_output_persisted':False}})
  ds=self.dataset_dir/f'student_sft_verified_r25131_round{round_no}.jsonl'
  with ds.open('w',encoding='utf-8',newline='\n') as f:
   for r in clean:f.write(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n')
  info=load_json(self.dataset_info,{}) or {};name=f'novelfinder_verified_r25131_round{round_no}';info[name]={'file_name':str(ds),'formatting':'sharegpt','columns':{'messages':'messages'},'tags':{'role_tag':'role','content_tag':'content','user_tag':'user','assistant_tag':'assistant','system_tag':'system'}};atomic_json(self.dataset_info,info)
  return name,ds,len(clean)
 def _train(self,round_no,input_adapter,dataset_name):
  rs=self._resources()
  if float(rs.get('cpu_percent') or 0)>=85 or float(rs.get('available_ram_mb') or 0)<4096 or (rs.get('cuda_available') and float(rs.get('cuda_free_mb') or 0)<1800):return {'status':'DEFERRED_RESOURCE_PRESSURE','resource_state':rs,'adapter':None}
  snap=self._base_snapshot()
  if snap is None:return {'status':'BASE_WEIGHTS_MISSING','resource_state':rs,'adapter':None}
  runid=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f');out=self.root/f'data/training/checkpoints/student_alpha_r25131_round{round_no}_{runid}';profile=self.profile_dir/f'qwen3_06b_lora_r25131_round{round_no}_{runid}.yaml'
  text=f'''model_name_or_path: {str(snap).replace(chr(92),'/')}\nadapter_name_or_path: {str(input_adapter).replace(chr(92),'/')}\nstage: sft\ndo_train: true\nfinetuning_type: lora\nlora_target: all\ndataset: {dataset_name}\ndataset_dir: {str(self.dataset_dir).replace(chr(92),'/')}\ntemplate: qwen3\ncutoff_len: 512\nmax_samples: 100000\noverwrite_cache: false\npreprocessing_num_workers: 1\ndataloader_num_workers: 0\noutput_dir: {str(out).replace(chr(92),'/')}\nlogging_steps: 1\nsave_strategy: epoch\nplot_loss: true\noverwrite_output_dir: true\nper_device_train_batch_size: 1\ngradient_accumulation_steps: 2\nlearning_rate: 0.00003\nnum_train_epochs: 4.0\nlr_scheduler_type: cosine\nwarmup_steps: 1\nfp16: true\nbf16: false\ngradient_checkpointing: true\nreport_to: none\n''';profile.write_text(text,encoding='utf-8',newline='\n')
  cmd=[str(self.tpy),'-m','llamafactory.cli','train',str(profile)];env=dict(os.environ);env.update({'HF_HOME':str(self.hf),'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','TOKENIZERS_PARALLELISM':'false'})
  compat=load_module(self.compat,f'nf_r25121_train_{os.getpid()}_{round_no}_{id(self)}').StudentTorchAoCompatR25121(self.root)
  if self.training_runner is not None:rc=int(self.training_runner(cmd,env,out))
  else:
   with compat.isolated():rc,timed_out=_bounded_training_call(cmd,env=env,cwd=str(self.root))
  ok=rc==0 and (out/'adapter_config.json').is_file() and ((out/'adapter_model.safetensors').is_file() or (out/'adapter_model.bin').is_file())
  return {'status':'COMPLETED' if ok else 'FAILED','returncode':rc,'timed_out':timed_out,'resource_state':rs,'adapter':str(out) if ok else None,'profile':str(profile),'dataset':dataset_name}
 def _eligible(self,s,baseline):return bool(s['exact_rate']>=0.8 and s['parse_rate']>=0.9 and s['dimension_rate']>=0.9 and s['exact_rate']>=baseline['exact_rate'])
 def _append_event(self,result):
  prev='0'*64
  if self.events.exists():
   lines=[x for x in self.events.read_text(encoding='utf-8',errors='replace').splitlines() if x.strip()]
   if lines:
    try:prev=json.loads(lines[-1]).get('event_hash') or prev
    except Exception:pass
  core={'version':VERSION,'created_at':utcnow(),'status':result.get('status'),'promotion_eligible':bool(result.get('promotion_eligible')),'final_exact_rate':result.get('final_exact_rate'),'final_adapter_sha256':result.get('final_adapter_sha256'),'prev_event_hash':prev};core['event_hash']=sha_text(json.dumps(core,sort_keys=True,separators=(',',':')))
  with self.events.open('a',encoding='utf-8',newline='\n') as f:f.write(json.dumps(core,separators=(',',':'))+'\n')
 def run(self):
  # A is diagnostic and failure collection; it is never the promotion set.
  inf_a=self._infer(self.holdout_a,{'student':self.base_adapter});sc_a=self._score(self.holdout_a,(inf_a.get('results') or {}).get('student') or [])
  corr_a=self._collect_corrections(self.holdout_a,sc_a)
  name1,ds1,n1=self._build_dataset(1,corr_a);tr1=self._train(1,self.base_adapter,name1)
  result={'version':VERSION,'status':'PASS','created_at':utcnow(),'diagnostic_A':{k:v for k,v in sc_a.items() if k!='rows'},'corrections_A':len(corr_a),'teacher_verified_A':sum(1 for x in corr_a if x.get('teacher_verified')),'round1_training':tr1,'round2_training':None,'fresh_holdout':'B','baseline':None,'candidate':None,'promotion_eligible':False,'checkpoint_promoted':False,'automatic_checkpoint_promotion':False,'raw_outputs_persisted':False}
  if tr1['status']!='COMPLETED':
   result['status']=tr1['status'];atomic_json(self.latest,result);self._append_event(result);return result
  a1=Path(tr1['adapter']);inf_b=self._infer(HOLDOUT_B,{'baseline':self.base_adapter,'candidate':a1});base_b=self._score(HOLDOUT_B,(inf_b.get('results') or {}).get('baseline') or []);cand_b=self._score(HOLDOUT_B,(inf_b.get('results') or {}).get('candidate') or []);result['baseline']={k:v for k,v in base_b.items() if k!='rows'};result['candidate']={k:v for k,v in cand_b.items() if k!='rows'}
  if self._eligible(cand_b,base_b):
   result['promotion_eligible']=True;result['status']='ELIGIBLE_FOR_CONTROLLED_PROMOTION';result['final_adapter']=str(a1);result['final_exact_rate']=cand_b['exact_rate'];result['final_adapter_sha256']=sha_file(a1/'adapter_model.safetensors') if (a1/'adapter_model.safetensors').is_file() else sha_file(a1/'adapter_model.bin');atomic_json(self.latest,result);self._append_event(result);return result
  corr_b=self._collect_corrections(HOLDOUT_B,cand_b);name2,ds2,n2=self._build_dataset(2,corr_a,corr_b);tr2=self._train(2,a1,name2);result['round2_training']=tr2;result['fresh_holdout']='C';result['corrections_B']=len(corr_b);result['teacher_verified_B']=sum(1 for x in corr_b if x.get('teacher_verified'))
  if tr2['status']!='COMPLETED':result['status']=tr2['status'];atomic_json(self.latest,result);self._append_event(result);return result
  a2=Path(tr2['adapter']);inf_c=self._infer(HOLDOUT_C,{'baseline':a1,'candidate':a2});base_c=self._score(HOLDOUT_C,(inf_c.get('results') or {}).get('baseline') or []);cand_c=self._score(HOLDOUT_C,(inf_c.get('results') or {}).get('candidate') or []);result['baseline']={k:v for k,v in base_c.items() if k!='rows'};result['candidate']={k:v for k,v in cand_c.items() if k!='rows'};result['promotion_eligible']=self._eligible(cand_c,base_c);result['status']='ELIGIBLE_FOR_CONTROLLED_PROMOTION' if result['promotion_eligible'] else 'KEEP_SHADOW_NEEDS_MORE_LEARNING';result['final_adapter']=str(a2);result['final_exact_rate']=cand_c['exact_rate'];result['final_adapter_sha256']=sha_file(a2/'adapter_model.safetensors') if (a2/'adapter_model.safetensors').is_file() else sha_file(a2/'adapter_model.bin');atomic_json(self.latest,result);self._append_event(result);return result
 def status(self):
  o=load_json(self.latest,{}) or {};return {'version':VERSION,'status':o.get('status','NOT_RUN'),'latest_available':bool(o),'promotion_eligible':bool(o.get('promotion_eligible')),'final_exact_rate':o.get('final_exact_rate'),'final_adapter':o.get('final_adapter'),'checkpoint_promoted':False,'automatic_checkpoint_promotion':False}

def main(argv:Sequence[str]|None=None):
 p=argparse.ArgumentParser();p.add_argument('command',choices=['run','status']);p.add_argument('--root',default=str(DEFAULT_ROOT));a=p.parse_args(argv);s=AutoLearnR25131(a.root);o=s.run() if a.command=='run' else s.status();print(json.dumps(o,ensure_ascii=False,indent=2));return 0 if str(o.get('status')) not in {'FAILED','BASE_WEIGHTS_MISSING'} else 5
if __name__=='__main__':raise SystemExit(main())
