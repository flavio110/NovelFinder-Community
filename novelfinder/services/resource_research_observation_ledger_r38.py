from __future__ import annotations
from novelfinder.core.config import derive_project_root

from collections import Counter
from datetime import datetime, timezone
from functools import wraps
from hashlib import sha256
from pathlib import Path
from typing import Any
import json
import os

VERSION = "3.8"
ROOT = derive_project_root()
STATE_PATH = ROOT / "data" / "settings" / "resource_research_observation_r38.json"
LEDGER_PATH = ROOT / "data" / "learning" / "resource_research_observation_ledger_r38.json"
LAST_EVENT_PATH = ROOT / "data" / "diagnostics" / "resource_research_observation_r38_last_event.json"
LAST_REPORT_PATH = ROOT / "data" / "diagnostics" / "resource_research_observation_r38_last_report.json"
R37_STATE = ROOT / "data" / "settings" / "resource_research_strategy_r37.json"
R37_LEARNING = ROOT / "data" / "learning" / "resource_research_strategy_learning_r37.json"
R371_AUDIT = ROOT / "data" / "diagnostics" / "resource_research_strategy_seed_audit_r371.json"
MAX_EVENTS = 5000
MAX_STRATEGY_LABELS = 24
MIN_STRATEGY_SAMPLES = 3


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _state_enabled() -> bool:
    state = _read_json(STATE_PATH)
    return state.get("version") == VERSION and bool(state.get("enabled"))


def _as_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return round(float(value), 6)
    except Exception:
        return None


def _score_gain(record: dict[str, Any]) -> float:
    direct = _as_float(record.get("score_gain"))
    if direct is not None:
        return direct
    before = _as_float(record.get("score_before"))
    after = _as_float(record.get("score_after"))
    if before is None or after is None:
        return 0.0
    return round(after - before, 6)


def _gain_class(gain: float, sufficient: bool) -> str:
    if sufficient:
        return "quality_sufficient"
    if gain > 0:
        return "positive"
    if gain < 0:
        return "negative"
    return "flat"


def _query_text(item: Any) -> str:
    if isinstance(item, dict):
        value = item.get("query")
    else:
        value = item
    return " ".join(str(value or "").split()).strip()


def _planner_class(value: Any) -> str:
    text = " ".join(str(value or "").split()).strip().casefold()
    if "r37_learned_priority" in text:
        return "r37_learned_priority"
    if "r36_evidence_feedback" in text:
        return "r36_evidence_feedback"
    if "r35_local_reasoning" in text or "r35" in text and "reason" in text:
        return "r35_local_reasoning"
    if "determin" in text or "fallback" in text or "rule" in text or "heuristic" in text:
        return "deterministic"
    if not text:
        return "unknown"
    return "other"


def _strategy_profile(record: dict[str, Any]) -> dict[str, int]:
    queries = record.get("queries")
    if not isinstance(queries, list):
        return {}
    try:
        from novelfinder.services.resource_research_strategy_learning_r37 import _strategy_labels
    except Exception:
        return {}
    counter: Counter[str] = Counter()
    for item in queries[:40]:
        try:
            labels = _strategy_labels(item)
        except Exception:
            labels = []
        for label in labels:
            clean = str(label or "").strip()
            if clean and clean != "unsafe_or_invalid":
                counter[clean[:100]] += 1
    return dict(sorted(counter.items())[:MAX_STRATEGY_LABELS])


def _profile_id(profile: dict[str, int]) -> str:
    raw = json.dumps(profile, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:24]


def _scope_hash(agent: Any) -> str:
    parts: list[str] = []
    for name in ("project_id", "video_id", "workspace", "workspace_path", "run_id"):
        try:
            value = getattr(agent, name, None)
        except Exception:
            value = None
        text = " ".join(str(value or "").split()).strip()
        if text:
            parts.append(name + "=" + text[:1000])
    if not parts:
        return "unknown"
    return sha256("|".join(parts).encode("utf-8", errors="replace")).hexdigest()[:24]


def _safe_r36(record: dict[str, Any]) -> dict[str, Any]:
    meta = record.get("r36_evidence_reasoning")
    if not isinstance(meta, dict):
        return {
            "present": False,
            "assessment": None,
            "recommended_action": None,
            "conflict_count": 0,
            "missing_evidence_count": 0,
            "next_query_count": 0,
        }
    assessment = str(meta.get("assessment") or "").strip().casefold()
    if assessment not in {"sufficient", "insufficient", "conflicted", "uncertain"}:
        assessment = "uncertain"
    action = str(meta.get("recommended_action") or "").strip().casefold()
    if action not in {"continue", "stop", "review", "uncertain"}:
        action = "uncertain"
    return {
        "present": bool(meta.get("used", True)),
        "assessment": assessment,
        "confidence": _as_float(meta.get("confidence")),
        "recommended_action": action,
        "conflict_count": len(meta.get("conflicts") or []) if isinstance(meta.get("conflicts"), list) else 0,
        "missing_evidence_count": len(meta.get("missing_evidence") or []) if isinstance(meta.get("missing_evidence"), list) else 0,
        "next_query_count": int(meta.get("next_query_count") or 0),
    }


