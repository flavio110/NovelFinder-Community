from __future__ import annotations
import importlib, json, time
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.2-optimization-20-production-certification"

REQUIRED_OPTIMIZERS = (
    "novelfinder.services.performance_optimizer_v2",
    "novelfinder.services.dubbing_tts_optimizer_v2",
    "novelfinder.services.multilingual_optimizer_v2",
    "novelfinder.services.audio_render_optimizer_v2",
    "novelfinder.services.video_analysis_optimizer_v2",
    "novelfinder.services.character_voice_memory_optimizer_v2",
    "novelfinder.services.research_reference_approval_optimizer_v2",
    "novelfinder.services.publication_monetization_growth_optimizer_v2",
    "novelfinder.services.operations_dashboard_autopilot_v2",
    "novelfinder.services.regression_safe_release_v2",
    "novelfinder.services.installer_health_self_repair_v2",
    "novelfinder.services.dependency_environment_doctor_v2",
    "novelfinder.services.network_download_resilience_v2",
    "novelfinder.services.credentials_auth_health_optimizer_v2",
    "novelfinder.services.ui_state_diagnostics_hygiene_v2",
    "novelfinder.services.project_lifecycle_storage_hygiene_v2",
    "novelfinder.services.backup_disaster_recovery_v2",
    "novelfinder.services.chaos_recovery_validation_v2",
    "novelfinder.services.benchmark_capacity_slo_v2",
)

def optimizer_import_check() -> dict[str, Any]:
    rows=[]
    for name in REQUIRED_OPTIMIZERS:
        try:
            mod=importlib.import_module(name)
            rows.append({"module":name,"ok":True,"version":str(getattr(mod,"VERSION",""))})
        except Exception as exc:
            rows.append({"module":name,"ok":False,"error":f"{type(exc).__name__}: {exc}"})
    return {"ok":all(x["ok"] for x in rows),"rows":rows,
            "failed":[x["module"] for x in rows if not x["ok"]]}

def gate(name: str, passed: bool, *, critical: bool=True,
         details: dict[str,Any]|None=None) -> dict[str,Any]:
    return {"name":str(name),"passed":bool(passed),"critical":bool(critical),
            "details":dict(details or {})}

def certification_score(gates: Iterable[dict[str,Any]]) -> dict[str,Any]:
    rows=[dict(x) for x in gates]
    if not rows:
        return {"score":0,"grade":"F","critical_failed":[],"optional_failed":[]}
    total_weight=sum(2 if x.get("critical") else 1 for x in rows)
    earned=sum((2 if x.get("critical") else 1) for x in rows if x.get("passed"))
    score=round(100*earned/max(1,total_weight),1)
    critical_failed=[x["name"] for x in rows if x.get("critical") and not x.get("passed")]
    optional_failed=[x["name"] for x in rows if not x.get("critical") and not x.get("passed")]
    grade="A" if score>=95 else "B" if score>=85 else "C" if score>=75 else "D" if score>=60 else "F"
    return {"score":score,"grade":grade,"critical_failed":critical_failed,"optional_failed":optional_failed}

def production_decision(gates: Iterable[dict[str,Any]], *, min_score: float=90.0) -> dict[str,Any]:
    rows=[dict(x) for x in gates]
    score=certification_score(rows)
    blockers=list(score["critical_failed"])
    if score["score"] < float(min_score):
        blockers.append("certification_score_below_threshold")
    return {"certified":not blockers,"score":score,"blockers":sorted(set(blockers)),
            "action":"production_ready" if not blockers else "fix_before_production"}

def golden_pipeline_contract() -> list[dict[str,Any]]:
    return [
        {"stage":"ingest","must_preserve":["source_reference","rights_confirmation","checkpoint"]},
        {"stage":"analysis","must_preserve":["cache","checkpoint","quality"]},
        {"stage":"translation","must_preserve":["language","cache","quality_gate","resume"]},
        {"stage":"tts","must_preserve":["speaker_identity","voice_memory","audio_validation","fallback_limit"]},
        {"stage":"audio_mix","must_preserve":["timeline","chunk_checkpoint","duration_guard"]},
        {"stage":"render","must_preserve":["resource_guard","checkpoint","disk_guard","encoder_guard"]},
        {"stage":"research","must_preserve":["source_url","confidence","human_approval"]},
        {"stage":"publish","must_preserve":["rights","credentials","duplicate_guard","quality","human_approval"]},
        {"stage":"recovery","must_preserve":["backup","manifest","rollback","postcheck"]},
    ]

def contract_check(observed: dict[str,Iterable[str]]) -> dict[str,Any]:
    failures=[]
    rows=[]
    for stage in golden_pipeline_contract():
        name=stage["stage"]
        required=set(stage["must_preserve"])
        got=set(observed.get(name) or [])
        missing=sorted(required-got)
        rows.append({"stage":name,"passed":not missing,"missing":missing})
        if missing:
            failures.append(name)
    return {"passed":not failures,"rows":rows,"failed_stages":failures}

def acceptance_matrix(*, imports_ok: bool, manifest_ok: bool, environment_ok: bool,
                      resource_guard_ok: bool, recovery_ok: bool, backup_ok: bool,
                      benchmark_ok: bool, ui_ok: bool, auth_ok: bool,
                      quality_ok: bool, publication_ok: bool) -> list[dict[str,Any]]:
    return [
        gate("optimizer_imports",imports_ok,critical=True),
        gate("manifest_integrity",manifest_ok,critical=True),
        gate("environment",environment_ok,critical=True),
        gate("resource_guard",resource_guard_ok,critical=True),
        gate("recovery_suite",recovery_ok,critical=True),
        gate("backup_restore",backup_ok,critical=True),
        gate("benchmark_slo",benchmark_ok,critical=True),
        gate("ui_diagnostics",ui_ok,critical=False),
        gate("credentials_auth",auth_ok,critical=True),
        gate("quality_gates",quality_ok,critical=True),
        gate("publication_gate",publication_ok,critical=True),
    ]

def readiness_certificate(*, release: str, gates: list[dict[str,Any]],
                          contract: dict[str,Any]) -> dict[str,Any]:
    decision=production_decision(gates)
    if not contract.get("passed"):
        decision["certified"]=False
        decision["blockers"]=sorted(set(decision.get("blockers",[])+["golden_pipeline_contract_failed"]))
        decision["action"]="fix_before_production"
    return {
        "version":VERSION,
        "release":str(release),
        "generated_at":time.time(),
        "decision":decision,
        "contract":contract,
        "gates":gates,
    }

def save_certificate(path: str|Path, data: dict[str,Any]) -> Path:
    p=Path(path)
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(p)
    return p
