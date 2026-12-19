from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json, time
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.2-optimization-18-chaos-recovery-validation"

SCENARIOS = (
    "tts_empty_audio",
    "network_reset",
    "gpu_overheat",
    "disk_low",
    "render_interrupted",
    "checkpoint_corrupt",
    "auth_403",
    "source_removed",
)

def scenario(name: str, *, enabled: bool=False, destructive: bool=False,
             expected_action: str="", details: dict[str,Any]|None=None) -> dict[str,Any]:
    return {
        "name": str(name),
        "enabled": bool(enabled),
        "destructive": bool(destructive),
        "expected_action": str(expected_action),
        "details": dict(details or {}),
    }

def safe_scenario_catalog() -> list[dict[str,Any]]:
    return [
        scenario("tts_empty_audio", expected_action="retry_tts_fallback"),
        scenario("network_reset", expected_action="reconnect_clean_session"),
        scenario("gpu_overheat", expected_action="gpu_cooldown"),
        scenario("disk_low", expected_action="stop_before_render"),
        scenario("render_interrupted", expected_action="resume_render_checkpoint"),
        scenario("checkpoint_corrupt", expected_action="repair_checkpoint_metadata"),
        scenario("auth_403", expected_action="review_permissions_or_model_access"),
        scenario("source_removed", expected_action="stop_source_only"),
    ]

def injection_plan(name: str) -> dict[str,Any]:
    n=str(name)
    mappings={
        "tts_empty_audio":{"inject":{"message":"No audio was received","audio_bytes":0},"safe":True},
        "network_reset":{"inject":{"message":"ConnectionResetError [WinError 10054]"},"safe":True},
        "gpu_overheat":{"inject":{"gpu_temp_c":85,"gpu_percent":55},"safe":True},
        "disk_low":{"inject":{"free_gb":3,"required_gb":15},"safe":True},
        "render_interrupted":{"inject":{"completed_chunks":[0,1],"total_chunks":5},"safe":True},
        "checkpoint_corrupt":{"inject":{"checkpoint_json":"{invalid"},"safe":True},
        "auth_403":{"inject":{"message":"403 Forbidden GatedRepoError"},"safe":True},
        "source_removed":{"inject":{"message":"Video unavailable. removed by the uploader"},"safe":True},
    }
    row=mappings.get(n)
    return {"name":n,"known":bool(row),**(row or {"inject":{},"safe":False})}

def expected_recovery(name: str) -> dict[str,Any]:
    expected={x["name"]:x["expected_action"] for x in safe_scenario_catalog()}
    action=expected.get(str(name),"manual_review")
    return {"scenario":str(name),"expected_action":action}

def validate_outcome(*, name: str, observed_action: str) -> dict[str,Any]:
    exp=expected_recovery(name)["expected_action"]
    ok=str(observed_action)==str(exp)
    return {"scenario":str(name),"expected_action":exp,"observed_action":str(observed_action),
            "passed":ok}

def suite_summary(results: Iterable[dict[str,Any]]) -> dict[str,Any]:
    rows=[dict(x) for x in results]
    passed=sum(1 for x in rows if x.get("passed"))
    failed=[x for x in rows if not x.get("passed")]
    return {
        "version":VERSION,
        "total":len(rows),
        "passed":passed,
        "failed":len(failed),
        "failed_scenarios":[x.get("scenario") for x in failed],
        "ready":len(failed)==0,
    }

def release_gate(summary: dict[str,Any], *, minimum_pass_rate: float=1.0) -> dict[str,Any]:
    total=max(1,int(summary.get("total") or 0))
    passed=int(summary.get("passed") or 0)
    rate=passed/total
    ready=bool(rate>=float(minimum_pass_rate) and not summary.get("failed_scenarios"))
    return {"ready":ready,"pass_rate":round(rate,4),
            "action":"allow_release" if ready else "block_release_and_fix_recovery"}

def non_destructive_guard(plan: dict[str,Any]) -> dict[str,Any]:
    safe=bool(plan.get("safe"))
    return {
        "allowed":safe,
        "reason":"simulation_only" if safe else "unknown_or_destructive_scenario",
    }

def restore_validation_case(*, backup_verified: bool, restore_dry_run_ok: bool,
                            postcheck_ok: bool) -> dict[str,Any]:
    passed=bool(backup_verified and restore_dry_run_ok and postcheck_ok)
    return {
        "scenario":"restore_validation",
        "passed":passed,
        "expected_action":"restore_only_after_verified_backup_and_postcheck",
        "observed_action":"restore_only_after_verified_backup_and_postcheck" if passed else "block_restore",
    }

def report_template() -> dict[str,Any]:
    rows=[]
    for item in safe_scenario_catalog():
        rows.append({
            "scenario":item["name"],
            "plan":injection_plan(item["name"]),
            "expected":expected_recovery(item["name"]),
        })
    return {"version":VERSION,"generated_at":time.time(),"scenarios":rows}

def save_report(path: str | Path, data: dict[str,Any]) -> Path:
    p=Path(path)
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    payload=dict(data)
    payload["version"]=VERSION
    payload["timestamp"]=time.time()
    tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(p)
    return p
