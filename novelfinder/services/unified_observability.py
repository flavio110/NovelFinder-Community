from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import collections, json, os, sys, threading, time, uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterator

VERSION="1.1-foundation-4-observability"
ROOT=Path(__file__).resolve().parents[2]
_LOCK=threading.RLock()

# Snapshot TTL cache — avoids a disk read on every emit call.
_SNAP_CACHE: "tuple[float, dict[str, Any]] | None" = None
_SNAP_LOCK = threading.Lock()

# Background file writer — emit() enqueues lines here; the daemon thread
# batches them every 250 ms so the hot path never blocks on disk I/O.
_EMIT_QUEUE: "collections.deque[tuple[Path, str]]" = collections.deque(maxlen=10000)
_WRITER_THREAD: threading.Thread | None = None
_WRITER_START_LOCK = threading.Lock()
_WRITER_FAILURES = 0  # 19/12: background write failures (first + every 100th logged)


def _note_writer_failure(exc: BaseException) -> None:
    global _WRITER_FAILURES
    _WRITER_FAILURES += 1
    if _WRITER_FAILURES == 1 or _WRITER_FAILURES % 100 == 0:
        try:
            sys.stderr.write(
                f"[observability_writer] failures={_WRITER_FAILURES} {type(exc).__name__}: {str(exc)[:200]}\n"
            )
            sys.stderr.flush()
        except Exception:
            pass

def _bg_emit_writer() -> None:
    _seen: set = set()
    while True:
        if _EMIT_QUEUE:
            by_path: "dict" = {}
            while True:
                try:
                    p, ln = _EMIT_QUEUE.popleft()
                    by_path.setdefault(p, []).append(ln)
                except IndexError:
                    break
            for p, lines in by_path.items():
                try:
                    if p.parent not in _seen:
                        p.parent.mkdir(parents=True, exist_ok=True)
                        _seen.add(p.parent)
                    with p.open("a", encoding="utf-8") as fh:
                        fh.writelines(lines)
                except Exception as exc:
                    _note_writer_failure(exc)
        time.sleep(0.25)

def _ensure_bg_writer() -> None:
    global _WRITER_THREAD
    thread = _WRITER_THREAD
    if thread is not None and thread.is_alive():
        return
    with _WRITER_START_LOCK:
        thread = _WRITER_THREAD
        if thread is not None and thread.is_alive():
            return
        thread = threading.Thread(target=_bg_emit_writer, daemon=True, name="obs-bg-writer")
        thread.start()
        _WRITER_THREAD = thread

@dataclass(frozen=True)
class TelemetryPolicy:
    enabled: bool=policy_site_value('legacy.novelfinder.services.unified_observability.enabled.L14', 'site_673ad82eaa95cd979cf90038')
    max_events: int=5000
    slow_operation_seconds: float=30.0
    write_every_events: int=1

def _root(root=None)->Path:
    return Path(root).resolve() if root else ROOT

def policy_path(root=None)->Path:
    return _root(root)/"data/settings/observability_policy.json"

_POLICY_CACHE: "tuple[float, TelemetryPolicy] | None" = None
def load_policy(root=None)->TelemetryPolicy:
    global _POLICY_CACHE
    if _POLICY_CACHE is not None and time.time() - _POLICY_CACHE[0] < 10.0:
        return _POLICY_CACHE[1]
    p=TelemetryPolicy(); path=policy_path(root)
    if not path.is_file():
        _POLICY_CACHE = (time.time(), p)
        return p
    try:
        raw=json.loads(path.read_text(encoding="utf-8"))
        base=asdict(p); base.update({k:v for k,v in raw.items() if k in base})
        result = TelemetryPolicy(**base)
    except Exception:
        result = p
    _POLICY_CACHE = (time.time(), result)
    return result

def event_path(root=None)->Path:
    return _root(root)/"diagnostics/observability/events.jsonl"

def summary_path(root=None)->Path:
    return _root(root)/"diagnostics/observability/summary.json"

