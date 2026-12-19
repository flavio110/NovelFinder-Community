from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any
import json
import os
import re

VERSION = "3.7.1"
ROOT = derive_project_root()
R37_STATE = ROOT / "data" / "settings" / "resource_research_strategy_r37.json"
R37_LEARNING = ROOT / "data" / "learning" / "resource_research_strategy_learning_r37.json"
AUDIT_PATH = ROOT / "data" / "diagnostics" / "resource_research_strategy_seed_audit_r371.json"
LEGACY_PATH = ROOT / "data" / "learning" / "resource_research_strategy_legacy_advisory_r371.json"
MAX_REPORT_SCAN = 500
MAX_ROUNDS_PER_REPORT = 200
SENSITIVE = (
    "password=", "api_key=", "authorization:", "cookie:", "client_secret",
    "access_token", "refresh_token", "payment", "captcha", "sms code",
)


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


def _clean_query(item: Any) -> str:
    if isinstance(item, dict):
        value = item.get("query")
    else:
        value = item
    return " ".join(str(value or "").split()).strip()


def _query_safe(text: str) -> bool:
    low = text.casefold()
    if not text or len(text) > 500:
        return False
    if text.startswith(("http://", "https://")):
        return False
    return not any(token in low for token in SENSITIVE)


def _score_fields_present(record: dict[str, Any]) -> bool:
    return (
        record.get("score_gain") is not None
        or (record.get("score_before") is not None and record.get("score_after") is not None)
    )


def _gain(record: dict[str, Any]) -> float:
    try:
        if record.get("score_gain") is not None:
            return float(record.get("score_gain") or 0.0)
    except Exception:
        pass
    try:
        return float(record.get("score_after") or 0.0) - float(record.get("score_before") or 0.0)
    except Exception:
        return 0.0


def _planner_label(record: dict[str, Any]) -> str:
    raw = " ".join(str(record.get("planner") or "").split()).strip().casefold()
    if not raw:
        return ""
    safe = re.sub(r"[^a-z0-9_.+:-]+", "_", raw)[:100].strip("_")
    return "planner:" + safe if safe else ""


def _report_id(path: Path) -> str:
    return sha256(str(path).encode("utf-8", errors="replace")).hexdigest()[:20]


