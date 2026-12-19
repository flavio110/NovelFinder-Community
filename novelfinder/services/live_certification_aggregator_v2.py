from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
import json, time
from pathlib import Path
from typing import Any

VERSION = "1.2-optimization-21-live-certification-aggregator"

REPORTS = {
    "environment": "optimization12_environment_doctor.json",
    "network": "optimization13_network_download.json",
    "auth": "optimization14_credentials_auth.json",
    "ui": "optimization15_ui_diagnostics.json",
    "storage": "optimization16_storage_hygiene.json",
    "backup": "optimization17_backup_disaster_recovery.json",
    "recovery": "optimization18_chaos_recovery_validation.json",
    "benchmark": "optimization19_benchmark_capacity_slo.json",
    "certification": "optimization20_production_certification.json",
}

def read_json(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        return {"_ok": False, "_reason": "missing", "_path": str(p)}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data["_ok"] = True
            data["_path"] = str(p)
            return data
        return {"_ok": False, "_reason": "not_object", "_path": str(p)}
    except Exception as exc:
        return {"_ok": False, "_reason": "invalid_json", "_error": str(exc), "_path": str(p)}

def collect_reports(diagnostics_dir: str | Path) -> dict[str, Any]:
    root = Path(diagnostics_dir)
    reports = {}
    missing = []
    for name, filename in REPORTS.items():
        row = read_json(root / filename)
        reports[name] = row
        if not row.get("_ok"):
            missing.append(name)
    return {
        "version": VERSION,
        "diagnostics_dir": str(root),
        "reports": reports,
        "missing": missing,
        "complete": not missing,
    }

def _nested(data: dict[str, Any], *keys: str, default: Any=None) -> Any:
    cur: Any = data
    for key in keys:
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur

def gate_from_reports(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    r = bundle.get("reports") or {}
    env = r.get("environment") or {}
    auth = r.get("auth") or {}
    ui = r.get("ui") or {}
    storage = r.get("storage") or {}
    backup = r.get("backup") or {}
    recovery = r.get("recovery") or {}
    benchmark = r.get("benchmark") or {}
    network = policy_dynamic_value('dyn_305b6fef430a9d89b87f4c08', r.get("network") or {})

    env_ready = bool(_nested(env, "risk_gate", "ready", default=False))
    auth_ready = bool(_nested(auth, "required_gate", "ready", default=True))
    ui_ready = bool(_nested(ui, "health", "ready", default=False))
    storage_ready = bool(_nested(storage, "storage_guard", "ready", default=False))
    backup_ready = bool(_nested(backup, "verify_current", "ok", default=False))
    recovery_ready = bool(_nested(recovery, "release_gate", "ready", default=False))
    benchmark_ready = bool(_nested(benchmark, "gate", "passed", default=False))

    network_errors = policy_dynamic_value('dyn_7e37f30b61278175df1bd334', _nested(network, "health", "failed", default=0))
    network_ready = policy_dynamic_value('dyn_24285823f635409c944b64f9', int(network_errors or 0) == 0)

    return [
        {"name":"environment","passed":env_ready,"critical":True},
        {"name":"auth","passed":auth_ready,"critical":True},
        {"name":"ui","passed":ui_ready,"critical":False},
        {"name":"storage","passed":storage_ready,"critical":True},
        {"name":"backup","passed":backup_ready,"critical":True},
        {"name":"recovery","passed":recovery_ready,"critical":True},
        {"name":"benchmark","passed":benchmark_ready,"critical":True},
        {"name":"network","passed":network_ready,"critical":False},
    ]

def score_gates(gates: list[dict[str, Any]]) -> dict[str, Any]:
    total = sum(2 if x.get("critical") else 1 for x in gates)
    earned = sum((2 if x.get("critical") else 1) for x in gates if x.get("passed"))
    score = round(100 * earned / max(1, total), 1)
    critical_failed = [x["name"] for x in gates if x.get("critical") and not x.get("passed")]
    optional_failed = [x["name"] for x in gates if not x.get("critical") and not x.get("passed")]
    return {
        "score": score,
        "critical_failed": critical_failed,
        "optional_failed": optional_failed,
        "grade": "A" if score >= 95 else "B" if score >= 85 else "C" if score >= 75 else "D" if score >= 60 else "F",
    }

def live_certificate(bundle: dict[str, Any], *, min_score: float=90.0) -> dict[str, Any]:
    gates = gate_from_reports(bundle)
    score = score_gates(gates)
    blockers = list(score["critical_failed"])
    if bundle.get("missing"):
        blockers.append("missing_live_reports")
    if score["score"] < float(min_score):
        blockers.append("live_score_below_threshold")
    return {
        "version": VERSION,
        "generated_at": time.time(),
        "live": True,
        "score": score,
        "gates": gates,
        "missing_reports": list(bundle.get("missing") or []),
        "certified": not blockers,
        "blockers": sorted(set(blockers)),
        "action": "production_ready" if not blockers else "fix_and_rerun_live_certification",
    }

def action_plan(certificate: dict[str, Any]) -> list[dict[str, Any]]:
    actions = []
    mapping = {
        "environment": "run_environment_doctor_and_repair",
        "auth": "repair_credentials_or_permissions",
        "storage": "free_disk_or_change_output_location",
        "backup": "create_and_verify_backup",
        "recovery": "fix_failed_recovery_scenario",
        "benchmark": "fix_slo_or_capacity_regression",
        "ui": "fix_active_ui_errors",
        "network": "review_network_download_failures",
    }
    for name in certificate.get("score", {}).get("critical_failed", []):
        actions.append({"priority": 100, "gate": name, "action": mapping.get(name, "manual_review")})
    for name in certificate.get("score", {}).get("optional_failed", []):
        actions.append({"priority": 50, "gate": name, "action": mapping.get(name, "manual_review")})
    if "missing_live_reports" in certificate.get("blockers", []):
        actions.append({"priority": 90, "gate": "reports", "action": "run_missing_audits"})
    return sorted(actions, key=lambda x: x["priority"], reverse=True)

def stale_report_status(report: dict[str, Any], *, max_age_hours: float=24.0,
                        now: float | None=None) -> dict[str, Any]:
    ts = float(report.get("timestamp") or report.get("generated_at") or 0)
    if not ts:
        return {"known": False, "stale": True, "age_hours": None}
    age = max(0.0, (float(now or time.time()) - ts) / 3600.0)
    return {"known": True, "stale": age > float(max_age_hours), "age_hours": round(age, 2)}

def freshness_gate(bundle: dict[str, Any], *, max_age_hours: float=24.0) -> dict[str, Any]:
    stale = []
    unknown = []
    for name, report in (bundle.get("reports") or {}).items():
        if not report.get("_ok"):
            continue
        s = stale_report_status(report, max_age_hours=max_age_hours)
        if not s["known"]:
            unknown.append(name)
        elif s["stale"]:
            stale.append(name)
    return {
        "ready": not stale,
        "stale": stale,
        "unknown_age": unknown,
        "max_age_hours": float(max_age_hours),
    }

def save_report(path: str | Path, data: dict[str, Any]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    payload = dict(data)
    payload["version"] = VERSION
    payload["timestamp"] = time.time()
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(p)
    return p
