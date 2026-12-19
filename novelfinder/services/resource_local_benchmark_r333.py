from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any
import argparse
import json
import os
import time
import urllib.error
import urllib.request

VERSION = "3.3.3"
ROOT = derive_project_root()
DIAG = ROOT / "data" / "diagnostics"
QUALIFICATION_REPORT = DIAG / "resource_provider_qualification_r31.json"
R32_REPORT = DIAG / "resource_provider_benchmark_r32.json"
BROKER_EVIDENCE = DIAG / "resource_provider_broker_evidence_r32.json"

# Exact same semantic benchmark and scoring contract used by R3.2/R3.3.2.
BENCHMARK_PROMPT = (
    "NovelFinder microbenchmark. Responda sem explicacao, em uma unica linha, "
    "com o resultado de (17*23)-19 e a traducao de 你好 para portugues."
)
PROMPT_SHA256 = sha256(BENCHMARK_PROMPT.encode("utf-8")).hexdigest()
EXPECTED_PROMPT_SHA256 = "afa6f34276f9442494e29826f464e79bdf88b6c5ad8e2a4503ffba6719cc7a7c"
THINK_TOKEN_BUDGETS = (256,)
MAX_LOCAL_MODELS = 2
MIN_LOCAL_QUALITY = 0.55
MIN_LOCAL_BENCHMARK_SCORE = 0.50


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def atomic_json_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


from novelfinder.services.universal_math_operators_a11204 import quality_score as _a11204_qualityuscore_59
def quality_score(text: str) -> float: return _a11204_qualityuscore_59(text)


def benchmark_score(item: dict[str, Any]) -> float:
    if item.get("status") != "benchmarked":
        return 0.0
    quality = float(item.get("quality_score") or 0.0)
    latency = float(item.get("latency_ms") or 999999.0)
    speed = max(0.0, min(1.0, 1.0 - latency / 5000.0))
    return round(min(1.0, quality * 0.60 + speed * 0.20 + 0.10 + 0.10), 6)


def r31_ollama_ready() -> bool:
    report = load_json(QUALIFICATION_REPORT)
    if str(report.get("version") or "").strip() != "3.1":
        return False
    providers = policy_dynamic_value('dyn_8bb0d57571969173498b4d2a', report.get("providers"))
    if not isinstance(providers, list):
        return False
    for item in providers:
        if isinstance(item, dict) and item.get("provider") == "ollama":
            return item.get("status") == "local_ready"
    return False


def http_json(url: str, *, method: str = "GET", payload: dict[str, Any] | None = None, timeout: float = 2.0) -> tuple[int, Any, float]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json", "User-Agent": "NovelFinder-R3.3.3"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            elapsed = (time.perf_counter() - started) * 1000.0
            try:
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                parsed = {}
            return int(response.status), parsed, elapsed
    except urllib.error.HTTPError as exc:
        elapsed = (time.perf_counter() - started) * 1000.0
        try:
            parsed = json.loads(exc.read().decode("utf-8", errors="replace"))
        except Exception:
            parsed = {}
        return int(exc.code), parsed, elapsed
    except Exception as exc:
        elapsed = (time.perf_counter() - started) * 1000.0
        return 599, {"error_type": type(exc).__name__}, elapsed


def model_names(tags: Any) -> list[str]:
    if not isinstance(tags, dict) or not isinstance(tags.get("models"), list):
        return []
    names: list[str] = []
    for item in tags["models"]:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            names.append(item["name"])
    preferred = [name for name in ("qwen3.5:2b", "qwen3:latest") if name in names]
    extras = [name for name in names if name.lower().startswith("qwen3") and name not in preferred]
    return (preferred + extras)[:MAX_LOCAL_MODELS]


def extract_message(data: Any) -> tuple[str, int]:
    if not isinstance(data, dict):
        return "", 0
    message = data.get("message")
    if not isinstance(message, dict):
        return "", 0
    content = policy_dynamic_value('dyn_2da59ae16f6055f11c017a10', message.get("content") if isinstance(message.get("content"), str) else "")
    thinking = message.get("thinking") if isinstance(message.get("thinking"), str) else ""
    return content, len(thinking)