def _round_id(report_id: str, index: int, record: dict[str, Any]) -> str:
    safe = {
        "report_id": report_id,
        "index": index,
        "round": record.get("round"),
        "planner": _planner_label(record),
        "score_before": record.get("score_before"),
        "score_after": record.get("score_after"),
        "score_gain": record.get("score_gain"),
        "quality_sufficient_after": bool(record.get("quality_sufficient_after")),
        "query_count": len(record.get("queries") or []) if isinstance(record.get("queries"), list) else None,
    }
    return sha256(json.dumps(safe, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def classify_round(record: Any) -> dict[str, Any]:
    if not isinstance(record, dict):
        return {"recordable": False, "reason": "round_not_object", "safe_query_count": 0}
    queries = record.get("queries")
    if not isinstance(queries, list):
        return {
            "recordable": False,
            "reason": "queries_not_list",
            "safe_query_count": 0,
            "planner_label": _planner_label(record),
            "score_fields_present": _score_fields_present(record),
        }
    if not queries:
        return {
            "recordable": False,
            "reason": "queries_empty",
            "safe_query_count": 0,
            "planner_label": _planner_label(record),
            "score_fields_present": _score_fields_present(record),
        }
    safe_count = sum(1 for item in queries if _query_safe(_clean_query(item)))
    if safe_count <= 0:
        return {
            "recordable": False,
            "reason": "no_safe_queries",
            "safe_query_count": 0,
            "planner_label": _planner_label(record),
            "score_fields_present": _score_fields_present(record),
        }
    return {
        "recordable": True,
        "reason": "recordable",
        "safe_query_count": safe_count,
        "planner_label": _planner_label(record),
        "score_fields_present": _score_fields_present(record),
    }


def _new_legacy() -> dict[str, Any]:
    return {
        "version": VERSION,
        "updated_at": _now(),
        "legacy_rounds_total": 0,
        "planner_stats": {},
        "seen_round_ids": [],
        "policy": {
            "advisory_only": True,
            "eligible_for_query_reordering": False,
            "eligible_for_automatic_stop": False,
            "eligible_for_automatic_continue": False,
            "raw_query_text_persisted": False,
        },
    }


def _load_legacy(path: Path) -> dict[str, Any]:
    data = _read_json(path)
    if data.get("version") != VERSION:
        return _new_legacy()
    data.setdefault("planner_stats", {})
    data.setdefault("seen_round_ids", [])
    return data


def _record_legacy_advisory(
    legacy: dict[str, Any], report_id: str, index: int, record: dict[str, Any]
) -> bool:
    label = _planner_label(record)
    if not label or not _score_fields_present(record):
        return False
    rid = _round_id(report_id, index, record)
    seen = set(str(x) for x in (legacy.get("seen_round_ids") or []))
    if rid in seen:
        return False
    stat = legacy.setdefault("planner_stats", {}).setdefault(label, {})
    gain = _gain(record)
    sufficient = bool(record.get("quality_sufficient_after"))
    stat["samples"] = int(stat.get("samples") or 0) + 1
    stat["successes"] = int(stat.get("successes") or 0) + (1 if gain > 0 or sufficient else 0)
    stat["sufficient_count"] = int(stat.get("sufficient_count") or 0) + (1 if sufficient else 0)
    stat["total_score_gain"] = round(float(stat.get("total_score_gain") or 0.0) + gain, 6)
    stat["last_observed_at"] = _now()
    seen.add(rid)
    legacy["seen_round_ids"] = sorted(seen)[-2000:]
    legacy["legacy_rounds_total"] = int(legacy.get("legacy_rounds_total") or 0) + 1
    legacy["updated_at"] = _now()
    return True


def r37_status(root: Path | None = None) -> dict[str, Any]:
    base = root or ROOT
    state = _read_json(base / "data" / "settings" / "resource_research_strategy_r37.json")
    learning = _read_json(base / "data" / "learning" / "resource_research_strategy_learning_r37.json")
    return {
        "enabled": state.get("version") == "3.7" and bool(state.get("enabled")),
        "observations_total": int(learning.get("observations_total") or 0),
        "strategy_count": len(learning.get("strategies") or {}) if isinstance(learning.get("strategies"), dict) else 0,
        "raw_query_text_persisted": bool((learning.get("privacy") or {}).get("raw_query_text_persisted", False)),
    }


def audit_existing_reports(root: Path | None = None, limit: int = policy_dynamic_value('dyn_42d29b940c9e5d403fb1c55c', MAX_REPORT_SCAN)) -> dict[str, Any]:
    base = root or ROOT
    analyses = base / "data" / "analyses"
    audit_path = AUDIT_PATH if root is None else base / "data" / "diagnostics" / "resource_research_strategy_seed_audit_r371.json"
    legacy_path = LEGACY_PATH if root is None else base / "data" / "learning" / "resource_research_strategy_legacy_advisory_r371.json"
    legacy = _load_legacy(legacy_path)
    reasons: Counter[str] = Counter()
    reports_scanned = 0
    reports_with_rounds = 0
    total_round_entries = 0
    recordable_rounds = 0
    legacy_candidates = 0
    legacy_recorded = 0
    report_rows: list[dict[str, Any]] = []
    paths = sorted(analyses.glob("**/autonomous_research_report.json")) if analyses.exists() else []
    for path in paths[: max(0, int(limit))]:
        reports_scanned += 1
        report = _read_json(path)
        rounds = report.get("rounds")
        rid = _report_id(path)
        row = {"report_id": rid, "round_entries": 0, "recordable": 0, "legacy_advisory_candidates": 0}
        if not isinstance(rounds, list):
            reasons["report_rounds_not_list"] += 1
            report_rows.append(row)
            continue
        if rounds:
            reports_with_rounds += 1
        else:
            reasons["report_rounds_empty"] += 1
        for index, record in enumerate(rounds[:MAX_ROUNDS_PER_REPORT]):
            total_round_entries += 1
            row["round_entries"] += 1
            classification = classify_round(record)
            reasons[str(classification.get("reason") or "unknown")] += 1
            if classification.get("recordable"):
                recordable_rounds += 1
                row["recordable"] += 1
            elif isinstance(record, dict) and classification.get("planner_label") and classification.get("score_fields_present"):
                legacy_candidates += 1
                row["legacy_advisory_candidates"] += 1
                if _record_legacy_advisory(legacy, rid, index, record):
                    legacy_recorded += 1
        report_rows.append(row)
    _atomic_json(legacy_path, legacy)
    current = r37_status(base)
    result = {
        "version": VERSION,
        "observed_at": _now(),
        "reports_scanned": reports_scanned,
        "reports_with_rounds": reports_with_rounds,
        "total_round_entries": total_round_entries,
        "recordable_rounds": recordable_rounds,
        "legacy_advisory_candidates": legacy_candidates,
        "legacy_advisory_recorded_now": legacy_recorded,
        "legacy_advisory_total": int(legacy.get("legacy_rounds_total") or 0),
        "skip_reason_counts": dict(sorted(reasons.items())),
        "r37": current,
        "report_diagnostics": report_rows[:100],
        "policy": {
            "historical_data_fabricated": False,
            "legacy_advisory_only": True,
            "legacy_eligible_for_query_reordering": False,
            "legacy_eligible_for_stop_continue": False,
            "min_strategy_samples_preserved": 3,
            "raw_query_text_persisted": False,
            "additional_llm_inference": False,
            "automatic_remote_inference": False,
            "automatic_spend": False,
        },
    }
    _atomic_json(audit_path, result)
    return result


def live_learning_readiness(root: Path | None = None) -> dict[str, Any]:
    base = root or ROOT
    out = {"version": VERSION, "r37_state_ready": False, "r37_bootstrap_ready": False, "r35_preserved": False, "r36_preserved": False}
    state = _read_json(base / "data" / "settings" / "resource_research_strategy_r37.json")
    out["r37_state_ready"] = state.get("version") == "3.7" and bool(state.get("enabled"))
    if root is not None:
        return out
    try:
        from novelfinder.services.resource_research_strategy_bootstrap_r37 import bootstrap_status
        status = bootstrap_status()
        out["r37_bootstrap_ready"] = bool(status.get("enabled") and status.get("patched"))
        out["r35_preserved"] = bool(status.get("r35_preserved_under_r37"))
        out["r36_preserved"] = bool(status.get("r36_preserved_under_r37"))
    except Exception:
        pass
    return out


def self_test() -> dict[str, Any]:
    failures: list[str] = []
    if classify_round({"queries": []}).get("reason") != "queries_empty":
        failures.append("empty_query_reason")
    if classify_round({"queries": "x"}).get("reason") != "queries_not_list":
        failures.append("non_list_reason")
    if not classify_round({"queries": [{"query": "novel title chapter"}]}).get("recordable"):
        failures.append("recordable_round")
    if classify_round({"queries": [{"query": "https://example.com"}]}).get("recordable"):
        failures.append("url_should_not_record")
    if _planner_label({"planner": "R3.5 Local Reasoning"}) != "planner:r3.5_local_reasoning":
        failures.append("planner_label")
    legacy = _new_legacy()
    rec = {"round": 1, "planner": "legacy", "queries": [], "score_before": 10, "score_after": 15}
    if not _record_legacy_advisory(legacy, "r", 0, rec):
        failures.append("legacy_record")
    if _record_legacy_advisory(legacy, "r", 0, rec):
        failures.append("legacy_dedupe")
    if legacy.get("policy", {}).get("eligible_for_query_reordering") is not False:
        failures.append("legacy_reorder_policy")
    return {"version": VERSION, "ok": not failures, "failures": failures, "tests": 8}


def _cli_main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--status", action="store_true")
    ns = parser.parse_args(argv)
    if ns.self_test:
        out = self_test()
    elif ns.audit:
        out = audit_existing_reports()
    else:
        out = {"version": VERSION, "r37": r37_status(), "readiness": live_learning_readiness(), "audit_present": AUDIT_PATH.is_file(), "legacy_present": LEGACY_PATH.is_file()}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if not ns.self_test or out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(_cli_main())
