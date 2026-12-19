from __future__ import annotations
from pathlib import Path
import ast, hashlib, json, re
SEMANTIC_NAME=re.compile(r'(policy|allow|deny|enable|disable|automatic|auto_|budget|paid|runpod|provider|network|internet|download|upload|worker|retry|timeout|cooldown|threshold|limit|cap|cpu|gpu|ram|vram|temperature|adult|content|training|research|publish|publication|privacy|fallback|resource|concurr|parallel)',re.I)
CANDIDATE_NAME=re.compile(r'(policy|allow|deny|enable|disable|automatic|auto_|budget|paid|runpod|provider|network|internet|download|upload|worker|retry|timeout|cooldown|threshold|limit|cap|cpu|gpu|ram|vram|temperature|adult|content|training|research|publish|publication|privacy|fallback|resource|concurr|parallel|api[_-]?key|secret|password|credential|token|learned|ewma|bayes|posterior|reliability|history|score|confidence|heartbeat|pid|progress|queue|session|cache)',re.I)
SECRET=re.compile(r'(api[_-]?key|secret|password|credential|token)',re.I)
INVARIANT=re.compile(r'(checksum|sha256|hash|fenc|lease_epoch|idempot|conservation|invariant)',re.I)
LEARNED=re.compile(r'(learned|ewma|bayes|posterior|reliability|success_rate|history|score|confidence)',re.I)
RUNTIME=re.compile(r'(heartbeat|\bpid\b|progress|queue|runtime_state|current_state|session|cache_state)',re.I)
PHYSICAL=re.compile(r'(psutil|nvml|nvidia_smi|torch\.cuda|cuda\.mem|cpu_count|virtual_memory|memory_info|disk_usage|temperature|utilization|free_memory|mem_get_info)',re.I)
CAPABILITY=re.compile(r'(capabilit|available|supports|is_available|has_cuda|find_spec|shutil\.which|\.exists\()',re.I)
EXCLUDE={'backups','data','.git','__pycache__','site-packages','dist-packages','node_modules','runtimes','models','build','dist'}
POLICY_FUNCS={'policy_value','policy_object','policy_runtime_value','policy_site_value','policy_dynamic_value'}

def walk_safe(n):
    return () if n is None else ast.walk(n)

def contains_policy_call(n):
    return any(isinstance(x,ast.Call) and isinstance(x.func,ast.Name) and x.func.id in POLICY_FUNCS for x in walk_safe(n))

def expr_name(n):
    if n is None: return ''
    if isinstance(n,ast.Name): return n.id
    if isinstance(n,ast.Attribute):
        l=expr_name(n.value); return (l+'.' if l else '')+n.attr
    if isinstance(n,ast.Call): return expr_name(n.func)
    if isinstance(n,ast.Subscript): return expr_name(n.value)
    return ''

def preview(n):
    if n is None: return '<none>'
    try:return ast.unparse(n)[:500]
    except Exception:return type(n).__name__

def contains_dynamic_operator(n):
    return any(isinstance(x,(ast.BoolOp,ast.BinOp,ast.IfExp,ast.Compare)) or (isinstance(x,ast.Call) and expr_name(x.func).split('.')[-1] in {'min','max','clamp'}) for x in walk_safe(n))

def classify(label,node):
    if node is None:return 'FALSE_POSITIVE','no_runtime_value'
    text=(label+' '+preview(node)+' '+' '.join(expr_name(x) for x in walk_safe(node) if isinstance(x,(ast.Call,ast.Attribute,ast.Name)))).lower()
    if SECRET.search(text): return 'SECRET_REFERENCE','secret_or_credential'
    if INVARIANT.search(text): return 'INVARIANT','integrity_invariant'
    if PHYSICAL.search(text):
        if re.search(r'(min|max|limit|threshold|worker|retry|timeout|budget|allow|enable)',label,re.I) and contains_dynamic_operator(node): return 'DERIVED_POLICY','policy_intersects_physical_fact'
        return 'PHYSICAL_FACT','telemetry_or_hardware_fact'
    if LEARNED.search(text): return 'LEARNED_STATE','learned_or_statistical_state'
    if CAPABILITY.search(text) and not re.search(r'(allow|enable|limit|threshold|budget|retry|timeout|worker)',label,re.I): return 'CAPABILITY','capability_discovery'
    if RUNTIME.search(text) and not re.search(r'(limit|threshold|timeout|retry|worker|allow|enable)',label,re.I): return 'RUNTIME_STATE','runtime_observation'
    if SEMANTIC_NAME.search(label):
        if contains_dynamic_operator(node): return 'DERIVED_POLICY','computed_policy'
        return 'TRUE_POLICY','direct_configurable_decision'
    return 'FALSE_POSITIVE','semantic_name_not_policy'