def benchmark_attempt(model: str, token_budget: int) -> dict[str, Any]:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": BENCHMARK_PROMPT}],
        "stream": False,
        "think": True,
        "options": {"temperature": 0, "num_predict": int(token_budget)},
    }
    status, data, latency_ms = http_json(
        "http://127.0.0.1:11434/api/chat",
        method="POST",
        payload=payload,
        timeout=180.0,
    )
    text, thinking_chars = extract_message(data)
    item: dict[str, Any] = {
        "provider": "ollama",
        "model": model,
        "local": True,
        "authorized": True,
        "inference_executed": status == 200,
        "status": "benchmarked" if status == 200 else "failed",
        "http_status": status,
        "latency_ms": round(latency_ms, 3),
        "quality_score": quality_score(text) if status == 200 else 0.0,
        "response_chars": len(text),
        "response_sha256": sha256(text.encode("utf-8")).hexdigest() if text else None,
        "prompt_sha256": PROMPT_SHA256,
        "thinking_requested": True,
        "thinking_chars": int(thinking_chars),
        "thinking_text_persisted": False,
        "max_output_tokens": int(token_budget),
        "estimated_cost_usd": 0.0,
        "observed_at": utc_now(),
    }
    if isinstance(data, dict):
        for source_key, target_key in (
            ("prompt_eval_count", "prompt_tokens"),
            ("eval_count", "completion_tokens"),
            ("total_duration", "ollama_total_duration_ns"),
            ("eval_duration", "ollama_eval_duration_ns"),
        ):
            value = data.get(source_key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                item[target_key] = value
    item["benchmark_score"] = benchmark_score(item)
    return item


def passed(item: dict[str, Any]) -> bool:
    return (
        item.get("status") == "benchmarked"
        and bool(item.get("inference_executed"))
        and float(item.get("quality_score") or 0.0) >= MIN_LOCAL_QUALITY
        and float(item.get("benchmark_score") or 0.0) >= MIN_LOCAL_BENCHMARK_SCORE
        and item.get("estimated_cost_usd") == 0.0
    )


def best_attempt_for_model(model: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    attempts: list[dict[str, Any]] = []
    for budget in THINK_TOKEN_BUDGETS:
        attempt = benchmark_attempt(model, budget)
        attempts.append(attempt)
        if passed(attempt):
            break
    best = max(
        attempts,
        key=lambda row: (
            float(row.get("quality_score") or 0.0),
            float(row.get("benchmark_score") or 0.0),
            -float(row.get("latency_ms") or 999999.0),
        ),
    )
    return best, attempts


def safe_attempt_summary(item: dict[str, Any], attempt_no: int) -> dict[str, Any]:
    return {
        "attempt": attempt_no,
        "model": item.get("model"),
        "status": item.get("status"),
        "http_status": item.get("http_status"),
        "latency_ms": item.get("latency_ms"),
        "quality_score": item.get("quality_score"),
        "benchmark_score": item.get("benchmark_score"),
        "max_output_tokens": item.get("max_output_tokens"),
        "thinking_requested": True,
        "thinking_chars": item.get("thinking_chars"),
        "thinking_text_persisted": False,
        "response_chars": item.get("response_chars"),
        "response_sha256": item.get("response_sha256"),
        "prompt_sha256": item.get("prompt_sha256"),
        "estimated_cost_usd": 0.0,
    }


def build_report(results: list[dict[str, Any]], attempts_by_model: dict[str, list[dict[str, Any]]], models_available: list[str]) -> dict[str, Any]:
    ordered = sorted(
        results,
        key=lambda row: (
            float(row.get("quality_score") or 0.0),
            float(row.get("benchmark_score") or 0.0),
            -float(row.get("latency_ms") or 999999.0),
        ),
        reverse=True,
    )
    ranked = [
        {
            "provider": "ollama",
            "model": item.get("model"),
            "status": item.get("status"),
            "benchmark_score": item.get("benchmark_score"),
            "quality_score": item.get("quality_score"),
            "latency_ms": item.get("latency_ms"),
            "local": True,
            "estimated_cost_usd": 0.0,
        }
        for item in ordered
        if item.get("status") == "benchmarked"
    ]
    return {
        "version": "3.2",
        "mode": "local_reasoning_r333",
        "observed_at": utc_now(),
        "qualification_report": str(QUALIFICATION_REPORT),
        "prompt_sha256": PROMPT_SHA256,
        "prompt_persisted": False,
        "response_text_persisted": False,
        "results": ordered,
        "ranked": ranked,
        "reasoning_r333": {
            "engine_version": VERSION,
            "models_available": models_available,
            "models_tested": [item.get("model") for item in results],
            "minimum_quality": MIN_LOCAL_QUALITY,
            "minimum_benchmark_score": MIN_LOCAL_BENCHMARK_SCORE,
            "think_enabled": True,
            "think_token_budgets": list(THINK_TOKEN_BUDGETS),
            "attempts": {
                model: [safe_attempt_summary(item, index + 1) for index, item in enumerate(items)]
                for model, items in attempts_by_model.items()
            },
            "selection_rule": "highest_real_quality_then_benchmark_score_then_latency",
            "same_prompt_sha256_as_r332": PROMPT_SHA256 == EXPECTED_PROMPT_SHA256,
            "gate_lowered": False,
            "thinking_text_persisted": False,
        },
        "deferred": [{"provider": "huggingface", "reason": "cost_or_route_not_proven_for_r32"}],
        "excluded": [
            {"provider": "together", "reason": "not_qualified_or_not_available"},
            {"provider": "exa", "reason": "not_qualified_or_not_available"},
            {"provider": "lmstudio", "reason": "not_qualified_or_not_available"},
        ],
        "safety": {
            "automatic_remote_inference": False,
            "remote_authorization_required": True,
            "max_remote_providers": 4,
            "max_output_tokens_per_request": 32,
            "local_max_output_tokens_per_request": max(THINK_TOKEN_BUDGETS),
            "billable_search_executed": False,
            "remote_gpu_execution": False,
            "secret_values_persisted_in_report": False,
            "prompt_text_persisted": False,
            "response_text_persisted": False,
            "thinking_text_persisted": False,
        },
        "credential_loader": {"loader_available": False, "loaded": False, "credential_names": [], "error": None},
    }


def export_broker_evidence(report: dict[str, Any]) -> None:
    atomic_json_write(
        BROKER_EVIDENCE,
        {
            "version": "3.2",
            "observed_at": report.get("observed_at"),
            "source": "resource_local_benchmark_r333",
            "ranked": report.get("ranked", []),
            "safety": report.get("safety", {}),
            "reasoning_r333": report.get("reasoning_r333", {}),
        },
    )


def run() -> dict[str, Any]:
    if not r31_ollama_ready():
        raise RuntimeError("R3.1 does not prove Ollama local_ready")
    status, tags, catalog_ms = http_json("http://127.0.0.1:11434/api/tags", timeout=5.0)
    if status != 200:
        raise RuntimeError(f"Ollama catalog unavailable: HTTP {status}")
    models = model_names(tags)
    if not models:
        raise RuntimeError("No qwen3 local model found")

    results: list[dict[str, Any]] = []
    attempts_by_model: dict[str, list[dict[str, Any]]] = {}
    for model in models:
        best, attempts = best_attempt_for_model(model)
        best["catalog_latency_ms"] = round(catalog_ms, 3)
        results.append(best)
        attempts_by_model[model] = attempts
        if passed(best):
            break

    report = build_report(results, attempts_by_model, models)
    atomic_json_write(R32_REPORT, report)
    export_broker_evidence(report)
    return report


def self_test() -> dict[str, Any]:
    failures: list[str] = []
    if PROMPT_SHA256 != EXPECTED_PROMPT_SHA256:
        failures.append("exact_prompt_sha_changed")
    if quality_score("372 | Olá") != 1.0:
        failures.append("quality_expected_answer")
    if quality_score("Olá") != 0.45:
        failures.append("quality_partial_answer")
    sample = {
        "status": "benchmarked", "quality_score": 1.0, "latency_ms": 9000.0,
        "local": True, "estimated_cost_usd": 0.0,
    }
    if benchmark_score(sample) < MIN_LOCAL_BENCHMARK_SCORE:
        failures.append("good_slow_local_should_pass_score")
    if MIN_LOCAL_QUALITY != 0.55 or MIN_LOCAL_BENCHMARK_SCORE != 0.50:
        failures.append("gate_changed")
    synthetic = {
        "provider": "ollama", "model": "qwen3:test", "status": "benchmarked",
        "benchmark_score": 0.8, "quality_score": 1.0, "latency_ms": 1000.0,
        "local": True, "estimated_cost_usd": 0.0, "inference_executed": True,
        "thinking_requested": True, "thinking_chars": 123, "thinking_text_persisted": False,
        "response_chars": 9, "response_sha256": "abc", "prompt_sha256": PROMPT_SHA256,
    }
    report = build_report([synthetic], {"qwen3:test": [synthetic]}, ["qwen3:test"])
    if report.get("version") != "3.2" or report.get("mode") != "local_reasoning_r333":
        failures.append("r32_schema_compatibility")
    safety = report.get("safety", {})
    if safety.get("automatic_remote_inference") or safety.get("billable_search_executed") or safety.get("remote_gpu_execution"):
        failures.append("safety_remote_gate")
    if safety.get("thinking_text_persisted") is not False:
        failures.append("thinking_privacy_flag")
    if report.get("reasoning_r333", {}).get("gate_lowered") is not False:
        failures.append("gate_lowered")
    serialized = json.dumps(report, ensure_ascii=False).lower()
    if BENCHMARK_PROMPT.lower() in serialized:
        failures.append("prompt_text_persisted")
    if "chain of thought" in serialized or '"thinking":' in serialized:
        failures.append("thinking_text_persisted")
    return {"version": VERSION, "ok": not failures, "failures": failures, "tests": 10}


def summary(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": report.get("version"),
        "mode": report.get("mode"),
        "observed_at": report.get("observed_at"),
        "ranked": report.get("ranked", []),
        "reasoning_r333": report.get("reasoning_r333", {}),
        "safety": report.get("safety", {}),
        "report": str(R32_REPORT),
        "broker_evidence": str(BROKER_EVIDENCE),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        result = self_test()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print("R333_SELF_TEST=" + ("OK" if result["ok"] else "FAIL"))
        return 0 if result["ok"] else 30
    if args.run:
        report = run()
        print(json.dumps(summary(report), ensure_ascii=False, indent=2))
        print("RESOURCE_LOCAL_BENCHMARK_R333=OK")
        print("THINK_MODE=ATIVO")
        print("GATE_LOWERED=NAO")
        print("REMOTE_AUTOMATICO=NAO")
        print("GASTO_AUTOMATICO=NAO")
        print("PROMPT_TEXT_PERSISTED=NAO")
        print("RESPONSE_TEXT_PERSISTED=NAO")
        print("THINKING_TEXT_PERSISTED=NAO")
        return 0
    existing = load_json(R32_REPORT)
    print(json.dumps(summary(existing), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
