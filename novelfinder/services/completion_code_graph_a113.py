from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import ast, hashlib, json
from dataclasses import dataclass, asdict
from pathlib import Path
VERSION="A1.13.12.10.13A.4.1.5-code-graph-foundation-1"
ALLOWED=()
BLOCKED=("data/","backups/","venv/",".venv/","sidecars/","tests/","releases/","dist/","build/","__pycache__/")
def authorized(rel):
 r=str(rel or "").replace(chr(92),"/").lstrip("./").casefold()
 return r.endswith(".py") and not r.startswith(BLOCKED) and (r=="app.py" or r.startswith(ALLOWED))
@dataclass
class Node:
 id:str; kind:str; name:str; file:str; line:int; end_line:int
class CodeGraph:
 def __init__(self,root):
  self.root=Path(root).resolve(); self.nodes=[]; self.edges=[]; self.by_name={}
 def _id(self,*v): return hashlib.sha1("|".join(map(str,v)).encode(), usedforsecurity=False).hexdigest()[:20]
 def build(self):
  files=([self.root/"app.py"] if (self.root/"app.py").is_file() else [])
  for pref in ALLOWED:
   p=self.root/pref.rstrip("/")
   if p.is_dir(): files += list(p.rglob("*.py"))
  for p in sorted(set(files)):
   rel=p.relative_to(self.root).as_posix()
   if not authorized(rel): continue
   try: tree=ast.parse(p.read_text(encoding="utf-8-sig",errors="replace"))
   except Exception: continue
   mid=self._id("module",rel); self.nodes.append(Node(mid,"module",rel,rel,1,1))
   for n in ast.walk(tree):
    if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
     kind="class" if isinstance(n,ast.ClassDef) else "function"; nid=self._id(kind,rel,n.name,n.lineno)
     self.nodes.append(Node(nid,kind,n.name,rel,n.lineno,getattr(n,"end_lineno",n.lineno)))
     self.by_name.setdefault(n.name,[]).append(nid); self.edges.append((mid,nid,"contains"))
    elif isinstance(n,(ast.Import,ast.ImportFrom)):
      for a in n.names:
       imported = a.name
       # Imports use dotted Python names while module nodes use relative paths.
       if imported == "novelfinder" or imported.startswith("novelfinder."):
        imported = imported.replace(".", "/") + ".py"
       self.edges.append((mid, imported, "imports"))
  return self
 def suspects(self,text,top_k=10):
  words={w.casefold() for w in str(text).replace(":"," ").replace("."," ").split() if len(w)>2}; out=[]
  for n in self.nodes:
   score=sum(w in (n.name+" "+n.file).casefold() for w in words)
   if score: out.append({"score":score,**asdict(n)})
  return sorted(out,key=lambda x:(-x["score"],x["file"],x["line"]))[:top_k]
 def resolve_traceback(self,text):
  hits=[]
  for line in str(text).splitlines():
   s=line.replace(chr(92),"/")
   if 'File "' not in s: continue
   path=s.split('File "',1)[1].split('"',1)[0]; low=path.casefold(); i=low.find("/novelfinder/")
   rel=path[i+1:] if i>=0 else ("app.py" if low.endswith("/app.py") else "")
   if rel and authorized(rel) and (self.root/rel).is_file() and rel not in hits: hits.append(rel)
  return hits
 def export(self,path):
  obj={"version":VERSION,"nodes":[asdict(n) for n in self.nodes],"edges":[{"source":a,"target":b,"type":t} for a,b,t in self.edges]}
  Path(path).parent.mkdir(parents=True,exist_ok=True); Path(path).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf-8"); return obj
