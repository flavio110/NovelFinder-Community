from __future__ import annotations
import json, os, statistics, time
from pathlib import Path
from typing import Any, Callable

VERSION="1.1-foundation-4-benchmark"
ROOT=Path(__file__).resolve().parents[2]

def _root(root=None)->Path:
    return Path(root).resolve() if root else ROOT

def benchmark_call(name:str,fn:Callable[[],Any],iterations:int=3)->dict[str,Any]:
    times=[]; failures=[]
    for _ in range(max(1,int(iterations))):
        t=time.perf_counter()
        try: fn()
        except Exception as exc: failures.append({"type":type(exc).__name__,"message":str(exc)[:500]})
        finally: times.append(time.perf_counter()-t)
    return {
        "name":name,"iterations":len(times),"failures":len(failures),
        "min_seconds":round(min(times),6),"max_seconds":round(max(times),6),
        "mean_seconds":round(statistics.mean(times),6),
        "median_seconds":round(statistics.median(times),6),
        "failure_examples":failures[:3],
    }

def run_official(root=None)->dict[str,Any]:
    r=_root(root)
    from novelfinder.services.resource_budget_manager import diagnostics as resource_diag
    from novelfinder.services.global_worker_policy import effective_workers
    from novelfinder.services.unified_observability import build_summary
    cases=[]
    cases.append(benchmark_call("resource_budget",lambda:resource_diag(r),3))
    cases.append(benchmark_call("worker_policy",lambda:[effective_workers(12,kind=k) for k in ("cpu","network","gpu","ffmpeg")],3))
    cases.append(benchmark_call("observability_summary",lambda:build_summary(r),3))
    result={
        "version":VERSION,"timestamp":time.time(),"cases":cases,
        "resource_budget":resource_diag(r),
        "effective_workers":{k:effective_workers(12,kind=k) for k in ("cpu","translation","network","gpu","ffmpeg")},
    }
    out=r/"diagnostics/benchmark/foundation4_benchmark.json"; out.parent.mkdir(parents=True,exist_ok=True)
    tmp=out.with_suffix(".tmp"); tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8")); os.replace(tmp,out)
    return result

def main()->int:
    result=run_official(ROOT)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    print("Benchmark:",ROOT/"diagnostics/benchmark/foundation4_benchmark.json")
    return 0

if __name__=="__main__": raise SystemExit(main())
