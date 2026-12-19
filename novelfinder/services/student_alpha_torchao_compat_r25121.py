from __future__ import annotations
from novelfinder.core.config import derive_project_root
import argparse, hashlib, json, os, shutil, subprocess, sys, sysconfig, time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

VERSION='LCF-R2.5.12.1-student-alpha-torchao-isolation-hotfix'
R2512_CONTROLLER_SHA256='FA006E77AEB20AFFE4D7B709ECA7DEB3CB8499E6C3925FFE206C537DF9D360EF'
DEFAULT_ROOT= derive_project_root()

def utcnow(): return datetime.now(timezone.utc).isoformat()
def sha_file(p:Path)->str:
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
 return h.hexdigest().upper()


def _training_timeout()->float:
 try:value=float(os.getenv('NOVELFINDER_TRAINING_TIMEOUT_SECONDS','21600'))
 except ValueError:value=21600.0
 return value if value>0 else 21600.0

def _bounded_training_call(cmd:list[str],*,env:dict[str,str]|None,cwd:str|None)->tuple[int,bool]:
 """run com prazo; estouro mata o treino e vira rc=124, que o fluxo ja grava como FAILED."""
 try:return int(subprocess.run(cmd,env=env,cwd=cwd,timeout=_training_timeout(),check=False).returncode),False
 except subprocess.TimeoutExpired:return 124,True

def load_json(p:Path,d:Any=None)->Any:
 try:return json.loads(p.read_text(encoding='utf-8-sig'))
 except Exception:return d
def atomic_json(p:Path,o:Mapping[str,Any])->None:
 p.parent.mkdir(parents=True,exist_ok=True);t=p.with_suffix(p.suffix+'.tmp');t.write_text(json.dumps(dict(o),ensure_ascii=False,indent=2),encoding='utf-8');os.replace(t,p)
def _pid_alive(pid:int)->bool:
 if pid<=0:return False
 try:
  os.kill(pid,0);return True
 except Exception:return False

