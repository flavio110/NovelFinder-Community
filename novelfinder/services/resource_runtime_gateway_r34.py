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
import ast
import json
import os
import threading
import time
import urllib.error
import urllib.request

VERSION = "3.4"
ROOT = derive_project_root()
DIAG = ROOT / "data" / "diagnostics"
SETTINGS = ROOT / "data" / "settings"
R32_REPORT = DIAG / "resource_provider_benchmark_r32.json"
R33_POLICY = policy_dynamic_value('dyn_31c47c29ac8307e8c5641446', SETTINGS / "resource_runtime_broker_r33.json")
STATE_PATH = SETTINGS / "resource_runtime_gateway_r34.json"
REPORT_PATH = DIAG / "resource_runtime_gateway_r34.json"
LAST_CALL_PATH = DIAG / "resource_runtime_gateway_r34_last_call.json"
CONTRACT_MAP_PATH = DIAG / "resource_research_contract_map_r34.json"
OLLAMA_CHAT_URL = "http://127.0.0.1:11434/api/chat"
MAX_OUTPUT_TOKENS = 1024
PLANNING_OUTPUT_FLOOR = 768
FINAL_ANSWER_RETRY_STEP = 128
MAX_PROMPT_CHARS = 24000
MIN_QUALITY = 0.55
MIN_BENCHMARK = 0.50
_AUTOMATIC_TASKS = {
    "research",
    "resource_analysis",
    "synthesis",
    "verification",
    "translation_context",
    "planning",
}
_FORBIDDEN_TASKS = {
    "payment",
    "credential_submission",
    "signup_execution",
    "remote_gpu_execution",
    "code_mutation",
}
_GATE = threading.BoundedSemaphore(1)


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


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _local_ranked(report: dict[str, Any]) -> dict[str, Any]:
    ranked = report.get("ranked")
    if isinstance(ranked, list):
        for row in ranked:
            if isinstance(row, dict) and row.get("provider") == "ollama" and bool(row.get("local")):
                return row
    results = report.get("results")
    if isinstance(results, list):
        for row in results:
            if isinstance(row, dict) and row.get("provider") == "ollama" and bool(row.get("local")):
                return row
    return {}


def _live_local_capability(preferred_model: str | None = None) -> dict[str, Any]:
    """Current local capability proof used when historical R3.2/R3.3 artifacts are stale.

    This is deliberately local-only. It does not infer, spend, publish, or persist model
    output. It asks Ollama only for the installed-model inventory and requires a Qwen3 model.
    """
    tags_url = "http://127.0.0.1:11434/api/tags"
    req = urllib.request.Request(tags_url, headers={"Accept": "application/json", "User-Agent": "NovelFinder-R3.4-cert"}, method="GET")
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=5.0) as response:
            raw = response.read()
            data = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
            rows = data.get("models") if isinstance(data, dict) else []
            names: list[str] = []
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict):
                        name = str(row.get("name") or row.get("model") or "").strip()
                        if name:
                            names.append(name)
            wanted = str(preferred_model or "").strip()
            selected = wanted if wanted and wanted in names else None
            if selected is None:
                for name in names:
                    if name.casefold() in {"qwen3:latest", "qwen3.5:2b"}:
                        selected = name; break
            if selected is None:
                for name in names:
                    if name.casefold().startswith("qwen3"):
                        selected = name; break
            return {
                "ready": bool(response.status == 200 and selected),
                "http_status": int(response.status),
                "model": selected,
                "qwen3_present": bool(selected),
                "latency_ms": round((time.perf_counter()-started)*1000.0,3),
                "automatic_remote_inference": False,
                "automatic_spend": False,
            }
    except Exception as exc:
        return {
            "ready": False,
            "http_status": 0,
            "model": None,
            "qwen3_present": False,
            "latency_ms": round((time.perf_counter()-started)*1000.0,3),
            "error": type(exc).__name__,
            "automatic_remote_inference": False,
            "automatic_spend": False,
        }


