from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = derive_project_root()
DIAG = ROOT / "data" / "diagnostics"
QUALIFICATION_REPORT = DIAG / "resource_provider_qualification_r31.json"
REPORT = DIAG / "resource_provider_benchmark_r32.json"
BROKER_EVIDENCE = DIAG / "resource_provider_broker_evidence_r32.json"

VERSION = "3.2"
REMOTE_AUTH_PHRASE = "REMOTE_BENCHMARK_R32"
MAX_REMOTE_PROVIDERS = 1
MAX_OUTPUT_TOKENS = 32
BENCHMARK_PROMPT = (
    "NovelFinder microbenchmark. Responda sem explicacao, em uma unica linha, "
    "com o resultado de (17*23)-19 e a traducao de 你好 para portugues."
)
PROMPT_SHA256 = sha256(BENCHMARK_PROMPT.encode("utf-8")).hexdigest()

REMOTE_PROVIDER_ORDER = ()
DEFERRED_REMOTE = ("huggingface",)
NEVER_BENCHMARK = ("together", "exa", "lmstudio")

PROVIDERS: dict[str, dict[str, Any]] = {}

SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bhf_[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bgsk_[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\brpa_[A-Za-z0-9_\-]{8,}"),
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def redact(value: Any) -> Any:
    if isinstance(value, str):
        text = value
        for pattern in SECRET_PATTERNS:
            text = pattern.sub("<REDACTED>", text)
        return text
    if isinstance(value, list):
        return [redact(x) for x in value]
    if isinstance(value, dict):
        clean: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(token in lowered for token in ("api_key", "token", "secret", "authorization")):
                if isinstance(item, bool) or item is None:
                    clean[str(key)] = item
                else:
                    clean[str(key)] = "<REDACTED>"
            else:
                clean[str(key)] = redact(item)
        return clean
    return value


def atomic_json_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(redact(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_json(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def load_credentials() -> dict[str, Any]:
    result = {"loader_available": False, "loaded": False, "credential_names": [], "error": None}
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from novelfinder.services.api_credentials import apply_api_credentials_to_environment

        result["loader_available"] = True
        apply_api_credentials_to_environment()
        result["loaded"] = True
        result["credential_names"] = sorted(
            key
            for key in os.environ
            if key.endswith("_API_KEY") or key in {"HF_TOKEN"}
        )
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return redact(result)


def qualification_map() -> dict[str, dict[str, Any]]:
    report = load_json(QUALIFICATION_REPORT)
    providers = policy_dynamic_value('dyn_15a53bc2d2c8f7bc24918d72', report.get("providers"))
    if not isinstance(providers, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for item in providers:
        if isinstance(item, dict) and isinstance(item.get("provider"), str):
            result[item["provider"]] = item
    return result


def eligible_from_qualification(name: str, local: bool = False) -> bool:
    item = qualification_map().get(name, {})
    if local:
        return item.get("status") == "local_ready"
    return item.get("status") == "qualified" and bool(item.get("auth_verified"))


def http_json(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 2.0,
) -> tuple[int, Any, float, dict[str, str]]:
    body = None
    request_headers = {"Accept": "application/json", "User-Agent": "NovelFinder-R3.2"}
    if headers:
        request_headers.update(headers)
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=request_headers, method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            elapsed = (time.perf_counter() - started) * 1000.0
            response_headers = {k.lower(): v for k, v in response.headers.items()}
            try:
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                parsed = {}
            return int(response.status), parsed, elapsed, response_headers
    except urllib.error.HTTPError as exc:
        elapsed = (time.perf_counter() - started) * 1000.0
        raw = exc.read()
        try:
            parsed = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            parsed = {}
        return int(exc.code), parsed, elapsed, {}


def model_ids_from_payload(payload: Any) -> list[str]:
    items: Any = payload
    if isinstance(payload, dict):
        items = payload.get("data", [])
    if not isinstance(items, list):
        return []
    result: list[str] = []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            result.append(item["id"])
        elif isinstance(item, str):
            result.append(item)
    return result


def looks_chat_capable(model_id: str) -> bool:
    lowered = model_id.lower()
    blocked = (
        "whisper",
        "guard",
        "orpheus",
        "tts",
        "embedding",
        "rerank",
        "image",
        "video",
        "speech",
    )
    return not any(token in lowered for token in blocked)


def choose_model(provider: str, model_ids: list[str]) -> str | None:
    config = PROVIDERS[provider]
    for preferred in config["preferred"]:
        if provider == 'openrouter' and preferred == "openrouter/free":
            return preferred
        if preferred in model_ids:
            return preferred
    for model_id in model_ids:
        if looks_chat_capable(model_id):
            return model_id
    return None


def extract_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    if not isinstance(first, dict):
        return ""
    message = first.get("message")
    if isinstance(message, dict) and isinstance(message.get("content"), str):
        return message["content"]
    if isinstance(first.get("text"), str):
        return first["text"]
    return ""


def quality_score(text: str) -> float:
    normalized = " ".join(text.strip().lower().split())
    score = 0.0
    if "372" in normalized:
        score += 0.55
    if "olá" in normalized or "ola" in normalized:
        score += 0.35
    if len(normalized) <= 160:
        score += 0.10
    return round(min(score, 1.0), 6)


def safe_usage(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return {}
    allowed = ['prompt_tokens', 'completion_tokens', 'total_tokens', 'cost']
    clean: dict[str, Any] = {}
    for key in allowed:
        value = usage.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            clean[key] = value
    return clean


def benchmark_local_ollama() -> dict[str, Any]:
    base = {
        "provider": "ollama",
        "local": True,
        "authorized": True,
        "inference_executed": False,
        "status": "skipped",
        "observed_at": utc_now(),
    }
    if not eligible_from_qualification("ollama", local=True):
        base["reason"] = "qualification_not_local_ready"
        return base

    try:
        status, tags, catalog_ms, _ = http_json("http://127.0.0.1:11434/api/tags", timeout=5.0)
        if status != 200 or not isinstance(tags, dict):
            base.update({"status": "catalog_failed", "http_status": status})
            return base
        models = tags.get("models")
        model_ids = []
        if isinstance(models, list):
            for item in models:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    model_ids.append(item["name"])
        preferred = ("qwen3.5:2b", "qwen3:latest")
        model = next((m for m in preferred if m in model_ids), model_ids[0] if model_ids else None)
        if not model:
            base.update({"status": "no_model", "catalog_latency_ms": round(catalog_ms, 3)})
            return base

        payload = {
            "model": model,
            "messages": [{"role": "user", "content": BENCHMARK_PROMPT}],
            "stream": False,
            "think": False,
            "options": {"temperature": 0, "num_predict": MAX_OUTPUT_TOKENS},
        }
        status, data, latency_ms, _ = http_json(
            "http://127.0.0.1:11434/api/chat",
            method="POST",
            payload=payload,
            timeout=90.0,
        )
        if status >= 400:
            payload.pop("think", None)
            status, data, latency_ms, _ = http_json(
                "http://127.0.0.1:11434/api/chat",
                method="POST",
                payload=payload,
                timeout=90.0,
            )
        text = ""
        if isinstance(data, dict):
            message = data.get("message")
            if isinstance(message, dict) and isinstance(message.get("content"), str):
                text = message["content"]
        base.update(
            {
                "inference_executed": status == 200,
                "status": "benchmarked" if status == 200 else "failed",
                "http_status": status,
                "model": model,
                "latency_ms": round(latency_ms, 3),
                "catalog_latency_ms": round(catalog_ms, 3),
                "quality_score": quality_score(text) if status == 200 else 0.0,
                "response_chars": len(text),
                "response_sha256": sha256(text.encode("utf-8")).hexdigest() if text else None,
                "prompt_sha256": PROMPT_SHA256,
                "max_output_tokens": MAX_OUTPUT_TOKENS,
                "estimated_cost_usd": 0.0,
            }
        )
        if isinstance(data, dict):
            for source_key, target_key in (
                ("prompt_eval_count", "prompt_tokens"),
                ("eval_count", "completion_tokens"),
                ("total_duration", "ollama_total_duration_ns"),
                ("eval_duration", "ollama_eval_duration_ns"),
            ):
                value = data.get(source_key)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    base[target_key] = value
        return base
    except Exception as exc:
        base.update({"status": "failed", "error": f"{type(exc).__name__}: {exc}"})
        return redact(base)


def benchmark_remote_provider(provider: str) -> dict[str, Any]:
    config = PROVIDERS[provider]
    base = {
        "provider": provider,
        "local": False,
        "authorized": True,
        "inference_executed": False,
        "status": "skipped",
        "observed_at": utc_now(),
    }
    if not eligible_from_qualification(provider):
        base["reason"] = "qualification_not_eligible"
        return base
    credential = os.environ.get(config["credential"], "").strip()
    if not credential:
        base["reason"] = "credential_missing_at_runtime"
        return base

    headers = {"Authorization": f"Bearer {credential}"}
    try:
        model_ids: list[str] = []
        if provider != 'openrouter':
            status, model_payload, model_latency_ms, _ = http_json(
                config["models_url"], headers=headers, timeout=20.0
            )
            if status != 200:
                base.update({"status": "catalog_failed", "http_status": status})
                return base
            model_ids = model_ids_from_payload(model_payload)
        else:
            model_latency_ms = 0.0
        model = choose_model(provider, model_ids)
        if not model:
            base.update({"status": "no_chat_model", "models_seen": len(model_ids)})
            return base

        payload = {
            "model": model,
            "messages": [{"role": "user", "content": BENCHMARK_PROMPT}],
            "temperature": 0,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "stream": False,
        }
        status, data, latency_ms, _ = http_json(
            config["chat_url"],
            method="POST",
            headers=headers,
            payload=payload,
            timeout=60.0,
        )
        text = extract_text(data)
        usage = safe_usage(data)
        estimated_cost = usage.get("cost") if isinstance(usage.get("cost"), (int, float)) else None
        base.update(
            {
                "inference_executed": status == 200,
                "status": "benchmarked" if status == 200 else "failed",
                "http_status": status,
                "model": model,
                "latency_ms": round(latency_ms, 3),
                "catalog_latency_ms": round(model_latency_ms, 3),
                "quality_score": quality_score(text) if status == 200 else 0.0,
                "response_chars": len(text),
                "response_sha256": sha256(text.encode("utf-8")).hexdigest() if text else None,
                "prompt_sha256": PROMPT_SHA256,
                "max_output_tokens": MAX_OUTPUT_TOKENS,
                "usage": usage,
                "estimated_cost_usd": estimated_cost,
            }
        )
        return redact(base)
    except Exception as exc:
        base.update({"status": "failed", "error": f"{type(exc).__name__}: {exc}"})
        return redact(base)


def benchmark_score(item: dict[str, Any]) -> float:
    if item.get("status") != "benchmarked":
        return 0.0
    quality = float(item.get("quality_score") or 0.0)
    latency = float(item.get("latency_ms") or 999999.0)
    speed = max(0.0, min(1.0, 1.0 - latency / 5000.0))
    local_bonus = 0.10 if item.get("local") else 0.0
    cost_bonus = 0.10 if item.get("estimated_cost_usd") == 0.0 else 0.0
    return round(min(1.0, quality * 0.60 + speed * 0.20 + local_bonus + cost_bonus), 6)


def build_report(mode: str, results: list[dict[str, Any]], credential_loader: dict[str, Any]) -> dict[str, Any]:
    for item in results:
        item["benchmark_score"] = benchmark_score(item)
    ranked = sorted(
        (
            {
                "provider": item.get("provider"),
                "model": item.get("model"),
                "status": item.get("status"),
                "benchmark_score": item.get("benchmark_score", 0.0),
                "quality_score": item.get("quality_score", 0.0),
                "latency_ms": item.get("latency_ms"),
                "local": bool(item.get("local")),
                "estimated_cost_usd": item.get("estimated_cost_usd"),
            }
            for item in results
            if item.get("status") == "benchmarked"
        ),
        key=lambda row: float(row.get("benchmark_score") or 0.0),
        reverse=True,
    )
    return {
        "version": VERSION,
        "mode": mode,
        "observed_at": utc_now(),
        "qualification_report": str(QUALIFICATION_REPORT),
        "prompt_sha256": PROMPT_SHA256,
        "prompt_persisted": False,
        "response_text_persisted": False,
        "results": results,
        "ranked": ranked,
        "deferred": [
            {"provider": name, "reason": "cost_or_route_not_proven_for_r32"}
            for name in DEFERRED_REMOTE
        ],
        "excluded": [
            {"provider": name, "reason": "not_qualified_or_not_available"}
            for name in NEVER_BENCHMARK
        ],
        "safety": {
            "automatic_remote_inference": False,
            "remote_authorization_required": True,
            "max_remote_providers": MAX_REMOTE_PROVIDERS,
            "max_output_tokens_per_request": MAX_OUTPUT_TOKENS,
            "billable_search_executed": False,
            "remote_gpu_execution": False,
            "secret_values_persisted_in_report": False,
            "prompt_text_persisted": False,
            "response_text_persisted": False,
        },
        "credential_loader": credential_loader,
    }


def export_broker_evidence(report: dict[str, Any]) -> None:
    evidence = {
        "version": VERSION,
        "observed_at": report.get("observed_at"),
        "source": "resource_benchmark_r32",
        "ranked": report.get("ranked", []),
        "safety": report.get("safety", {}),
    }
    atomic_json_write(BROKER_EVIDENCE, evidence)


def run_local() -> dict[str, Any]:
    credential_loader = load_credentials()
    result = benchmark_local_ollama()
    report = build_report("local_only", [result], credential_loader)
    atomic_json_write(REPORT, report)
    export_broker_evidence(report)
    return report


def run_remote(authorize: str) -> dict[str, Any]:
    if authorize != REMOTE_AUTH_PHRASE:
        raise PermissionError("remote benchmark requires explicit authorization phrase")
    credential_loader = load_credentials()
    results: list[dict[str, Any]] = []
    for provider in REMOTE_PROVIDER_ORDER[:MAX_REMOTE_PROVIDERS]:
        if eligible_from_qualification(provider):
            results.append(benchmark_remote_provider(provider))
    report = build_report("remote_controlled", results, credential_loader)
    atomic_json_write(REPORT, report)
    export_broker_evidence(report)
    return report


def status_summary(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": report.get("version"),
        "mode": report.get("mode"),
        "observed_at": report.get("observed_at"),
        "ranked": report.get("ranked", []),
        "safety": report.get("safety", {}),
        "report": str(REPORT),
        "broker_evidence": str(BROKER_EVIDENCE),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NovelFinder Resource Benchmark R3.2")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--remote", action="store_true")
    parser.add_argument("--authorize", default="")
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)

    if args.status:
        print(json.dumps(status_summary(load_json(REPORT)), ensure_ascii=False, indent=2))
        return 0
    if args.local == args.remote:
        parser.error("choose exactly one of --local or --remote")
    report = run_local() if args.local else run_remote(args.authorize)
    print(json.dumps(status_summary(report), ensure_ascii=False, indent=2))
    print("RESOURCE_BENCHMARK_R32=OK")
    print("MODE=" + str(report.get("mode")))
    print("PROMPT_TEXT_PERSISTED=NAO")
    print("RESPONSE_TEXT_PERSISTED=NAO")
    print("BILLABLE_SEARCH_EXECUTED=NAO")
    print("REMOTE_GPU_EXECUTION=NAO")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
