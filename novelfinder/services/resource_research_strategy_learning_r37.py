from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

from functools import wraps
from hashlib import sha256
from pathlib import Path
from typing import Any
from datetime import datetime, timezone
import json
import os
import re

VERSION = "3.7"
ROOT = derive_project_root()
STATE_PATH = ROOT / "data" / "settings" / "resource_research_strategy_r37.json"
LEARNING_PATH = ROOT / "data" / "learning" / "resource_research_strategy_learning_r37.json"
LAST_DECISION_PATH = ROOT / "data" / "diagnostics" / "resource_research_strategy_r37_last_decision.json"
MIN_STRATEGY_SAMPLES = 3
MAX_ADJACENT_SWAPS = 1
MAX_SEEN_FINGERPRINTS = 1500
MAX_REPORT_SCAN = 500
SCORE_MARGIN = 0.08
CJK_RE = re.compile(r"[\u3400-\u9fff]")
SENSITIVE = (
    "password=", "api_key=", "authorization:", "cookie:", "client_secret",
    "access_token", "refresh_token", "payment", "captcha", "sms code",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_json_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _state_enabled() -> bool:
    data = _read_json(STATE_PATH)
    return data.get("version") == VERSION and bool(data.get("enabled"))


def _query_text(item: Any) -> str:
    if isinstance(item, dict):
        return " ".join(str(item.get("query") or "").split()).strip()
    return " ".join(str(item or "").split()).strip()


def _query_source(item: Any) -> str:
    if isinstance(item, dict):
        return " ".join(str(item.get("source") or "").split()).strip().casefold()
    return ""


def _query_safe(text: str) -> bool:
    low = text.casefold()
    if not text or len(text) > 500:
        return False
    if text.startswith(("http://", "https://")):
        return False
    return not any(token in low for token in SENSITIVE)


def _strategy_labels(item: Any) -> list[str]:
    text = _query_text(item)
    if not _query_safe(text):
        return ["unsafe_or_invalid"]
    source = _query_source(item)
    low = text.casefold()
    labels: list[str] = []
    if "r36" in source or "evidence_feedback" in source:
        labels.append("origin:r36_evidence_feedback")
    elif "r35" in source or "local_reasoning" in source:
        labels.append("origin:r35_local_reasoning")
    elif source:
        labels.append("origin:" + re.sub(r"[^a-z0-9_.-]+", "_", source)[:60])
    else:
        labels.append("origin:deterministic_or_unknown")
    if CJK_RE.search(text):
        labels.append("shape:cjk")
    if "site:" in low:
        labels.append("shape:site_scoped")
    if '"' in text or "“" in text or "”" in text:
        labels.append("shape:quoted_phrase")
    words = [part for part in re.split(r"\s+", text) if part]
    if len(words) >= 8:
        labels.append("shape:long_specific")
    elif len(words) <= 3:
        labels.append("shape:short")
    if any(token in low for token in ("chapter", "capitulo", "capítulo", "章节", "章")):
        labels.append("intent:chapter")
    if any(token in low for token in ("novel", "小说", "书名", "title", "titulo", "título")):
        labels.append("intent:title")
    if any(token in low for token in ("character", "personagem", "角色", "name", "nome")):
        labels.append("intent:character")
    return list(dict.fromkeys(labels))[:8]


def _new_learning() -> dict[str, Any]:
    return {
        "version": VERSION,
        "updated_at": _now(),
        "observations_total": 0,
        "strategies": {},
        "seen_round_fingerprints": [],
        "privacy": {
            "raw_query_text_persisted": False,
            "prompt_text_persisted": False,
            "response_text_persisted": False,
        },
        "policy": {
            "min_strategy_samples": MIN_STRATEGY_SAMPLES,
            "max_adjacent_swaps_per_round": MAX_ADJACENT_SWAPS,
            "query_budget_increase_allowed": False,
            "query_text_modification_allowed": False,
            "automatic_stop_override": False,
            "automatic_continue_override": False,
        },
    }


def _load_learning() -> dict[str, Any]:
    data = _read_json(LEARNING_PATH)
    if data.get("version") != VERSION:
        return _new_learning()
    data.setdefault("strategies", {})
    data.setdefault("seen_round_fingerprints", [])
    return data


def _round_fingerprint(record: dict[str, Any]) -> str:
    queries = record.get("queries") if isinstance(record, dict) else []
    qhashes = [sha256(_query_text(q).encode("utf-8", errors="replace")).hexdigest() for q in (queries or [])[:40]]
    safe = {
        "round": record.get("round"),
        "score_before": record.get("score_before"),
        "score_after": record.get("score_after"),
        "score_gain": record.get("score_gain"),
        "quality_sufficient_after": bool(record.get("quality_sufficient_after")),
        "query_hashes": qhashes,
    }
    return sha256(json.dumps(safe, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def _score_gain(record: dict[str, Any]) -> float:
    try:
        if record.get("score_gain") is not None:
            return float(record.get("score_gain") or 0.0)
    except Exception:
        pass
    try:
        before = float(record.get("score_before") or 0.0)
        after = float(record.get("score_after") or 0.0)
        return after - before
    except Exception:
        return 0.0


def _update_stat(stat: dict[str, Any], gain: float, sufficient: bool) -> None:
    stat["samples"] = int(stat.get("samples") or 0) + 1
    stat["successes"] = int(stat.get("successes") or 0) + (1 if gain > 0 or sufficient else 0)
    stat["sufficient_count"] = int(stat.get("sufficient_count") or 0) + (1 if sufficient else 0)
    stat["total_score_gain"] = round(float(stat.get("total_score_gain") or 0.0) + gain, 6)
    stat["positive_gain_total"] = round(float(stat.get("positive_gain_total") or 0.0) + max(0.0, gain), 6)
    stat["last_observed_at"] = _now()


def record_round_outcome(record: dict[str, Any], *, learning_path: Path | None = None) -> bool:
    if not isinstance(record, dict):
        return False
    queries = record.get("queries")
    if not isinstance(queries, list) or not queries:
        return False
    target = learning_path or LEARNING_PATH
    data = _read_json(target)
    if data.get("version") != VERSION:
        data = _new_learning()
    seen = list(data.get("seen_round_fingerprints") or [])
    fp = _round_fingerprint(record)
    if fp in seen:
        return False
    gain = _score_gain(record)
    sufficient = bool(record.get("quality_sufficient_after"))
    strategies = data.setdefault("strategies", {})
    labels_seen: set[str] = set()
    for item in queries[:40]:
        for label in _strategy_labels(item):
            if label == "unsafe_or_invalid":
                continue
            # One round contributes once per strategy to avoid query-count bias.
            if label in labels_seen:
                continue
            labels_seen.add(label)
            stat = strategies.setdefault(label, {})
            _update_stat(stat, gain, sufficient)
    seen.append(fp)
    data["seen_round_fingerprints"] = seen[-MAX_SEEN_FINGERPRINTS:]
    data["observations_total"] = int(data.get("observations_total") or 0) + 1
    data["updated_at"] = _now()
    data.setdefault("privacy", _new_learning()["privacy"])
    data.setdefault("policy", _new_learning()["policy"])
    _atomic_json_write(target, data)
    return True


def strategy_score(label: str, learning: dict[str, Any] | None = None) -> tuple[float, int]:
    data = learning or _load_learning()
    stat = (data.get("strategies") or {}).get(label) or {}
    samples = int(stat.get("samples") or 0)
    successes = int(stat.get("successes") or 0)
    if samples <= 0:
        return (0.5, 0)
    posterior = (successes + 1.0) / (samples + 2.0)
    avg_gain = float(stat.get("positive_gain_total") or 0.0) / max(1, samples)
    gain_bonus = min(0.18, max(0.0, avg_gain / 100.0))
    sufficient_bonus = min(0.10, (int(stat.get("sufficient_count") or 0) / max(1, samples)) * 0.10)
    return (round(min(1.0, posterior + gain_bonus + sufficient_bonus), 6), samples)


def query_priority(item: Any, learning: dict[str, Any] | None = None) -> dict[str, Any]:
    data = learning or _load_learning()
    labels = _strategy_labels(item)
    eligible: list[tuple[float, int, str]] = []
    for label in labels:
        score, samples = strategy_score(label, data)
        if samples >= MIN_STRATEGY_SAMPLES:
            eligible.append((score, samples, label))
    if not eligible:
        return {"score": 0.5, "samples": 0, "best_strategy": None, "eligible": False}
    eligible.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    score, samples, label = eligible[0]
    return {"score": score, "samples": samples, "best_strategy": label, "eligible": True}


def reorder_plan_with_learning(base: dict[str, Any], learning: dict[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(base, dict):
        return base
    try:
        from novelfinder.services.universal_active_state_controller_a112041 import reorder_plan_with_active_math
        return reorder_plan_with_active_math(base, learning=learning)
    except Exception:
        try:
            from novelfinder.services.research_strategy_feedback_runtime_a1112 import reorder_plan_with_feedback
            return reorder_plan_with_feedback(base, learning=learning)
        except Exception:
            return base


def _find_round_record(agent: Any, result: Any, before_len: int) -> dict[str, Any] | None:
    if isinstance(result, dict):
        return result
    rounds = getattr(agent, "rounds", None)
    if isinstance(rounds, list) and rounds:
        if len(rounds) > before_len and isinstance(rounds[-1], dict):
            return rounds[-1]
        if isinstance(rounds[-1], dict):
            return rounds[-1]
    return None


def _learning_summary() -> dict[str, Any]:
    data = _load_learning()
    ranked: list[dict[str, Any]] = []
    for label in (data.get("strategies") or {}):
        score, samples = strategy_score(label, data)
        if samples:
            ranked.append({"strategy": label, "score": score, "samples": samples})
    ranked.sort(key=lambda x: (x["score"], x["samples"], x["strategy"]), reverse=True)
    return {
        "version": VERSION,
        "observations_total": int(data.get("observations_total") or 0),
        "strategy_count": len(data.get("strategies") or {}),
        "eligible_strategy_count": sum(1 for item in ranked if int(item["samples"]) >= MIN_STRATEGY_SAMPLES),
        "top_strategies": ranked[:8],
        "min_strategy_samples": MIN_STRATEGY_SAMPLES,
        "max_adjacent_swaps_per_round": MAX_ADJACENT_SWAPS,
        "query_budget_increase_allowed": False,
        "query_text_modification_allowed": False,
        "automatic_stop_override": False,
        "automatic_continue_override": False,
        "automatic_remote_inference": False,
        "automatic_spend": False,
        "raw_query_text_persisted": False,
    }


def seed_from_existing_reports(root: Path | None = None, limit: int = policy_dynamic_value('dyn_4c174c7a82415b0bbc6b63f7', MAX_REPORT_SCAN)) -> dict[str, Any]:
    base = root or ROOT
    target = LEARNING_PATH if root is None else base / "data" / "learning" / "resource_research_strategy_learning_r37.json"
    scanned = 0
    recorded = 0
    paths = sorted((base / "data" / "analyses").glob("**/autonomous_research_report.json")) if (base / "data" / "analyses").exists() else []
    for path in paths[: max(0, int(limit))]:
        scanned += 1
        report = _read_json(path)
        rounds = report.get("rounds")
        if not isinstance(rounds, list):
            continue
        for record in rounds[:200]:
            if isinstance(record, dict) and record_round_outcome(record, learning_path=target):
                recorded += 1
    return {"version": VERSION, "reports_scanned": scanned, "rounds_recorded": recorded, "learning_path": str(target)}


def install_strategy_learning_r37(module: Any) -> bool:
    if not _state_enabled():
        return False
    cls = getattr(module, "AutonomousResearchAgent", None)
    if cls is None:
        return False
    observe = getattr(cls, "observe_round", None)
    plan = getattr(cls, "plan_round", None)
    report = getattr(cls, "report", None)
    if not all(callable(x) for x in (observe, plan, report)):
        return False

    if not bool(getattr(observe, "_novelfinder_r37_wrapped", False)):
        original_observe = observe

        @wraps(original_observe)
        def wrapped_observe(self: Any, *args: Any, **kwargs: Any) -> Any:
            rounds = getattr(self, "rounds", None)
            before_len = len(rounds) if isinstance(rounds, list) else 0
            result = original_observe(self, *args, **kwargs)
            try:
                record = _find_round_record(self, result, before_len)
                if isinstance(record, dict):
                    record_round_outcome(record)
                    record["r37_strategy_learning"] = {
                        "outcome_recorded": True,
                        "version": VERSION,
                        "raw_query_text_persisted": False,
                    }
            except Exception:
                pass
            return result

        setattr(wrapped_observe, "_novelfinder_r37_wrapped", True)
        setattr(wrapped_observe, "_novelfinder_r37_original", original_observe)
        cls.observe_round = wrapped_observe

    current_plan = getattr(cls, "plan_round", None)
    if callable(current_plan) and not bool(getattr(current_plan, "_novelfinder_r37_wrapped", False)):
        original_plan = current_plan

        @wraps(original_plan)
        def wrapped_plan(self: Any, *args: Any, **kwargs: Any) -> Any:
            base = original_plan(self, *args, **kwargs)
            if not isinstance(base, dict):
                return base
            try:
                return reorder_plan_with_learning(base)
            except Exception:
                return base

        setattr(wrapped_plan, "_novelfinder_r37_wrapped", True)
        setattr(wrapped_plan, "_novelfinder_r37_original", original_plan)
        cls.plan_round = wrapped_plan

    current_report = getattr(cls, "report", None)
    if callable(current_report) and not bool(getattr(current_report, "_novelfinder_r37_wrapped", False)):
        original_report = current_report

        @wraps(original_report)
        def wrapped_report(self: Any, *args: Any, **kwargs: Any) -> Any:
            base = original_report(self, *args, **kwargs)
            if not isinstance(base, dict):
                return base
            out = dict(base)
            try:
                out["r37_strategy_learning"] = _learning_summary()
            except Exception:
                pass
            return out

        setattr(wrapped_report, "_novelfinder_r37_wrapped", True)
        setattr(wrapped_report, "_novelfinder_r37_original", original_report)
        cls.report = wrapped_report

    return all(
        bool(getattr(getattr(cls, name, None), "_novelfinder_r37_wrapped", False))
        for name in ("observe_round", "plan_round", "report")
    )


def self_test() -> dict[str, Any]:
    failures: list[str] = []
    if MIN_STRATEGY_SAMPLES < 3:
        failures.append("min_samples_too_low")
    if MAX_ADJACENT_SWAPS != 1:
        failures.append("swap_cap")
    if _query_safe("https://example.com"):
        failures.append("url_not_blocked")
    if "shape:cjk" not in _strategy_labels("测试 小说 标题"):
        failures.append("cjk_classification")
    sample = _new_learning()
    sample["strategies"] = {
        "origin:r36_evidence_feedback": {"samples": 4, "successes": 4, "positive_gain_total": 40, "sufficient_count": 1},
        "origin:deterministic_or_unknown": {"samples": 4, "successes": 0, "positive_gain_total": 0, "sufficient_count": 0},
    }
    plan = {
        "queries": [
            {"query": "deterministic title search"},
            {"query": "evidence cross source title", "source": "r36_evidence_feedback"},
        ],
        "continue_research": True,
    }
    out = reorder_plan_with_learning(plan, sample)
    if out.get("queries", [None])[0].get("source") != "r36_evidence_feedback":
        failures.append("learned_adjacent_promotion")
    if len(out.get("queries") or []) != len(plan["queries"]):
        failures.append("budget_changed")
    if out.get("continue_research") != plan.get("continue_research"):
        failures.append("decision_changed")
    return {"version": VERSION, "ok": not failures, "failures": failures, "tests": 8}


def _cli_main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--seed", action="store_true")
    ns = parser.parse_args(argv)
    if ns.self_test:
        result = self_test()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    if ns.seed:
        print(json.dumps(seed_from_existing_reports(), ensure_ascii=False, indent=2))
        return 0
    print(json.dumps(_learning_summary(), ensure_ascii=False, indent=2))
    return 0