def _safe_snapshot(root=None)->dict[str,Any]:
    global _SNAP_CACHE
    _now = time.monotonic()
    with _SNAP_LOCK:
        if _SNAP_CACHE is not None and _now - _SNAP_CACHE[0] < 2.0:
            return _SNAP_CACHE[1]
    try:
        from novelfinder.services.resource_budget_manager import snapshot
        s=dict(snapshot(root))
        result: dict[str,Any] = {
            "level":s.get("level"),
            "system_cpu_percent":s.get("system_cpu_percent"),
            "novelfinder_cpu_percent":s.get("novelfinder_cpu_percent"),
            "ram_available_mb":s.get("ram_available_mb"),
            "vram_free_mb":s.get("vram_free_mb"),
            "gpu":s.get("gpu") or {},
        }
    except Exception as exc:
        result = {"error":str(exc)[:300]}
    with _SNAP_LOCK:
        _SNAP_CACHE = (time.monotonic(), result)
    return result

def emit(kind:str,module:str,operation:str,root=None,**details:Any)->dict[str,Any]:
    p=load_policy(root)
    if not p.enabled:
        return {"id":uuid.uuid4().hex,"timestamp":time.time(),"kind":str(kind),"module":str(module),"operation":str(operation),"details":details,"resources":{}}
    event={
        "id":uuid.uuid4().hex,
        "timestamp":time.time(),
        "kind":str(kind),
        "module":str(module),
        "operation":str(operation),
        "details":details,
        "resources":_safe_snapshot(root),
    }
    line=json.dumps(event,ensure_ascii=False,separators=(",",":"))+"\n"
    _ensure_bg_writer()
    _EMIT_QUEUE.append((event_path(root), line))
    return event

@contextmanager
def observe(module:str,operation:str,root=None,**meta:Any)->Iterator[dict[str,Any]]:
    started=time.perf_counter()
    state={"module":module,"operation":operation,"started":time.time()}
    emit("start",module,operation,root,**meta)
    try:
        yield state
    except Exception as exc:
        elapsed=time.perf_counter()-started
        emit("error",module,operation,root,elapsed_seconds=elapsed,error_type=type(exc).__name__,error=str(exc)[:1000],**meta)
        raise
    else:
        elapsed=time.perf_counter()-started
        emit("finish",module,operation,root,elapsed_seconds=elapsed,**meta)

def read_events(root=None,limit:int=policy_site_value('legacy.novelfinder.services.unified_observability.read_events.limit.L89', 'site_5bb3f8f8b720a3b4e67ea70b'))->list[dict[str,Any]]:
    path=event_path(root)
    if not path.is_file(): return []
    rows=[]
    with path.open("r",encoding="utf-8",errors="replace") as fh:
        for line in fh:
            try: rows.append(json.loads(line))
            except Exception: continue
    return rows[-max(1,int(limit)):]

def build_summary(root=None)->dict[str,Any]:
    events=read_events(root,load_policy(root).max_events)
    agg={}
    active={}
    for e in events:
        key=f"{e.get('module')}::{e.get('operation')}"
        a=agg.setdefault(key,{"starts":0,"finishes":0,"errors":0,"elapsed_total":0.0,"elapsed_max":0.0})
        kind=e.get("kind")
        if kind=="start":
            a["starts"]+=1; active[e.get("id")]=e
        elif kind=="finish":
            a["finishes"]+=1
        elif kind=="error":
            a["errors"]+=1
        elapsed=float((e.get("details") or {}).get("elapsed_seconds") or 0)
        if elapsed:
            a["elapsed_total"]+=elapsed; a["elapsed_max"]=max(a["elapsed_max"],elapsed)
    for a in agg.values():
        completed=a["finishes"]+a["errors"]
        a["average_elapsed_seconds"]=round(a["elapsed_total"]/max(1,completed),3)
        a["error_rate"]=round(a["errors"]/max(1,completed),4)
        a["elapsed_max"]=round(a["elapsed_max"],3)
        a["elapsed_total"]=round(a["elapsed_total"],3)
    out={"version":VERSION,"timestamp":time.time(),"event_count":len(events),"operations":agg,"resources":_safe_snapshot(root)}
    path=summary_path(root); path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp"); tmp.write_text(json.dumps(out,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8")); os.replace(tmp,path)
    return out

def diagnostics(root=None)->dict[str,Any]:
    return build_summary(root)