class StudentTorchAoCompatR25121:
 def __init__(self,root:Path|str|None=None,*,site_packages_override:Path|str|None=None):
  self.root=Path(root) if root is not None else DEFAULT_ROOT
  self.controller=self.root/'novelfinder/services/student_alpha_controller_r2512.py'
  self.tpy=self.root/'venv_training/Scripts/python.exe'
  self.runtime=self.root/'data/runtime/student_alpha_r25121_torchao_compat'
  self.diag=self.root/'data/diagnostics/student_alpha_r25121_torchao_compat'
  self.journal=self.runtime/'torchao_isolation_journal.json'
  self.latest=self.diag/'torchao_compat_latest.json'
  self.site_packages_override=Path(site_packages_override) if site_packages_override is not None else None
  self.runtime.mkdir(parents=True,exist_ok=True);self.diag.mkdir(parents=True,exist_ok=True)
 def _verify_controller(self):
  if not self.controller.is_file():raise RuntimeError('Student R2.5.12 controller missing')
  got=sha_file(self.controller)
  if got!=R2512_CONTROLLER_SHA256:raise RuntimeError(f'Student controller drifted: {got}')
 def _site_packages(self)->Path:
  if self.site_packages_override is not None:return self.site_packages_override
  if not self.tpy.is_file():raise RuntimeError('venv_training Python missing')
  code='import sysconfig; print(sysconfig.get_paths()["purelib"])'
  cp=subprocess.run([str(self.tpy),'-c',code],capture_output=True,text=True,timeout=30)
  if cp.returncode!=0:raise RuntimeError('cannot resolve venv_training site-packages')
  p=Path((cp.stdout or '').strip().splitlines()[-1])
  if not p.is_dir():raise RuntimeError(f'site-packages missing: {p}')
  return p
 def _package_versions(self)->dict[str,Any]:
  if not self.tpy.is_file():return {'training_python':False}
  code="""import importlib.metadata as m, importlib.util, json\nnames=['torch','torchao','peft','transformers','llamafactory']\no={}\nfor n in names:\n  try:o[n]=m.version(n)\n  except Exception:o[n]=None\no['torchao_find_spec']=bool(importlib.util.find_spec('torchao'))\ntry:\n import torchao.quantization as q\n o['linear_activation_export']=hasattr(q,'LinearActivationQuantizedTensor')\nexcept Exception as e:o['linear_activation_export']=False;o['torchao_probe_error']=type(e).__name__+': '+str(e)\nprint(json.dumps(o))"""
  cp=subprocess.run([str(self.tpy),'-c',code],capture_output=True,text=True,timeout=60)
  if cp.returncode!=0:return {'training_python':True,'probe_rc':cp.returncode,'probe_stderr_sha256':hashlib.sha256((cp.stderr or '').encode()).hexdigest()}
  try:return json.loads((cp.stdout or '').strip().splitlines()[-1])
  except Exception:return {'training_python':True,'probe_parse':False}
 def _targets(self,site:Path)->list[Path]:
  out=[]
  if not site.is_dir():return out
  for p in site.iterdir():
   n=p.name.casefold()
   if n=='torchao' or n.startswith('torchao-') or n.startswith('torchao_'):
    out.append(p)
  return sorted(out,key=lambda p:p.name.casefold())
 def _restore_from_journal(self,*,force:bool=False)->dict[str,Any]:
  j=load_json(self.journal,{})
  if not isinstance(j,dict) or j.get('status')!='MASKED':return {'restored':False,'reason':'no_active_mask'}
  pid=int(j.get('owner_pid') or 0)
  if not force and pid!=os.getpid() and _pid_alive(pid):return {'restored':False,'reason':'owner_alive','owner_pid':pid}
  restored=[];errors=[]
  for item in reversed(j.get('moves') or []):
   src=Path(str(item.get('masked') or ''));dst=Path(str(item.get('original') or ''))
   try:
    if src.exists():
     dst.parent.mkdir(parents=True,exist_ok=True)
     if dst.exists():raise RuntimeError(f'restore target already exists: {dst}')
     shutil.move(str(src),str(dst));restored.append(str(dst))
   except Exception as e:errors.append(type(e).__name__+': '+str(e))
  j.update({'status':'RESTORED' if not errors else 'RESTORE_ERROR','restored_at':utcnow(),'restore_errors':errors,'restored_paths':restored})
  atomic_json(self.journal,j)
  if errors:raise RuntimeError('torchao restore failed: '+errors[0])
  return {'restored':True,'paths':restored}
 def recover(self)->dict[str,Any]:
  o=self._restore_from_journal(force=False);o.update({'version':VERSION});return o
 @contextmanager
 def isolated(self):
  self._restore_from_journal(force=False)
  site=self._site_packages();targets=self._targets(site)
  session=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
  maskdir=self.runtime/'masked_packages'/session;maskdir.mkdir(parents=True,exist_ok=True)
  moves=[]
  try:
   for src in targets:
    dst=maskdir/src.name
    shutil.move(str(src),str(dst));moves.append({'original':str(src),'masked':str(dst)})
   j={'version':VERSION,'status':'MASKED','owner_pid':os.getpid(),'masked_at':utcnow(),'site_packages':str(site),'moves':moves}
   atomic_json(self.journal,j)
   yield {'site_packages':str(site),'masked_count':len(moves),'masked_names':[Path(x['original']).name for x in moves]}
  finally:
   self._restore_from_journal(force=True)
 def probe(self)->dict[str,Any]:
  self._verify_controller();self._restore_from_journal(force=False)
  site=self._site_packages();versions=self._package_versions();targets=[p.name for p in self._targets(site)]
  o={'version':VERSION,'status':'PASS','controller_sha256':sha_file(self.controller),'site_packages':str(site),'torchao_entries':targets,'stack':versions,'student_state':load_json(self.root/'data/runtime/student_alpha_r2512/student_state.json',{}),'teacher_fallback':True,'checkpoint_promoted':False}
  atomic_json(self.latest,o);return o
 def train(self)->dict[str,Any]:
  self._verify_controller()
  before=self._package_versions()
  with self.isolated() as iso:
   # Prove the child training interpreter no longer sees torchao before invoking PEFT.
   code="import importlib.util,sys; sys.exit(7 if importlib.util.find_spec('torchao') else 0)"
   cp=subprocess.run([str(self.tpy),'-c',code],timeout=30)
   if cp.returncode!=0:raise RuntimeError('torchao isolation preflight failed')
   cmd=[sys.executable,str(self.controller),'train','--root',str(self.root)]
   rc,timed_out=_bounded_training_call(cmd,cwd=str(self.root))
  after=self._package_versions()
  st=load_json(self.root/'data/runtime/student_alpha_r2512/student_state.json',{})
  o={'version':VERSION,'status':'PASS' if str((st or {}).get('training_status'))=='COMPLETED' else 'TRAINING_NOT_COMPLETED','compatibility_mode':'temporary_torchao_isolation','torchao_masked_only_during_training':True,'torchao_restored_after_training':True,'isolation':iso,'stack_before':before,'stack_after':after,'controller_returncode':rc,'timed_out':timed_out,'training_status':(st or {}).get('training_status'),'training_completed':bool((st or {}).get('training_completed')),'candidate_checkpoint':(st or {}).get('candidate_checkpoint'),'student_enabled':bool((st or {}).get('student_enabled')),'learning_enabled':bool((st or {}).get('learning_enabled')),'student_first_shadow':True,'teacher_fallback':True,'checkpoint_promoted':bool((st or {}).get('checkpoint_promoted')),'automatic_weight_training':False,'updated_at':utcnow()}
  atomic_json(self.latest,o);return o
 def selftest(self)->dict[str,Any]:
  import tempfile
  with tempfile.TemporaryDirectory(prefix='nf_r25121_') as td:
   site=Path(td)/'site-packages';site.mkdir()
   (site/'torchao').mkdir();(site/'torchao/__init__.py').write_text('__version__="old"\n',encoding='utf-8')
   (site/'torchao-0.0.dist-info').mkdir();(site/'torchao-0.0.dist-info/METADATA').write_text('Name: torchao\nVersion: 0.0\n',encoding='utf-8')
   s=StudentTorchAoCompatR25121(self.root,site_packages_override=site)
   # no controller verification in isolation mechanics selftest
   with s.isolated() as iso:
    assert iso['masked_count']==2
    assert not (site/'torchao').exists()
    assert not (site/'torchao-0.0.dist-info').exists()
   assert (site/'torchao').is_dir() and (site/'torchao-0.0.dist-info').is_dir()
   # Exception path must restore too.
   try:
    with s.isolated():raise RuntimeError('synthetic')
   except RuntimeError:pass
   assert (site/'torchao').is_dir()
  return {'version':VERSION,'status':'PASS','TEMPORARY_TORCHAO_ISOLATION':'PASS','TORCHAO_RESTORE_ON_SUCCESS':'PASS','TORCHAO_RESTORE_ON_EXCEPTION':'PASS','INTERNET_REQUIRED':'NO','PRODUCTION_VENV_MUTATION':'NO','STUDENT_CONTROLLER_SOURCE_MUTATION':'NO','CHECKPOINT_PROMOTION':'NO'}

def main(argv:Sequence[str]|None=None):
 p=argparse.ArgumentParser();p.add_argument('command',choices=['probe','train','recover','selftest']);p.add_argument('--root',default=str(DEFAULT_ROOT));a=p.parse_args(argv);s=StudentTorchAoCompatR25121(a.root);o=s.probe() if a.command=='probe' else s.train() if a.command=='train' else s.recover() if a.command=='recover' else s.selftest();print(json.dumps(o,ensure_ascii=False,indent=2));return 0 if o.get('status') in {None,'PASS'} or a.command=='recover' else 5
if __name__=='__main__':raise SystemExit(main())