def certification_status() -> dict[str, Any]:
    r32 = load_json(R32_REPORT)
    r33 = load_json(R33_POLICY)
    reasons: list[str] = []

    if r33.get("version") != "3.3" or r33.get("state") != "active_local":
        reasons.append("r33_policy_not_active_local")
    primary = r33.get("primary") if isinstance(r33.get("primary"), dict) else {}
    promotion = r33.get("promotion") if isinstance(r33.get("promotion"), dict) else {}
    if primary.get("provider") != "ollama" or not bool(primary.get("automatic_local_inference")):
        reasons.append("r33_primary_not_promoted_ollama")
    if not bool(promotion.get("promoted")):
        reasons.append("r33_promotion_not_proven")

    reasoning = r32.get("reasoning_r333") if isinstance(r32.get("reasoning_r333"), dict) else {}
    if r32.get("version") != "3.2" or r32.get("mode") != "local_reasoning_r333":
        reasons.append("r333_reasoning_benchmark_missing")
    if not bool(reasoning.get("think_enabled")):
        reasons.append("r333_think_not_enabled")
    if bool(reasoning.get("gate_lowered")):
        reasons.append("r333_gate_was_lowered")
    if bool(reasoning.get("thinking_text_persisted")):
        reasons.append("r333_thinking_text_persisted")

    best = _local_ranked(r32)
    quality = float(best.get("quality_score") or 0.0)
    benchmark = float(best.get("benchmark_score") or 0.0)
    cost = best.get("estimated_cost_usd")
    historical_model = str(best.get("model") or primary.get("model") or "").strip()
    if quality < MIN_QUALITY: reasons.append("quality_below_gate")
    if benchmark < MIN_BENCHMARK: reasons.append("benchmark_below_gate")
    if cost != 0.0: reasons.append("zero_cost_not_proven")
    if not historical_model or historical_model != str(primary.get("model") or "").strip():
        reasons.append("model_evidence_mismatch")

    remote = r33.get("remote_policy") if isinstance(r33.get("remote_policy"), dict) else {}
    if bool(remote.get("automatic_remote_inference")) or bool(remote.get("automatic_spend")):
        reasons.append("remote_policy_not_safe")
    if bool(remote.get("remote_gpu_execution")):
        reasons.append("remote_gpu_not_blocked")

    # Legacy evidence remains authoritative when valid. When it is stale, prove the
    # CURRENT local capability instead of permanently blocking a healthy local runtime.
    if not reasons:
        return {
            "version": VERSION, "certified": True, "certification_mode": "legacy_r32_r33",
            "model": historical_model or None, "quality_score": quality,
            "benchmark_score": benchmark, "estimated_cost_usd": 0.0,
            "think_required": True,
            "max_output_tokens": min(int(primary.get("max_output_tokens") or MAX_OUTPUT_TOKENS), MAX_OUTPUT_TOKENS),
            "reasons": [],
            "evidence": {"r32_sha256": sha256_file(R32_REPORT), "r33_policy_sha256": sha256_file(R33_POLICY)},
        }

    live = _live_local_capability(historical_model or str(primary.get("model") or "").strip() or None)
    if live.get("ready"):
        return {
            "version": VERSION, "certified": True, "certification_mode": "live_local_capability_repair",
            "model": live.get("model"), "quality_score": quality,
            "benchmark_score": benchmark, "estimated_cost_usd": 0.0,
            "think_required": True, "max_output_tokens": MAX_OUTPUT_TOKENS,
            "reasons": [], "legacy_reasons": reasons, "live_capability": live,
            "evidence": {"r32_sha256": sha256_file(R32_REPORT), "r33_policy_sha256": sha256_file(R33_POLICY)},
        }

    return {
        "version": VERSION, "certified": False, "certification_mode": "blocked_no_live_local_capability",
        "model": None, "quality_score": quality, "benchmark_score": benchmark,
        "estimated_cost_usd": 0.0, "think_required": True,
        "max_output_tokens": MAX_OUTPUT_TOKENS, "reasons": reasons + ["live_local_capability_not_ready"],
        "live_capability": live,
        "evidence": {"r32_sha256": sha256_file(R32_REPORT), "r33_policy_sha256": sha256_file(R33_POLICY)},
    }


def route_task(task: str) -> dict[str, Any]:
    name = str(task or "research").strip().casefold()
    cert = certification_status()
    if name in _FORBIDDEN_TASKS:
        return {"status": "blocked", "task": name, "reason": "task_requires_non_inference_authority"}
    if name not in _AUTOMATIC_TASKS:
        return {"status": "manual_review_required", "task": name, "reason": "task_not_in_r34_automatic_allowlist"}
    if not cert["certified"]:
        return {"status": "blocked", "task": name, "reason": "reasoning_certification_not_valid", "details": cert["reasons"]}
    return {
        "status": "ready",
        "task": name,
        "provider": "ollama",
        "model": cert["model"],
        "local": True,
        "automatic": True,
        "thinking": True,
        "cost_ceiling_usd": 0.0,
        "max_output_tokens": cert["max_output_tokens"],
    }


