from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json, math, statistics, time
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.2-optimization-19-benchmark-capacity-slo"

def percentile(values: Iterable[float], p: float) -> float:
    vals=sorted(float(x) for x in values)
    if not vals:
        return 0.0
    p=max(0.0,min(100.0,float(p)))
    if len(vals)==1:
        return vals[0]
    k=(len(vals)-1)*(p/100.0)
    f=math.floor(k);c=math.ceil(k)
    if f==c:
        return vals[int(k)]
    return vals[f]*(c-k)+vals[c]*(k-f)

def metric_summary(values: Iterable[float]) -> dict[str,Any]:
    vals=[float(x) for x in values]
    if not vals:
        return {"count":0,"min":0,"max":0,"avg":0,"p50":0,"p95":0}
    return {
        "count":len(vals),
        "min":round(min(vals),3),
        "max":round(max(vals),3),
        "avg":round(sum(vals)/len(vals),3),
        "p50":round(percentile(vals,50),3),
        "p95":round(percentile(vals,95),3),
    }

def stage_benchmark(*, stage: str, durations_s: Iterable[float],
                    units: Iterable[int] | None=None,
                    cpu_samples: Iterable[float] | None=None,
                    gpu_samples: Iterable[float] | None=None,
                    ram_samples: Iterable[float] | None=None,
                    vram_samples: Iterable[float] | None=None) -> dict[str,Any]:
    ds=[float(x) for x in durations_s]
    us=[int(x) for x in (units or [])]
    total_units=sum(us)
    total_time=sum(ds)
    throughput=(total_units/total_time) if total_time>0 and total_units>0 else 0.0
    return {
        "version":VERSION,
        "stage":str(stage),
        "duration":metric_summary(ds),
        "throughput_units_per_s":round(throughput,6),
        "cpu":metric_summary(cpu_samples or []),
        "gpu":metric_summary(gpu_samples or []),
        "ram":metric_summary(ram_samples or []),
        "vram":metric_summary(vram_samples or []),
    }

def slo_check(*, observed_p95_s: float, target_p95_s: float,
              error_rate: float=0.0, max_error_rate: float=0.02) -> dict[str,Any]:
    latency_ok=float(observed_p95_s)<=float(target_p95_s)
    error_ok=float(error_rate)<=float(max_error_rate)
    return {
        "passed":bool(latency_ok and error_ok),
        "latency_ok":latency_ok,
        "error_rate_ok":error_ok,
        "observed_p95_s":round(float(observed_p95_s),3),
        "target_p95_s":round(float(target_p95_s),3),
        "error_rate":round(float(error_rate),4),
        "max_error_rate":round(float(max_error_rate),4),
    }

def capacity_plan(*, avg_cpu_percent: float, avg_gpu_percent: float,
                  avg_ram_percent: float, avg_vram_percent: float,
                  queue_size: int, current_workers: int,
                  max_workers: int=1) -> dict[str,Any]:
    cpu=policy_dynamic_value('dyn_5ed296f06374c59f14c1bfb8', float(avg_cpu_percent));gpu=policy_dynamic_value('dyn_f6d7259ff9c7ae0663aaa6e5', float(avg_gpu_percent))
    ram=policy_dynamic_value('dyn_5263ccc4d45d5ac30c6d10ee', float(avg_ram_percent));vram=policy_dynamic_value('dyn_193ce953433b6f7110888677', float(avg_vram_percent))
    queue=max(0,int(queue_size));cur=max(1,int(current_workers));mx=max(1,int(max_workers))
    if cpu>=80 or ram>=88 or vram>=92:
        workers=1
        action="reduce_capacity"
    elif queue>=10 and cpu<=55 and ram<=70 and (gpu<=0 or gpu==0):
        workers=policy_dynamic_value('dyn_f77ce28d43ffa3aaa7579334', min(mx,cur+1))
        action="increase_one_worker"
    elif cpu>=65 or ram>=80 or vram>=85:
        workers=policy_dynamic_value('dyn_58b806a4692c202f417d55ee', max(1,min(cur,2)))
        action="hold_or_reduce"
    else:
        workers=policy_dynamic_value('dyn_5d993cd4e7b9a05984e25a73', cur)
        action="hold"
    return {
        "workers":workers,
        "action":action,
        "queue_size":queue,
        "headroom":{
            "cpu":round(max(0,100-cpu),1),
            "gpu":round(max(0,100-gpu),1),
            "ram":round(max(0,100-ram),1),
            "vram":round(max(0,100-vram),1),
        }
    }

def eta_from_history(*, remaining_units: int, recent_durations_s: Iterable[float],
                     recent_units: Iterable[int]) -> dict[str,Any]:
    d=[float(x) for x in recent_durations_s]
    u=[int(x) for x in recent_units]
    total_u=sum(u);total_t=sum(d)
    if total_u<=0 or total_t<=0:
        return {"eta_seconds":None,"rate_units_per_s":0.0}
    rate=total_u/total_t
    eta=max(0,int(remaining_units))/rate
    return {"eta_seconds":round(eta,1),"rate_units_per_s":round(rate,6)}

def cost_estimate(*, cpu_hours: float=0.0, gpu_hours: float=0.0,
                  api_cost_brl: float=0, cpu_rate_brl_h: float=0.0,
                  gpu_rate_brl_h: float=0.0) -> dict[str,Any]:
    cpu=policy_dynamic_value('dyn_19206809a154ec75c33a4968', max(0.0,float(cpu_hours))*max(0.0,float(cpu_rate_brl_h)))
    gpu=policy_dynamic_value('dyn_26ccb9e416178332223438db', max(0.0,float(gpu_hours))*max(0.0,float(gpu_rate_brl_h)))
    api=max(0.0,float(api_cost_brl))
    total=cpu+gpu+api
    return {
        "cpu_brl":round(cpu,2),
        "gpu_brl":round(gpu,2),
        "api_brl":round(api,2),
        "total_brl":round(total,2),
    }

def regression_compare(*, baseline: dict[str,Any], current: dict[str,Any],
                       max_slowdown_percent: float=10.0) -> dict[str,Any]:
    base=float(((baseline.get("duration") or {}).get("p95") or 0))
    cur=float(((current.get("duration") or {}).get("p95") or 0))
    if base<=0:
        return {"regression":False,"slowdown_percent":0.0,"reason":"no_baseline"}
    slowdown=((cur-base)/base)*100.0
    return {
        "regression":slowdown>float(max_slowdown_percent),
        "slowdown_percent":round(slowdown,2),
        "threshold_percent":float(max_slowdown_percent),
    }

def benchmark_gate(stages: Iterable[dict[str,Any]], slos: dict[str,dict[str,float]]) -> dict[str,Any]:
    rows=[]
    for st in stages:
        name=str(st.get("stage") or "")
        slo=slos.get(name)
        if not slo:
            continue
        p95=float(((st.get("duration") or {}).get("p95") or 0))
        rows.append({
            "stage":name,
            **slo_check(observed_p95_s=p95,target_p95_s=slo.get("target_p95_s",p95),
                        error_rate=slo.get("error_rate",0),max_error_rate=slo.get("max_error_rate",.02))
        })
    failed=[x["stage"] for x in rows if not x["passed"]]
    return {"passed":not failed,"checks":rows,"failed_stages":failed}

def save_report(path: str|Path, data: dict[str,Any]) -> Path:
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    payload=dict(data);payload["version"]=VERSION;payload["timestamp"]=time.time()
    tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(p)
    return p
