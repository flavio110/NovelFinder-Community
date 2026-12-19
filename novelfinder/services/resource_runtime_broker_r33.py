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
import sys
import time
import urllib.error
import urllib.request

VERSION = "3.3"
ROOT = derive_project_root()
DIAG = ROOT / "data" / "diagnostics"
SETTINGS = ROOT / "data" / "settings"
R31_REPORT = DIAG / "resource_provider_qualification_r31.json"
R32_REPORT = DIAG / "resource_provider_benchmark_r32.json"
POLICY_PATH = policy_dynamic_value('dyn_102451c9e0b2dcdf2bb65df2', SETTINGS / "resource_runtime_broker_r33.json")
REPORT_PATH = DIAG / "resource_runtime_broker_r33.json"

MIN_LOCAL_QUALITY = 0.55
MIN_LOCAL_BENCHMARK_SCORE = 0.50
LOCAL_MAX_OUTPUT_TOKENS = 512
REMOTE_EXCLUDED = {"together", "exa", "lmstudio"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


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


def r31_provider_map(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    providers = policy_dynamic_value('dyn_87b2dc4eb66e558f4f65e0f0', report.get("providers"))
    if not isinstance(providers, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for item in providers:
        if isinstance(item, dict) and isinstance(item.get("provider"), str):
            result[item["provider"]] = item
    return result


def r32_safety_ok(report: dict[str, Any]) -> bool:
    safety = report.get("safety")
    if not isinstance(safety, dict):
        return False
    forbidden_true = (
        "automatic_remote_inference",
        "billable_search_executed",
        "remote_gpu_execution",
        "secret_values_persisted_in_report",
        "prompt_text_persisted",
        "response_text_persisted",
    )
    return not any(bool(safety.get(key)) for key in forbidden_true)


def local_benchmark(report: dict[str, Any]) -> dict[str, Any]:
    results = report.get("results")
    if not isinstance(results, list):
        return {}
    for item in results:
        if isinstance(item, dict) and item.get("provider") == "ollama" and bool(item.get("local")):
            return item
    return {}


def remote_candidates(r31: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for name, item in r31_provider_map(r31).items():
        if name in REMOTE_EXCLUDED or bool(item.get("local")):
            continue
        if item.get("status") != "qualified" or not bool(item.get("auth_verified")):
            continue
        candidates.append(
            {
                "provider": name,
                "qualification_score": float(item.get("qualification_score") or 0.0),
                "manual_authorization_required": True,
                "automatic_use": False,
                "automatic_spend": False,
            }
        )
    candidates.sort(key=lambda row: row["qualification_score"], reverse=True)
    return candidates


def evaluate_policy(*, persist: bool = True) -> dict[str, Any]:
    r31 = load_json(R31_REPORT)
    r32 = load_json(R32_REPORT)
    providers = policy_dynamic_value('dyn_0432272b638e6d2363d0a345', r31_provider_map(r31))
    ollama_q = providers.get("ollama", {})
    bench = local_benchmark(r32)

    reasons: list[str] = []
    r31_ok = r31.get("version") == "3.1" and ollama_q.get("status") == "local_ready"
    if not r31_ok:
        reasons.append("r31_ollama_not_local_ready")

    r32_ok = r32.get("version") == "3.2" and r32_safety_ok(r32)
    if not r32_ok:
        reasons.append("r32_missing_invalid_or_unsafe")

    benchmarked = bench.get("status") == "benchmarked" and bool(bench.get("inference_executed"))
    if not benchmarked:
        reasons.append("local_benchmark_not_proven")

    quality = float(bench.get("quality_score") or 0.0)
    score = float(bench.get("benchmark_score") or 0.0)
    cost = bench.get("estimated_cost_usd")
    if benchmarked and quality < MIN_LOCAL_QUALITY:
        reasons.append("local_quality_below_gate")
    if benchmarked and score < MIN_LOCAL_BENCHMARK_SCORE:
        reasons.append("local_benchmark_score_below_gate")
    if benchmarked and cost != 0.0:
        reasons.append("local_zero_cost_not_proven")

    model = str(bench.get("model") or "").strip() if benchmarked else ""
    if benchmarked and not model:
        reasons.append("local_model_missing")

    promoted = not reasons
    state = "active_local" if promoted else "waiting_evidence"
    policy = {
        "version": VERSION,
        "evaluated_at": utc_now(),
        "state": state,
        "primary": {
            "provider": "ollama" if promoted else None,
            "model": model if promoted else None,
            "automatic_local_inference": promoted,
            "max_output_tokens": LOCAL_MAX_OUTPUT_TOKENS,
        },
        "promotion": {
            "promoted": promoted,
            "quality_score": quality,
            "benchmark_score": score,
            "estimated_cost_usd": cost,
            "minimum_quality": MIN_LOCAL_QUALITY,
            "minimum_benchmark_score": MIN_LOCAL_BENCHMARK_SCORE,
            "reasons": reasons,
        },
        "remote_candidates": remote_candidates(r31),
        "remote_policy": {
            "automatic_remote_inference": False,
            "manual_authorization_required": True,
            "automatic_spend": False,
            "billable_search_automatic": False,
            "remote_gpu_execution": False,
        },
        "privacy": {
            "prompt_persistence": False,
            "response_persistence": False,
            "secret_persistence": False,
        },
        "evidence": {
            "r31_report": str(R31_REPORT),
            "r31_sha256": sha256_file(R31_REPORT),
            "r32_report": str(R32_REPORT),
            "r32_sha256": sha256_file(R32_REPORT),
        },
    }
    report = {
        "version": VERSION,
        "observed_at": policy["evaluated_at"],
        "policy_state": state,
        "local_promoted": promoted,
        "primary_provider": policy["primary"]["provider"],
        "primary_model": policy["primary"]["model"],
        "remote_candidate_count": len(policy["remote_candidates"]),
        "remote_candidates": [row["provider"] for row in policy["remote_candidates"]],
        "reasons": reasons,
        "safety": {
            "automatic_spend": False,
            "automatic_remote_inference": False,
            "billable_search_automatic": False,
            "remote_gpu_execution": False,
            "prompt_text_persisted": False,
            "response_text_persisted": False,
            "secret_values_persisted": False,
        },
        "evidence": policy["evidence"],
    }
    if persist:
        atomic_json_write(POLICY_PATH, policy)
        atomic_json_write(REPORT_PATH, report)
    return policy


def load_policy() -> dict[str, Any]:
    policy = policy_dynamic_value('dyn_04af3c1beeacddf8ec4456b9', load_json(POLICY_PATH))
    if policy.get("version") != policy_dynamic_value('dyn_1f11956d49b9c4ae689df481', VERSION):
        return evaluate_policy(persist=True)
    current_r31 = sha256_file(R31_REPORT)
    current_r32 = sha256_file(R32_REPORT)
    evidence = policy.get("evidence") if isinstance(policy.get("evidence"), dict) else {}
    if evidence.get("r31_sha256") != current_r31 or evidence.get("r32_sha256") != current_r32:
        return evaluate_policy(persist=True)
    return policy


def route_request(task: str = "research") -> dict[str, Any]:
    policy = policy_dynamic_value('dyn_4e931caef5742f662faebf49', load_policy())
    primary = policy.get("primary") if isinstance(policy.get("primary"), dict) else {}
    if policy.get("state") == "active_local" and primary.get("provider") == "ollama":
        return {
            "status": "ready",
            "task": str(task),
            "provider": "ollama",
            "model": primary.get("model"),
            "local": True,
            "automatic": True,
            "cost_ceiling_usd": 0.0,
        }
    return {
        "status": "manual_review_required",
        "task": str(task),
        "provider": None,
        "model": None,
        "local": False,
        "automatic": False,
        "remote_candidates": [
            row.get("provider")
            for row in policy.get("remote_candidates", [])
            if isinstance(row, dict)
        ],
    }


def _http_json(url: str, payload: dict[str, Any], timeout: float = 2.0) -> tuple[int, Any, float]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Accept": "application/json", "Content-Type": "application/json", "User-Agent": "NovelFinder-R3.3"},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            elapsed = (time.perf_counter() - started) * 1000.0
            try:
                data = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                data = {}
            return int(response.status), data, elapsed
    except urllib.error.HTTPError as exc:
        elapsed = (time.perf_counter() - started) * 1000.0
        try:
            data = json.loads(exc.read().decode("utf-8", errors="replace"))
        except Exception:
            data = {}
        return int(exc.code), data, elapsed


def local_chat(prompt: str, *, max_output_tokens: int = 256, persist_metrics: bool = True) -> dict[str, Any]:
    route = route_request("local_chat")
    if route.get("status") != "ready" or route.get("provider") != "ollama":
        raise RuntimeError("R3.3 local route is not promoted")
    text_prompt = str(prompt)
    if not text_prompt.strip():
        raise ValueError("prompt is empty")
    limit = max(1, min(int(max_output_tokens), LOCAL_MAX_OUTPUT_TOKENS))
    payload = {
        "model": route["model"],
        "messages": [{"role": "user", "content": text_prompt}],
        "stream": False,
        "think": False,
        "options": {"temperature": 0, "num_predict": limit},
    }
    status, data, latency_ms = _http_json("http://127.0.0.1:11434/api/chat", payload)
    if status >= 400:
        payload.pop("think", None)
        status, data, latency_ms = _http_json("http://127.0.0.1:11434/api/chat", payload)
    text = ""
    if isinstance(data, dict):
        message = data.get("message")
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            text = message["content"]
    result = {
        "provider": "ollama",
        "model": route.get("model"),
        "status": "ok" if status == 200 else "failed",
        "http_status": status,
        "latency_ms": round(latency_ms, 3),
        "max_output_tokens": limit,
        "response": text,
    }
    if persist_metrics:
        metrics = {
            "version": VERSION,
            "observed_at": utc_now(),
            "provider": "ollama",
            "model": route.get("model"),
            "status": result["status"],
            "http_status": status,
            "latency_ms": result["latency_ms"],
            "max_output_tokens": limit,
            "prompt_sha256": sha256(text_prompt.encode("utf-8")).hexdigest(),
            "response_sha256": sha256(text.encode("utf-8")).hexdigest() if text else None,
            "response_chars": len(text),
            "prompt_text_persisted": False,
            "response_text_persisted": False,
            "estimated_cost_usd": 0.0,
        }
        atomic_json_write(DIAG / "resource_runtime_broker_r33_last_local_call.json", metrics)
    return result


def status_summary() -> dict[str, Any]:
    policy = policy_dynamic_value('dyn_7d78f4f86e6b0a5b2c07d6f6', load_policy())
    return {
        "version": policy.get("version"),
        "state": policy.get("state"),
        "primary": policy.get("primary"),
        "promotion": policy.get("promotion"),
        "remote_candidates": policy.get("remote_candidates"),
        "remote_policy": policy.get("remote_policy"),
        "privacy": policy.get("privacy"),
        "evidence": policy.get("evidence"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evaluate", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--route", default=None)
    parser.add_argument("--smoke-local", action="store_true")
    args = parser.parse_args(argv)

    if args.evaluate:
        payload = evaluate_policy(persist=True)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print("RESOURCE_RUNTIME_BROKER_R33=EVALUATED")
        print("LOCAL_PROMOTED=" + ("SIM" if payload.get("state") == "active_local" else "NAO"))
        print("REMOTE_AUTOMATICO=NAO")
        print("GASTO_AUTOMATICO=NAO")
        return 0 if payload.get("state") == "active_local" else 20

    if args.status:
        print(json.dumps(status_summary(), ensure_ascii=False, indent=2))
        return 0

    if args.route is not None:
        print(json.dumps(route_request(args.route), ensure_ascii=False, indent=2))
        return 0

    if args.smoke_local:
        result = local_chat("Responda apenas com R33_OK.", max_output_tokens=16, persist_metrics=True)
        safe = {key: value for key, value in result.items() if key != "response"}
        safe["response_matches_expected"] = result.get("response", "").strip().upper().startswith("R33_OK")
        print(json.dumps(safe, ensure_ascii=False, indent=2))
        print("R33_LOCAL_SMOKE=" + ("OK" if result.get("status") == "ok" else "FAIL"))
        print("PROMPT_TEXT_PERSISTED=NAO")
        print("RESPONSE_TEXT_PERSISTED=NAO")
        return 0 if result.get("status") == "ok" else 21

    print(json.dumps(status_summary(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
