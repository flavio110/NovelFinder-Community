from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import json, time
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.2-optimization-15-ui-state-diagnostics-hygiene"

def widget_policy(*, key: str, has_default: bool, session_has_value: bool) -> dict[str, Any]:
    conflict = bool(has_default and session_has_value)
    return {
        "key": str(key),
        "conflict": conflict,
        "action": "session_state_only" if conflict else "keep_current",
        "reason": "default_and_session_state_conflict" if conflict else "",
    }

def initialize_session(state: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    out = dict(state)
    created = []
    preserved = []
    for key, value in defaults.items():
        if key in out:
            preserved.append(key)
        else:
            out[key] = value
            created.append(key)
    return {"state": out, "created": created, "preserved": preserved}

def safe_widget_value(state: dict[str, Any], key: str, fallback: Any) -> Any:
    return state[key] if key in state else fallback

def event_age_seconds(timestamp: float, now: float | None=None) -> float:
    current = float(now or time.time())
    return max(0.0, current - float(timestamp))

def classify_diagnostic_event(event: dict[str, Any], *, current_run_id: str="",
                              now: float | None=None, stale_after_seconds: float=600) -> dict[str, Any]:
    ts = float(event.get("timestamp_epoch") or event.get("timestamp") or 0)
    run_id = str(event.get("run_id") or "")
    age = event_age_seconds(ts, now) if ts else None
    same_run = bool(current_run_id and run_id == current_run_id)
    stale = bool(age is not None and age > float(stale_after_seconds))
    historical = bool((current_run_id and not same_run) or stale)
    severity = "historical" if historical else str(event.get("severity") or "active")
    return {
        **dict(event),
        "same_run": same_run,
        "age_seconds": round(age, 1) if age is not None else None,
        "historical": historical,
        "display_severity": severity,
    }

def split_events(events: Iterable[dict[str, Any]], *, current_run_id: str="",
                 now: float | None=None, stale_after_seconds: float=600) -> dict[str, Any]:
    active = []
    historical = []
    for event in events:
        row = classify_diagnostic_event(
            event,
            current_run_id=current_run_id,
            now=now,
            stale_after_seconds=stale_after_seconds,
        )
        (historical if row["historical"] else active).append(row)
    return {"active": active, "historical": historical,
            "active_count": len(active), "historical_count": len(historical)}

def should_show_stall_warning(*, last_progress_epoch: float, current_run_id: str,
                              event_run_id: str, stage: str,
                              now: float | None=None) -> dict[str, Any]:
    current = float(now or time.time())
    age = max(0.0, current - float(last_progress_epoch))
    limits = {'analysis': 600, 'audio_mix': 900, 'download': 300, 'render': 900, 'translation': 600, 'tts': 900, 'ui': 180}
    limit = policy_dynamic_value('dyn_aeb33deaa36b24f50bdf4724', limits.get(str(stage).casefold(), 300))
    same_run = bool(current_run_id and current_run_id == event_run_id)
    show = bool(same_run and age > limit)
    return {
        "show": show,
        "same_run": same_run,
        "age_seconds": round(age, 1),
        "limit_seconds": limit,
        "reason": "current_run_stalled" if show else ("old_run_event" if not same_run else "within_limit"),
    }

def connection_reset_policy(message: str) -> dict[str, Any]:
    text = str(message or "").casefold()
    if "10054" in text or "connectionreseterror" in text or "navegador reiniciou uma conexão" in text:
        return {"fatal": False, "action": "suppress_if_server_alive", "class": "browser_connection_reset"}
    return {"fatal": True, "action": "show_error", "class": "other"}

def ui_health(*, widget_conflicts: int=0, active_errors: int=0,
              historical_errors: int=0, server_alive: bool=True) -> dict[str, Any]:
    blockers = []
    warnings = []
    if not server_alive:
        blockers.append("server_not_alive")
    if active_errors > 0:
        blockers.append("active_runtime_errors")
    if widget_conflicts > 0:
        warnings.append("widget_state_conflicts")
    if historical_errors > 0:
        warnings.append("historical_errors_present")
    return {
        "ready": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "historical_only": bool(historical_errors and not active_errors),
    }

def diagnostic_banner(summary: dict[str, Any]) -> dict[str, Any]:
    if summary.get("active_count", 0) > 0:
        return {"level": "error", "message": "Há erros ativos nesta execução."}
    if summary.get("historical_count", 0) > 0:
        return {"level": "info", "message": "Os eventos encontrados pertencem a execuções anteriores."}
    return {"level": "ok", "message": "Nenhum erro ativo detectado."}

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