def span(n):
    if n is None:return [0,0,0,0]
    return [int(getattr(n,'lineno',0) or 0),int(getattr(n,'col_offset',0) or 0),int(getattr(n,'end_lineno',0) or 0),int(getattr(n,'end_col_offset',0) or 0)]

def site_id(rel,label,kind,n):
    raw=json.dumps({'p':rel.as_posix(),'l':label,'k':kind,'s':span(n)},sort_keys=True,separators=(',',':'))
    return 'dyn_'+hashlib.sha256(raw.encode()).hexdigest()[:24]

def scan_source(src:str,rel:Path):
    tree=ast.parse(src,filename=str(rel));out=[]
    protected=set()
    for q in ast.walk(tree):
        if isinstance(q,ast.Call) and isinstance(q.func,ast.Name) and q.func.id in POLICY_FUNCS:
            protected.update(id(x) for x in ast.walk(q))
    def add(label,node,kind):
        if node is None:return
        cls,why=classify(label,node);out.append({'site_id':site_id(rel,label,kind,node),'path':rel.as_posix(),'label':label,'kind':kind,'class':cls,'reason':why,'line':getattr(node,'lineno',0),'span':span(node),'preview':preview(node),'routable':cls in {'TRUE_POLICY','DERIVED_POLICY'}})
    for n in ast.walk(tree):
        if id(n) in protected: continue
        if isinstance(n,(ast.Assign,ast.AnnAssign)):
            value=getattr(n,'value',None)
            if value is None:continue
            targets=n.targets if isinstance(n,ast.Assign) else [n.target]
            try:ast.literal_eval(value);literal=True
            except Exception:literal=False
            if literal or contains_policy_call(value):continue
            for t in targets:
                label=expr_name(t)
                if label and CANDIDATE_NAME.search(label):add(label,value,'DYNAMIC_ASSIGNMENT')
        elif isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)):
            pos=[*n.args.posonlyargs,*n.args.args];defs=list(n.args.defaults);start=len(pos)-len(defs)
            for a,d in zip(pos[start:],defs):
                if d is None:continue
                if CANDIDATE_NAME.search(a.arg):
                    try:ast.literal_eval(d);literal=True
                    except Exception:literal=False
                    if not literal and not contains_policy_call(d):add(f'{n.name}.{a.arg}',d,'DYNAMIC_FUNCTION_DEFAULT')
            for a,d in zip(n.args.kwonlyargs,n.args.kw_defaults):
                if d is not None and CANDIDATE_NAME.search(a.arg):
                    try:ast.literal_eval(d);literal=True
                    except Exception:literal=False
                    if not literal and not contains_policy_call(d):add(f'{n.name}.{a.arg}',d,'DYNAMIC_FUNCTION_DEFAULT')
        elif isinstance(n,ast.Compare):
            label=expr_name(n.left)
            if not label or not CANDIDATE_NAME.search(label):continue
            for c in n.comparators:
                if c is None:continue
                try:ast.literal_eval(c);literal=True
                except Exception:literal=False
                if not literal and not contains_policy_call(c):add(label,c,'DYNAMIC_COMPARE')
    seen=set();res=[]
    for x in out:
        if x['site_id'] not in seen:seen.add(x['site_id']);res.append(x)
    return res

def summarize(items):
    classes={}
    for x in items:classes[x['class']]=classes.get(x['class'],0)+1
    return {'total':len(items),'routable':sum(x['routable'] for x in items),'classes':classes}
