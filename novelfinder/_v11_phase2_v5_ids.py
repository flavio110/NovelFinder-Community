from __future__ import annotations
import json, os, tempfile, time
from pathlib import Path

_PROJECT_ROOT=Path(__file__).resolve().parents[1]
_LEGACY_ROOT="C:\\NovelFinder\\"

def _diagnostic_file(diagnostic_path):
    """Call sites pass an absolute path under the author's C:\\NovelFinder
    install; keep the part after that root and place it under this
    installation's own root, wherever it lives (and on any OS); NOVELFINDER_ROOT,
    when set, wins, as in the other services."""
    text=str(diagnostic_path)
    if text.casefold().startswith(_LEGACY_ROOT.casefold()):
        root=Path(os.environ.get("NOVELFINDER_ROOT") or _PROJECT_ROOT)
        return root.joinpath(*[part for part in text[len(_LEGACY_ROOT):].split("\\") if part])
    return Path(text)

ID_KEYS=("id","segment_id","segmentId","index","idx","number","segment")
NAME_HINTS=("blocking_reviews","blocking_review","blocking_issues","blockers","review_items","needs_review","unsafe","problems")

def _id_of(item):
    if isinstance(item, bool): return None
    if isinstance(item, int): return item
    if isinstance(item, str) and item.strip().isdigit(): return int(item.strip())
    if isinstance(item, dict):
        for k in ID_KEYS:
            v=item.get(k)
            if isinstance(v, int) and not isinstance(v,bool): return v
            if isinstance(v, str) and v.strip().isdigit(): return int(v.strip())
    for k in ID_KEYS:
        try: v=getattr(item,k)
        except Exception: continue
        if isinstance(v, int) and not isinstance(v,bool): return v
        if isinstance(v, str) and v.strip().isdigit(): return int(v.strip())
    return None

def _ids_from(value, count):
    if isinstance(value, dict):
        seq=list(value.values())
    elif isinstance(value, (list,tuple,set)):
        seq=list(value)
    else:
        return None
    if len(seq)!=count: return None
    ids=[]
    for x in seq:
        i=_id_of(x)
        if i is None: return None
        ids.append(i)
    if len(set(ids))!=count: return None
    return ids

def infer_blocking_ids(blocking_count, local_vars, diagnostic_path):
    try: count=int(blocking_count or 0)
    except Exception: return []
    if count<=0: return []
    candidates=[]
    for name,value in dict(local_vars or {}).items():
        try: ids=_ids_from(value,count)
        except Exception: ids=None
        if not ids: continue
        lname=str(name).lower()
        score=0
        if lname in NAME_HINTS: score+=100
        if "blocking" in lname: score+=80
        if "review" in lname: score+=50
        if "issue" in lname or "problem" in lname: score+=30
        if "warning" in lname: score-=100
        if "remaining" in lname: score-=80
        candidates.append({"name":str(name),"score":score,"ids":ids})
    candidates.sort(key=lambda x:(-x["score"],x["name"]))
    chosen=[]
    status="none"
    if candidates:
        best=candidates[0]["score"]
        top=[c for c in candidates if c["score"]==best]
        unique={tuple(c["ids"]) for c in top}
        if len(unique)==1:
            chosen=list(next(iter(unique))); status="resolved"
        else:
            status="ambiguous"
    try:
        p=_diagnostic_file(diagnostic_path); p.parent.mkdir(parents=True,exist_ok=True)
        payload={"timestamp":time.time(),"blocking_count":count,"status":status,"chosen_ids":chosen,"candidates":candidates}
        fd,tmp=tempfile.mkstemp(dir=str(p.parent),prefix=p.name+'.',suffix='.tmp'); os.close(fd)
        Path(tmp).write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8')
        os.replace(tmp,p)
    except Exception: pass
    return chosen
