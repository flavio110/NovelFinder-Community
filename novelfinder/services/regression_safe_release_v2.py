from __future__ import annotations
import hashlib, importlib, json, time
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.2-optimization-10-regression-safe-release"

CORE_MODULES = (
    "novelfinder.services.resource_budget_manager",
    "novelfinder.services.unified_observability",
    "novelfinder.services.quality_gate_engine",
    "novelfinder.services.translation_dubbing_engine_v2",
    "novelfinder.services.audio_engine_v2",
    "novelfinder.services.video_engine_v2",
    "novelfinder.services.pipeline_recovery_v2",
    "novelfinder.services.autonomous_supervisor_v2",
    "novelfinder.services.publication_monetization_engine_v2",
    "novelfinder.services.multiplatform_ingest_v2",
    "novelfinder.services.connector_health_router_v2",
    "novelfinder.services.unified_control_plane_v2",
)

OPTIMIZATION_MODULES = (
    "novelfinder.services.performance_optimizer_v2",
    "novelfinder.services.dubbing_tts_optimizer_v2",
    "novelfinder.services.multilingual_optimizer_v2",
    "novelfinder.services.audio_render_optimizer_v2",
    "novelfinder.services.video_analysis_optimizer_v2",
    "novelfinder.services.character_voice_memory_optimizer_v2",
    "novelfinder.services.research_reference_approval_optimizer_v2",
    "novelfinder.services.publication_monetization_growth_optimizer_v2",
    "novelfinder.services.operations_dashboard_autopilot_v2",
)

def import_matrix(modules: Iterable[str] | None=None) -> dict[str, Any]:
    rows=[]
    for name in list(modules or CORE_MODULES + OPTIMIZATION_MODULES):
        try:
            mod=importlib.import_module(name)
            rows.append({"module":name,"ok":True,"version":str(getattr(mod,"VERSION",""))})
        except Exception as exc:
            rows.append({"module":name,"ok":False,"error":f"{type(exc).__name__}: {exc}"})
    return {"ok":all(x["ok"] for x in rows),"rows":rows,"failed":[x["module"] for x in rows if not x["ok"]]}

def file_hash(path: str|Path) -> str:
    p=Path(path)
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else ""

def manifest_audit(root: str|Path, manifest_name: str="CODE_MANIFEST_V09114_R32.json") -> dict[str, Any]:
    root=Path(root)
    path=root/manifest_name
    if not path.is_file():
        return {"ok":False,"error":"manifest_missing","checked":0,"missing":[],"changed":[]}
    try:
        data=json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"ok":False,"error":f"manifest_invalid: {exc}","checked":0,"missing":[],"changed":[]}
    missing=[];changed=[];checked=0
    for rel,expected in (data.get("files") or {}).items():
        p=root/rel
        if not p.is_file():
            missing.append(rel);continue
        checked+=1
        if file_hash(p).casefold()!=str(expected).casefold():
            changed.append(rel)
    return {"ok":not missing and not changed,"checked":checked,"missing":missing,"changed":changed,
            "release":data.get("release"),"version":data.get("version")}

def compatibility_gate(*, import_report: dict[str,Any], manifest_report: dict[str,Any],
                       required_files: Iterable[str]|None=None, root: str|Path=".") -> dict[str,Any]:
    blockers=[]
    warnings=[]
    if not import_report.get("ok"): blockers.append("module_import_regression")
    if not manifest_report.get("ok"): blockers.append("manifest_integrity_regression")
    root=Path(root)
    missing_required=[]
    for rel in required_files or ():
        if not (root/rel).is_file():
            missing_required.append(rel)
    if missing_required:
        blockers.append("required_files_missing")
    if len(import_report.get("rows") or [])<10:
        warnings.append("small_import_matrix")
    return {"ready":not blockers,"blockers":blockers,"warnings":warnings,
            "missing_required":missing_required}

def smoke_case(name: str, passed: bool, details: str="", critical: bool=True) -> dict[str,Any]:
    return {"name":str(name),"passed":bool(passed),"details":str(details)[:1000],"critical":bool(critical)}

def smoke_summary(cases: Iterable[dict[str,Any]]) -> dict[str,Any]:
    rows=[dict(x) for x in cases]
    critical_failed=[x for x in rows if x.get("critical") and not x.get("passed")]
    optional_failed=[x for x in rows if not x.get("critical") and not x.get("passed")]
    return {"total":len(rows),"passed":sum(1 for x in rows if x.get("passed")),
            "critical_failed":[x.get("name") for x in critical_failed],
            "optional_failed":[x.get("name") for x in optional_failed],
            "ready":not critical_failed}

def regression_score(*, import_ok: bool, manifest_ok: bool, smoke_ready: bool,
                     changed_core_files: int=0, failed_tests: int=0) -> dict[str,Any]:
    score=100
    if not import_ok: score-=35
    if not manifest_ok: score-=35
    if not smoke_ready: score-=25
    score-=min(20,max(0,int(changed_core_files))*2)
    score-=min(30,max(0,int(failed_tests))*5)
    score=max(0,score)
    return {"score":score,"grade":"A" if score>=95 else "B" if score>=85 else "C" if score>=70 else "D" if score>=50 else "F"}

def rollback_plan(*, backup_dir: str|Path, changed_files: Iterable[str],
                  manifest_ok_before: bool, manifest_ok_after: bool) -> dict[str,Any]:
    backup=Path(backup_dir)
    files=list(changed_files)
    can=bool(backup.is_dir() and manifest_ok_before and not manifest_ok_after)
    return {"rollback_recommended":can,"backup_dir":str(backup),
            "files":files,"action":"restore_changed_files_then_manifest" if can else "hold_for_review"}

def release_decision(*, gate: dict[str,Any], smoke: dict[str,Any], score: dict[str,Any]) -> dict[str,Any]:
    blockers=list(gate.get("blockers") or [])
    if not smoke.get("ready"):
        blockers.append("critical_smoke_failure")
    if int(score.get("score") or 0)<85:
        blockers.append("regression_score_below_85")
    return {"release":not blockers,"blockers":sorted(set(blockers)),
            "action":"release" if not blockers else "rollback_or_fix"}

def save_report(path: str|Path, data: dict[str,Any]) -> Path:
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(p)
    return p