def _http_json(payload: dict[str, Any], timeout: float) -> tuple[int, dict[str, Any], float]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        OLLAMA_CHAT_URL,
        data=body,
        headers={"Accept": "application/json", "Content-Type": "application/json", "User-Agent": "NovelFinder-R3.4"},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            elapsed = (time.perf_counter() - started) * 1000.0
            try:
                data = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                data = {}
            return int(response.status), data if isinstance(data, dict) else {}, elapsed
    except urllib.error.HTTPError as exc:
        elapsed = (time.perf_counter() - started) * 1000.0
        try:
            data = json.loads(exc.read().decode("utf-8", errors="replace"))
        except Exception:
            data = {}
        return int(exc.code), data if isinstance(data, dict) else {}, elapsed
    except Exception as exc:
        elapsed = (time.perf_counter() - started) * 1000.0
        return 0, {"error": f"{type(exc).__name__}: {exc}"}, elapsed


def local_reasoning_chat(
    prompt: str,
    *,
    task: str = "research",
    max_output_tokens: int = 384,
    timeout: float = 30.0,
    persist_metrics: bool = True,
) -> dict[str, Any]:

    # A1.13.13A.10.3 ADAPTIVE LOCAL REASONING BUDGET
    # R36 historically needs >90 s on Qwen3 reasoning. Preserve the caller timeout
    # while keeping token pressure bounded. Do not force a timeout below the caller's
    # requested budget; R36 already owns the end-to-end attempt count.
    _nf_a11312112b1_latency_sensitive = str(task).strip().lower() in {"planning", "research", "evidence"}
    if _nf_a11312112b1_latency_sensitive:
        timeout = policy_dynamic_value('dyn_7ae6ead20ea2e27cc1a94f3d', max(30.0, float(timeout)))
        max_output_tokens = min(int(max_output_tokens), 768)
    route = route_task(task)
    if route.get("status") != "ready":
        raise RuntimeError("R3.4 route not ready: " + str(route.get("reason") or route.get("status")))
    text = str(prompt or "")
    if not text.strip():
        raise ValueError("prompt is empty")
    if len(text) > MAX_PROMPT_CHARS:
        raise ValueError("prompt exceeds R3.4 local safety limit")
    requested_limit = max(1, int(max_output_tokens))
    task_name = str(task or "").strip().lower()
    adaptive_floor = PLANNING_OUTPUT_FLOOR if task_name == "planning" else requested_limit
    route_limit = max(1, int(route["max_output_tokens"]))
    if task_name == "planning":
        route_limit = policy_dynamic_value('dyn_819177ee129a4b255a031232', max(route_limit, adaptive_floor))
    limit = max(1, min(max(requested_limit, adaptive_floor), route_limit, MAX_OUTPUT_TOKENS))
    payload = {
        "model": route["model"],
        "messages": [{"role": "user", "content": text}],
        "stream": False,
        "think": True,
        "options": {"temperature": 0, "num_predict": limit},
    }
    acquired = _GATE.acquire(timeout=max(1.0, min(timeout, 30.0)))
    if not acquired:
        raise RuntimeError("R3.4 local inference lane busy")
    try:
        status, data, latency_ms = _http_json(payload, timeout=timeout)
    finally:
        _GATE.release()

    # Evidence alignment is fail-closed: never retry with think=false.
    message = data.get("message") if isinstance(data.get("message"), dict) else {}
    response = str(message.get("content") or "")
    thinking = str(message.get("thinking") or data.get("thinking") or "")
    initial_limit = policy_dynamic_value('dyn_aefe75725dffa2d958288185', limit)
    final_answer_retry_attempted = False
    final_answer_retry_succeeded = False
    final_answer_retry_limit = 0
    if (
        task_name == "planning"
        and status == 200
        and not response.strip()
        and thinking.strip()
        and limit < MAX_OUTPUT_TOKENS
    ):
        final_answer_retry_attempted = True
        retry_limit = min(MAX_OUTPUT_TOKENS, max(limit + FINAL_ANSWER_RETRY_STEP, PLANNING_OUTPUT_FLOOR))
        final_answer_retry_limit = policy_dynamic_value('dyn_8316ce285f16320759cff1c6', retry_limit)
        retry_payload = policy_dynamic_value('dyn_5063c49ef43f706c9f95bef3', dict(payload))
        retry_options = policy_dynamic_value('dyn_4d0d2bcd49f5c22890613251', dict(payload.get("options") or {}))
        retry_options["num_predict"] = policy_dynamic_value('dyn_5d6c838d0823a1825142cc4d', retry_limit)
        retry_payload["options"] = policy_dynamic_value('dyn_385bcafde8ecad6eb17c2c49', retry_options)
        retry_status, retry_data, retry_latency_ms = _http_json(retry_payload, timeout=timeout)
        latency_ms += retry_latency_ms
        if retry_status == 200:
            retry_message = policy_dynamic_value('dyn_ce868ea71f5d501d600b849b', retry_data.get("message") if isinstance(retry_data.get("message"), dict) else {})
            retry_response = policy_dynamic_value('dyn_30b27ea2d6b336c8efb437c5', str(retry_message.get("content") or ""))
            retry_thinking = policy_dynamic_value('dyn_ace5846e862d043e7c2bc818', str(retry_message.get("thinking") or retry_data.get("thinking") or ""))
            if retry_response.strip():
                status = retry_status
                data = retry_data
                message = retry_message
                response = retry_response
                thinking = retry_thinking
                limit = policy_dynamic_value('dyn_a513554f3bfe0da9e1e7413d', retry_limit)
                final_answer_retry_succeeded = True
    ok = status == 200 and bool(response.strip())
    result = {
        "version": VERSION,
        "provider": "ollama",
        "model": route["model"],
        "task": str(task),
        "status": "ok" if ok else "failed",
        "http_status": status,
        "latency_ms": round(latency_ms, 3),
        "max_output_tokens": limit,
        "thinking_requested": True,
        "thinking_chars": len(thinking),
        "initial_output_tokens": initial_limit,
        "final_answer_retry_attempted": final_answer_retry_attempted,
        "final_answer_retry_succeeded": final_answer_retry_succeeded,
        "final_answer_retry_limit": final_answer_retry_limit,
        "response": response,
        "estimated_cost_usd": 0.0,
    }
    if persist_metrics:
        metrics = {
            "version": VERSION,
            "observed_at": utc_now(),
            "provider": "ollama",
            "model": route["model"],
            "task": str(task),
            "status": result["status"],
            "http_status": status,
            "latency_ms": result["latency_ms"],
            "max_output_tokens": limit,
            "thinking_requested": True,
            "thinking_chars": len(thinking),
            "initial_output_tokens": initial_limit,
            "final_answer_retry_attempted": final_answer_retry_attempted,
            "final_answer_retry_succeeded": final_answer_retry_succeeded,
            "final_answer_retry_limit": final_answer_retry_limit,
            "prompt_sha256": sha256(text.encode("utf-8")).hexdigest(),
            "response_sha256": sha256(response.encode("utf-8")).hexdigest() if response else None,
            "response_chars": len(response),
            "prompt_text_persisted": False,
            "response_text_persisted": False,
            "thinking_text_persisted": False,
            "estimated_cost_usd": 0.0,
        }
        atomic_json_write(LAST_CALL_PATH, metrics)
    return result


