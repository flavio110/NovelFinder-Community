from __future__ import annotations
from pathlib import Path
import ast, math, re

SEMANTIC_NAME=re.compile(r'(policy|allow|deny|enable|disable|automatic|auto_|budget|paid|runpod|provider|network|internet|download|upload|worker|retry|timeout|cooldown|threshold|limit|cap|cpu|gpu|ram|vram|temperature|adult|content|training|research|publish|publication|privacy|fallback|resource|concurr|parallel)',re.I)
EXCLUDE_PARTS={'venv','.venv','backups','diagnostics','logs','__pycache__','.git','site-packages','node_modules','data','models','runtimes'}
_UNSET=object()


def _literal(node):
    try: return ast.literal_eval(node)
    except Exception: return _UNSET


def _canonical_json_value(value, depth=0):
    if depth>64: return False,None,'MAX_NESTING_EXCEEDED'
    if value is None or type(value) is bool or type(value) is int or isinstance(value,str): return True,value,''
    if type(value) is float:
        if not math.isfinite(value): return False,None,'NONFINITE_FLOAT'
        return True,value,''
    if isinstance(value,(list,tuple)):
        out=[]
        for i,v in enumerate(value):
            ok,nv,why=_canonical_json_value(v,depth+1)
            if not ok: return False,None,f'INDEX_{i}:{why}'
            out.append(nv)
        return True,out,''
    if isinstance(value,dict):
        out={}
        for k,v in value.items():
            if type(k) is not str: return False,None,f'NONSTRING_DICT_KEY:{type(k).__name__}'
            ok,nv,why=_canonical_json_value(v,depth+1)
            if not ok: return False,None,f'KEY_{k}:{why}'
            out[k]=nv
        return True,out,''
    return False,None,f'UNSUPPORTED_LITERAL_TYPE:{type(value).__name__}'


def _safe_preview(value)->str:
    try:
        s=repr(value)
    except Exception:
        s=f'<{type(value).__name__}>'
    return s[:500]


def _key(rel:Path,label:str,line:int)->str:
    base='.'.join(rel.with_suffix('').parts)
    return f'legacy.{base}.{label}.L{line}'


def _expr_name(node:ast.AST|None)->str:
    if isinstance(node,ast.Name): return node.id
    if isinstance(node,ast.Attribute):
        left=_expr_name(node.value); return (left+'.' if left else '')+node.attr
    if isinstance(node,ast.Subscript): return _expr_name(node.value)
    return ''


def _line(node:ast.AST|None,fallback:int=0)->int:
    try: return int(getattr(node,'lineno',fallback) or fallback)
    except Exception: return fallback


def _span(node:ast.AST|None):
    if node is None:return None
    try:
        l1=_line(node,0); c1=int(getattr(node,'col_offset',0) or 0)
        l2=int(getattr(node,'end_lineno',l1) or l1); c2=int(getattr(node,'end_col_offset',c1) or c1)
        return [l1,c1,l2,c2]
    except Exception:return None


def _record_error(found,rel,node,operation,exc):
    found.append({'path':str(rel),'kind':'ANALYSIS_ERROR','label':'','line':_line(node,0),'node_type':type(node).__name__ if node is not None else 'None','operation':operation,'error':f'{type(exc).__name__}:{exc}','migratable':False,'reason':'scanner_analysis_error'})


def _record_policy_value(found,rel,*,kind_literal,kind_dynamic,kind_none,label,node,value_node):
    lit=_literal(value_node); line=_line(value_node,_line(node,0))
    base={'path':str(rel),'label':label,'line':line,'node_type':type(value_node).__name__,'migratable':False}
    if lit is _UNSET:
        found.append({**base,'kind':kind_dynamic,'reason':'non_literal_policy_candidate'}); return
    if lit is None:
        found.append({**base,'kind':kind_none,'value':None,'reason':'none_requires_semantic_review'}); return
    ok,canonical,why=_canonical_json_value(lit)
    if not ok:
        found.append({**base,'kind':'NONJSON_LITERAL','reason':why,'literal_type':type(lit).__name__,'value_preview':_safe_preview(lit)}); return
    found.append({**base,'kind':kind_literal,'value':canonical,'migratable':True,'span':_span(value_node),'original_literal_type':type(lit).__name__})


def _scan_function_defaults(found,rel,n):
    positional=[*getattr(n.args,'posonlyargs',[]),*getattr(n.args,'args',[])]
    defaults=list(getattr(n.args,'defaults',[]) or [])
    if len(defaults)>len(positional):
        found.append({'path':str(rel),'kind':'ANALYSIS_ERROR','label':n.name,'line':_line(n,0),'node_type':type(n).__name__,'operation':'function_positional_defaults','error':f'DEFAULT_ARITY_MISMATCH:{len(defaults)}>{len(positional)}','migratable':False,'reason':'scanner_analysis_error'})
    else:
        start=len(positional)-len(defaults)
        for arg,d in zip(positional[start:],defaults):
            name=getattr(arg,'arg','')
            if name and SEMANTIC_NAME.search(name): _record_policy_value(found,rel,kind_literal='FUNCTION_DEFAULT',kind_dynamic='DYNAMIC_FUNCTION_DEFAULT',kind_none='NONE_FUNCTION_DEFAULT',label=f'{n.name}.{name}',node=n,value_node=d)
    kw_args=list(getattr(n.args,'kwonlyargs',[]) or []); kw_defs=list(getattr(n.args,'kw_defaults',[]) or [])
    if len(kw_defs)!=len(kw_args):
        found.append({'path':str(rel),'kind':'ANALYSIS_ERROR','label':n.name,'line':_line(n,0),'node_type':type(n).__name__,'operation':'function_kwonly_defaults','error':f'KWDEFAULT_ARITY_MISMATCH:{len(kw_defs)}!={len(kw_args)}','migratable':False,'reason':'scanner_analysis_error'})
    for arg,d in zip(kw_args,kw_defs):
        name=getattr(arg,'arg','')
        if not name or not SEMANTIC_NAME.search(name):continue
        label=f'{n.name}.{name}'
        if d is None: found.append({'path':str(rel),'kind':'REQUIRED_FUNCTION_PARAMETER','label':label,'line':_line(arg,_line(n,0)),'node_type':'arg','migratable':False,'reason':'no_default_value'})
        else:_record_policy_value(found,rel,kind_literal='FUNCTION_DEFAULT',kind_dynamic='DYNAMIC_FUNCTION_DEFAULT',kind_none='NONE_FUNCTION_DEFAULT',label=label,node=n,value_node=d)