def build_event(agent: Any, record: dict[str, Any], *, r37_sync_result: str = "unknown") -> dict[str, Any]:
    queries = record.get("queries")
    query_count = len(queries) if isinstance(queries, list) else 0
    profile = _strategy_profile(record)
    gain = _score_gain(record)
    sufficient = bool(record.get("quality_sufficient_after"))
    scope_hash = _scope_hash(agent)
    safe = {
        "scope_hash": scope_hash,
        "round": record.get("round"),
        "planner_class": _planner_class(record.get("planner")),
        "query_count": query_count,
        "strategy_profile_id": _profile_id(profile),
        "score_before": _as_float(record.get("score_before")),
        "score_after": _as_float(record.get("score_after")),
        "score_gain": gain,
        "quality_sufficient_after": sufficient,
    }
    event_id = sha256(json.dumps(safe, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()
    deterministic_continue = getattr(agent, "_r36_last_deterministic_can_continue", None)
    if deterministic_continue not in (True, False):
        deterministic_continue = None
    return {
        "version": VERSION,
        "event_id": event_id,
        "observed_at": _now(),
        "scope_hash": scope_hash,
        "round": record.get("round"),
        "planner_class": safe["planner_class"],
        "query_count": query_count,
        "strategy_profile_id": safe["strategy_profile_id"],
        "strategy_profile": profile,
        "score_before": safe["score_before"],
        "score_after": safe["score_after"],
        "score_gain": gain,
        "evidence_gain_class": _gain_class(gain, sufficient),
        "quality_sufficient_after": sufficient,
        "deterministic_can_continue": deterministic_continue,
        "r36_evidence_reasoning": _safe_r36(record),
        "r37_sync_result": r37_sync_result,
        "raw_query_text_persisted": False,
        "raw_planner_text_persisted": False,
        "conflict_text_persisted": False,
        "missing_evidence_text_persisted": False,
        "project_identifier_persisted": False,
        "automatic_stop_override": False,
        "automatic_continue_override": False,
        "query_budget_increase_allowed": False,
        "query_text_modification_allowed": False,
        "additional_llm_inference": False,
        "automatic_remote_inference": False,
        "automatic_spend": False,
    }


def _new_ledger() -> dict[str, Any]:
    return {
        "version": VERSION,
        "updated_at": _now(),
        "events_total": 0,
        "events": [],
        "policy": {
            "operational_observations_only": True,
            "minimum_strategy_samples_preserved": MIN_STRATEGY_SAMPLES,
            "query_budget_increase_allowed": False,
            "query_text_modification_allowed": False,
            "automatic_stop_override": False,
            "automatic_continue_override": False,
            "additional_llm_inference": False,
            "automatic_remote_inference": False,
            "automatic_spend": False,
            "raw_query_text_persisted": False,
            "raw_planner_text_persisted": False,
            "project_identifier_persisted": False,
        },
    }


def _load_ledger(path: Path | None = None) -> dict[str, Any]:
    target = path or LEDGER_PATH
    data = _read_json(target)
    if data.get("version") != VERSION or not isinstance(data.get("events"), list):
        return _new_ledger()
    data.setdefault("policy", _new_ledger()["policy"])
    return data


def record_event(event: dict[str, Any], *, ledger_path: Path | None = None) -> bool:
    if not isinstance(event, dict) or not str(event.get("event_id") or ""):
        return False
    target = ledger_path or LEDGER_PATH
    data = _load_ledger(target)
    events = list(data.get("events") or [])
    event_id = str(event.get("event_id"))
    if any(isinstance(item, dict) and str(item.get("event_id") or "") == event_id for item in events):
        return False
    events.append(event)
    events = events[-MAX_EVENTS:]
    data["events"] = events
    data["events_total"] = len(events)
    data["updated_at"] = _now()
    _atomic_json(target, data)
    if ledger_path is None:
        _atomic_json(LAST_EVENT_PATH, event)
    return True


def _find_round_record(agent: Any, result: Any, before_len: int) -> dict[str, Any] | None:
    if isinstance(result, dict) and isinstance(result.get("queries"), list):
        return result
    rounds = getattr(agent, "rounds", None)
    if isinstance(rounds, list) and rounds:
        if len(rounds) > before_len and isinstance(rounds[-1], dict):
            return rounds[-1]
        if isinstance(rounds[-1], dict):
            return rounds[-1]
    return None


def capture_round(agent: Any, record: dict[str, Any]) -> dict[str, Any]:
    r37_result = "not_attempted"
    try:
        from novelfinder.services.resource_research_strategy_learning_r37 import record_round_outcome
        newly = bool(record_round_outcome(record))
        r37_result = "recorded_now" if newly else "already_recorded_or_ineligible"
    except Exception:
        r37_result = "sync_failed"
    event = build_event(agent, record, r37_sync_result=r37_result)
    event["ledger_recorded_now"] = bool(record_event(event))
    return event


def _stop_reason_class(value: Any) -> str:
    text = " ".join(str(value or "").split()).strip().casefold()
    if not text:
        return "none"
    if any(token in text for token in ("quality", "evidência suficiente", "evidencia suficiente", "sufficient")):
        return "quality"
    if any(token in text for token in ("budget", "orçamento", "orcamento", "limite", "max")):
        return "budget_or_limit"
    if any(token in text for token in ("query", "consulta", "sem busca", "no search")):
        return "no_queries"
    if any(token in text for token in ("policy", "política", "politica", "blocked", "bloque")):
        return "policy"
    return "other"


def safe_report_summary(report: dict[str, Any]) -> dict[str, Any]:
    rounds = report.get("rounds")
    if not isinstance(rounds, list):
        rounds = []
    return {
        "version": VERSION,
        "observed_at": _now(),
        "rounds_executed": int(report.get("rounds_executed") or len(rounds) or 0),
        "executed_queries": int(report.get("executed_queries") or 0),
        "quality_stop": bool(report.get("quality_stop")),
        "stop_reason_class": _stop_reason_class(report.get("stop_reason")),
        "remaining_gap_count": len(report.get("remaining_gaps") or []) if isinstance(report.get("remaining_gaps"), list) else 0,
        "raw_stop_reason_persisted": False,
        "raw_gap_text_persisted": False,
    }


def ledger_status() -> dict[str, Any]:
    ledger = _load_ledger()
    learning = _read_json(R37_LEARNING)
    strategies = learning.get("strategies") if isinstance(learning.get("strategies"), dict) else {}
    eligible = 0
    for stat in strategies.values():
        if isinstance(stat, dict) and int(stat.get("samples") or 0) >= MIN_STRATEGY_SAMPLES:
            eligible += 1
    planner_counts: Counter[str] = Counter()
    gain_counts: Counter[str] = Counter()
    for event in ledger.get("events") or []:
        if not isinstance(event, dict):
            continue
        planner_counts[str(event.get("planner_class") or "unknown")] += 1
        gain_counts[str(event.get("evidence_gain_class") or "unknown")] += 1
    return {
        "version": VERSION,
        "enabled": _state_enabled(),
        "events_total": int(ledger.get("events_total") or len(ledger.get("events") or [])),
        "r37_observations_total": int(learning.get("observations_total") or 0),
        "eligible_strategy_count": eligible,
        "adaptive_reordering_ready": eligible > 0,
        "min_strategy_samples": MIN_STRATEGY_SAMPLES,
        "planner_counts": dict(planner_counts),
        "evidence_gain_counts": dict(gain_counts),
        "raw_query_text_persisted": False,
        "query_budget_increase_allowed": False,
        "query_text_modification_allowed": False,
        "automatic_stop_override": False,
        "automatic_continue_override": False,
        "additional_llm_inference": False,
        "automatic_remote_inference": False,
        "automatic_spend": False,
    }


def install_observation_ledger_r38(module: Any) -> bool:
    if not _state_enabled():
        return False
    cls = getattr(module, "AutonomousResearchAgent", None)
    if cls is None:
        return False
    observe = getattr(cls, "observe_round", None)
    report = getattr(cls, "report", None)
    if not callable(observe) or not callable(report):
        return False

    if not bool(getattr(observe, "_novelfinder_r38_wrapped", False)):
        original_observe = observe

        @wraps(original_observe)
        def wrapped_observe(self: Any, *args: Any, **kwargs: Any) -> Any:
            rounds = getattr(self, "rounds", None)
            before_len = len(rounds) if isinstance(rounds, list) else 0
            result = original_observe(self, *args, **kwargs)
            try:
                record = _find_round_record(self, result, before_len)
                if isinstance(record, dict):
                    event = capture_round(self, record)
                    record["r38_observation_ledger"] = {
                        "version": VERSION,
                        "event_id": event.get("event_id"),
                        "ledger_recorded_now": bool(event.get("ledger_recorded_now")),
                        "r37_sync_result": event.get("r37_sync_result"),
                        "raw_query_text_persisted": False,
                    }
            except Exception:
                pass
            return result

        setattr(wrapped_observe, "_novelfinder_r38_wrapped", True)
        setattr(wrapped_observe, "_novelfinder_r38_original", original_observe)
        cls.observe_round = wrapped_observe

    current_report = getattr(cls, "report", None)
    if callable(current_report) and not bool(getattr(current_report, "_novelfinder_r38_wrapped", False)):
        original_report = current_report

        @wraps(original_report)
        def wrapped_report(self: Any, *args: Any, **kwargs: Any) -> Any:
            base = original_report(self, *args, **kwargs)
            if not isinstance(base, dict):
                return base
            out = dict(base)
            try:
                safe = safe_report_summary(base)
                _atomic_json(LAST_REPORT_PATH, safe)
                out["r38_observation_ledger"] = ledger_status()
            except Exception:
                pass
            return out

        setattr(wrapped_report, "_novelfinder_r38_wrapped", True)
        setattr(wrapped_report, "_novelfinder_r38_original", original_report)
        cls.report = wrapped_report

    return all(
        bool(getattr(getattr(cls, name, None), "_novelfinder_r38_wrapped", False))
        for name in ("observe_round", "report")
    )


def self_test() -> dict[str, Any]:
    failures: list[str] = []
    if MIN_STRATEGY_SAMPLES != 3:
        failures.append("min_strategy_samples")
    if MAX_EVENTS < 1000:
        failures.append("ledger_cap_too_small")
    if _planner_class("r36_evidence_feedback+r35_local_reasoning") != "r36_evidence_feedback":
        failures.append("planner_class")
    if _gain_class(0, False) != "flat" or _gain_class(1, False) != "positive":
        failures.append("gain_class")
    event = build_event(object(), {
        "round": 1,
        "planner": "deterministic",
        "queries": [{"query": "novel title chapter"}],
        "score_before": 10,
        "score_after": 12,
        "quality_sufficient_after": False,
    })
    serialized = json.dumps(event, ensure_ascii=False)
    if "novel title chapter" in serialized:
        failures.append("raw_query_leak")
    if event.get("query_count") != 1:
        failures.append("query_count")
    return {"version": VERSION, "ok": not failures, "failures": failures, "tests": 7}


def smoke() -> dict[str, Any]:
    class FakeAgent:
        project_id = "smoke-project-do-not-persist"
        _r36_last_deterministic_can_continue = True

    record = {
        "round": 1,
        "planner": "r36_evidence_feedback+r35_local_reasoning",
        "queries": [
            {"query": "小说 title chapter", "source": "r36_evidence_feedback"},
            {"query": "quoted novel title"},
        ],
        "score_before": 20,
        "score_after": 28,
        "quality_sufficient_after": False,
        "r36_evidence_reasoning": {
            "used": True,
            "assessment": "insufficient",
            "recommended_action": "continue",
            "conflicts": ["private conflict text"],
            "missing_evidence": ["private gap text"],
            "next_query_count": 2,
        },
    }
    event = build_event(FakeAgent(), record, r37_sync_result="already_recorded_or_ineligible")
    raw = json.dumps(event, ensure_ascii=False)
    ok = bool(
        event.get("query_count") == 2
        and event.get("score_gain") == 8.0
        and event.get("planner_class") == "r36_evidence_feedback"
        and "private conflict text" not in raw
        and "private gap text" not in raw
        and "smoke-project-do-not-persist" not in raw
        and "小说 title chapter" not in raw
    )
    return {
        "version": VERSION,
        "status": "ok" if ok else "failed",
        "query_count": event.get("query_count"),
        "score_gain": event.get("score_gain"),
        "planner_class": event.get("planner_class"),
        "strategy_profile_id": event.get("strategy_profile_id"),
        "raw_query_text_persisted": False,
        "raw_conflict_text_persisted": False,
        "raw_missing_evidence_text_persisted": False,
        "project_identifier_persisted": False,
        "additional_llm_inference": False,
        "automatic_remote_inference": False,
        "automatic_spend": False,
    }


def _cli_main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        out = self_test()
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("ok") else 10
    if args.smoke:
        out = smoke()
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("status") == "ok" else 20
    out = ledger_status()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("enabled") else 30


if __name__ == "__main__":
    raise SystemExit(_cli_main())