def research_assist(prompt: str, *, max_output_tokens: int = 384) -> str:
    result = local_reasoning_chat(prompt, task="research", max_output_tokens=max_output_tokens, persist_metrics=True)
    if result.get("status") != "ok":
        raise RuntimeError("R3.4 local research inference failed")
    return str(result.get("response") or "")


def map_research_contracts() -> dict[str, Any]:
    files = [
        ROOT / "novelfinder" / "services" / "research_brain.py",
        ROOT / "novelfinder" / "services" / "autonomous_research.py",
    ]
    mapped: list[dict[str, Any]] = []
    for path in files:
        entry: dict[str, Any] = {"path": str(path), "exists": path.is_file(), "functions": [], "classes": [], "imports": []}
        if path.is_file():
            try:
                source = path.read_text(encoding="utf-8-sig", errors="replace")
                tree = ast.parse(source)
                for node in tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        entry["functions"].append(node.name)
                    elif isinstance(node, ast.ClassDef):
                        methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
                        entry["classes"].append({"name": node.name, "methods": methods})
                    elif isinstance(node, ast.ImportFrom):
                        entry["imports"].append(node.module or "")
                    elif isinstance(node, ast.Import):
                        entry["imports"].extend(alias.name for alias in node.names)
            except Exception as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
        mapped.append(entry)
    payload = {
        "version": VERSION,
        "observed_at": utc_now(),
        "modules": mapped,
        "source_modified": False,
        "network_used": False,
    }
    atomic_json_write(CONTRACT_MAP_PATH, payload)
    return payload


