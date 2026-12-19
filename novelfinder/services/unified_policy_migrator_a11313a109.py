from __future__ import annotations
from pathlib import Path
import ast, json
from .unified_policy_census_a11313a109 import census_file

IMPORT_LINE='from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object\n'

def _line_starts(src:str):
    lines=src.splitlines(keepends=True); starts=[]; n=0
    for line in lines: starts.append(n); n+=len(line)
    return lines,starts

def _index(src:str,line:int,byte_col:int)->int:
    lines,starts=_line_starts(src); raw=lines[line-1].encode('utf-8'); char=len(raw[:byte_col].decode('utf-8')); return starts[line-1]+char

def _insert_import(src:str)->str:
    if IMPORT_LINE.strip() in src:return src
    tree=ast.parse(src); body=list(tree.body); line=0; i=0
    if body and isinstance(body[0],ast.Expr) and isinstance(getattr(body[0],'value',None),ast.Constant) and isinstance(body[0].value.value,str): line=getattr(body[0],'end_lineno',body[0].lineno); i=1
    while i<len(body) and isinstance(body[i],ast.ImportFrom) and body[i].module=='__future__': line=max(line,getattr(body[i],'end_lineno',body[i].lineno)); i+=1
    lines=src.splitlines(keepends=True); lines.insert(line,IMPORT_LINE); return ''.join(lines)

def migrate_file(path:Path,root:Path,entries:dict)->dict:
    src=path.read_text(encoding='utf-8-sig'); items=[x for x in census_file(path,root) if x.get('migratable')]
    if not items:return {'changed':False,'count':0}
    edits=[]
    for x in items:
        key='legacy.'+'.'.join(Path(x['path']).with_suffix('').parts)+'.'+x['label']+f".L{x['line']}"
        val=x['value']; typ='boolean' if type(val)is bool else 'integer' if type(val)is int else 'number' if type(val)is float else 'string' if isinstance(val,str) else 'array' if isinstance(val,list) else 'object'
        entries.setdefault(key,{'value':val,'type':typ,'unit':'bool' if typ=='boolean' else None,'enabled':True,'enforcement':'ENFORCE','description':f"Migrated from {x['path']}:{x['line']} {x['label']}",'source':f"{x['path']}:{x['line']}"})
        l1,c1,l2,c2=x['span']; a=_index(src,l1,c1); b=_index(src,l2,c2)
        call='policy_object' if isinstance(val,dict) else 'policy_value'
        edits.append((a,b,f'{call}({key!r})'))
    out=src
    for a,b,r in sorted(edits,reverse=True): out=out[:a]+r+out[b:]
    out=_insert_import(out); ast.parse(out,filename=str(path)); path.write_text(out,encoding='utf-8',newline='\n')
    return {'changed':True,'count':len(items)}