def census_file(path:Path,root:Path)->list[dict]:
    try:rel=path.relative_to(root)
    except Exception:rel=Path(path.name)
    if any(p in EXCLUDE_PARTS for p in rel.parts):return []
    if path.name.startswith('unified_policy_'):return []
    try:
        src=path.read_text(encoding='utf-8-sig'); tree=ast.parse(src,filename=str(path))
    except Exception as e:return [{'path':str(rel),'kind':'PARSE_ERROR','line':0,'node_type':'Module','operation':'parse','error':f'{type(e).__name__}:{e}','migratable':False}]
    found=[]
    for n in ast.walk(tree):
        try:
            if isinstance(n,(ast.Assign,ast.AnnAssign)):
                targets=list(n.targets) if isinstance(n,ast.Assign) else [n.target]; value=n.value
                if value is None:continue
                for t in targets:
                    name=_expr_name(t)
                    if name and SEMANTIC_NAME.search(name):_record_policy_value(found,rel,kind_literal='ASSIGNMENT',kind_dynamic='DYNAMIC_ASSIGNMENT',kind_none='NONE_ASSIGNMENT',label=name,node=n,value_node=value)
            elif isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)):_scan_function_defaults(found,rel,n)
            elif isinstance(n,ast.Compare):
                subject=_expr_name(getattr(n,'left',None))
                if not subject or not SEMANTIC_NAME.search(subject):continue
                for c in list(getattr(n,'comparators',[]) or []):
                    lit=_literal(c); base={'path':str(rel),'label':subject,'line':_line(c,_line(n,0)),'node_type':type(c).__name__,'migratable':False}
                    if lit is _UNSET: found.append({**base,'kind':'DYNAMIC_COMPARE','reason':'non_literal_policy_candidate'}); continue
                    ok,canonical,why=_canonical_json_value(lit)
                    if not ok: found.append({**base,'kind':'NONJSON_COMPARE','reason':why,'literal_type':type(lit).__name__,'value_preview':_safe_preview(lit)}); continue
                    if type(canonical) in (int,float,str,bool): found.append({**base,'kind':'COMPARE_LITERAL','value':canonical,'migratable':True,'span':_span(c),'original_literal_type':type(lit).__name__})
                    else: found.append({**base,'kind':'COMPLEX_COMPARE_LITERAL','reason':'comparison_container_requires_semantic_review','value_preview':_safe_preview(canonical)})
        except Exception as exc:_record_error(found,rel,n,'scan_node',exc)
    out=[];seen=set()
    for x in found:
        span=x.get('span'); sig=(x['path'],'span',tuple(span)) if span else (x['path'],'semantic',x.get('kind'),x.get('label'),x.get('line'),x.get('node_type'),x.get('operation'),x.get('reason'))
        if sig not in seen:seen.add(sig);out.append(x)
    return out


def census(root:Path)->list[dict]:
    items=[]
    try:paths=list(root.rglob('*.py'))
    except Exception as exc:return [{'path':str(root),'kind':'ANALYSIS_ERROR','line':0,'node_type':'Filesystem','operation':'rglob','error':f'{type(exc).__name__}:{exc}','migratable':False,'reason':'scanner_analysis_error'}]
    for p in paths:
        try:items.extend(census_file(p,root))
        except Exception as exc:
            try:rel=str(p.relative_to(root))
            except Exception:rel=str(p)
            items.append({'path':rel,'kind':'ANALYSIS_ERROR','line':0,'node_type':'File','operation':'census_file','error':f'{type(exc).__name__}:{exc}','migratable':False,'reason':'scanner_analysis_error'})
    for x in items:
        if x.get('migratable'):x['policy_key']=_key(Path(x['path']),x.get('label','value'),x.get('line',0))
    return items


def summarize(items:list[dict])->dict:
    return {'total':len(items),'migratable':sum(bool(x.get('migratable')) for x in items),'unresolved':sum(not bool(x.get('migratable')) for x in items),'parse_errors':sum(x.get('kind')=='PARSE_ERROR' for x in items),'analysis_errors':sum(x.get('kind')=='ANALYSIS_ERROR' for x in items),'nonliteral':sum(x.get('kind','').startswith(('DYNAMIC_','NONE_','REQUIRED_','NONJSON_','COMPLEX_')) for x in items)}