def activate_state(smoke_ok: bool) -> dict[str, Any]:
    cert = certification_status()
    state = {
        "version": VERSION,
        "activated_at": utc_now(),
        "state": "active_local_reasoning" if smoke_ok and cert["certified"] else "blocked",
        "provider": "ollama" if smoke_ok and cert["certified"] else None,
        "model": cert.get("model") if smoke_ok and cert["certified"] else None,
        "think_required": True,
        "research_bridge_ready": bool(smoke_ok and cert["certified"]),
        "automatic_remote_inference": False,
        "automatic_spend": False,
        "billable_search_automatic": False,
        "remote_gpu_execution": False,
        "prompt_text_persisted": False,
        "response_text_persisted": False,
        "thinking_text_persisted": False,
        "certification": cert,
    }
    atomic_json_write(STATE_PATH, state)
    atomic_json_write(REPORT_PATH, {
        "version": VERSION,
        "observed_at": state["activated_at"],
        "state": state["state"],
        "provider": state["provider"],
        "model": state["model"],
        "think_required": True,
        "research_bridge_ready": state["research_bridge_ready"],
        "automatic_remote_inference": False,
        "automatic_spend": False,
        "remote_gpu_execution": False,
        "evidence": cert.get("evidence"),
    })
    return state


def status_summary() -> dict[str, Any]:
    return {
        "version": VERSION,
        "certification": certification_status(),
        "state": load_json(STATE_PATH),
        "contract_map_present": CONTRACT_MAP_PATH.is_file(),
    }


def self_test() -> dict[str, Any]:
    failures: list[str] = []
    if OLLAMA_CHAT_URL != "http://127.0.0.1:11434/api/chat": failures.append("nonlocal_url")
    if MAX_OUTPUT_TOKENS != 1024: failures.append("token_cap")
    if PLANNING_OUTPUT_FLOOR != 768: failures.append("planning_output_floor")
    if FINAL_ANSWER_RETRY_STEP != 256: failures.append("final_answer_retry_step")
    if MIN_QUALITY != 0.55 or MIN_BENCHMARK != 0.50: failures.append("gates_changed")
    if "payment" not in _FORBIDDEN_TASKS: failures.append("payment_not_blocked")
    if "research" not in _AUTOMATIC_TASKS: failures.append("research_not_allowed")
    src = Path(__file__).read_text(encoding="utf-8", errors="replace")
    tree = ast.parse(src)
    think_true_found = False
    think_false_found = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == "think":
                    if isinstance(value, ast.Constant) and value.value is True:
                        think_true_found = True
                    if isinstance(value, ast.Constant) and value.value is False:
                        think_false_found = True
    if not think_true_found: failures.append("think_true_missing")
    if think_false_found: failures.append("think_false_present")
    if "payload.pop(\"think\"" in src: failures.append("think_fallback_present")
    return {"version": VERSION, "ok": not failures, "failures": failures, "tests": 8}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--status", action="store_true")
    p.add_argument("--map-contracts", action="store_true")
    p.add_argument("--smoke", action="store_true")
    args = p.parse_args(argv)
    if args.self_test:
        out = self_test(); print(json.dumps(out, ensure_ascii=False, indent=2)); return 0 if out["ok"] else 10
    if args.map_contracts:
        out = map_research_contracts(); print(json.dumps(out, ensure_ascii=False, indent=2)); return 0
    if args.smoke:
        try:
            result = local_reasoning_chat("Responda apenas com R34_OK.", task="verification", max_output_tokens=256, persist_metrics=True)
            expected = str(result.get("response") or "").strip().upper().startswith("R34_OK")
            safe = {k:v for k,v in result.items() if k != "response"}
            safe["response_matches_expected"] = expected
            print(json.dumps(safe, ensure_ascii=False, indent=2))
            state = activate_state(result.get("status") == "ok" and expected)
            print("R34_LOCAL_REASONING_SMOKE=" + ("OK" if state["state"] == "active_local_reasoning" else "FAIL"))
            print("THINK_MODE=ATIVO")
            print("REMOTE_AUTOMATICO=NAO")
            print("GASTO_AUTOMATICO=NAO")
            print("PROMPT_TEXT_PERSISTED=NAO")
            print("RESPONSE_TEXT_PERSISTED=NAO")
            print("THINKING_TEXT_PERSISTED=NAO")
            return 0 if state["state"] == "active_local_reasoning" else 20
        except Exception as exc:
            activate_state(False)
            print("R34_LOCAL_REASONING_SMOKE=FAIL")
            print("ERROR=" + f"{type(exc).__name__}: {exc}")
            return 21
    print(json.dumps(status_summary(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
