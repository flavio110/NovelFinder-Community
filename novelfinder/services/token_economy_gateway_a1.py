from __future__ import annotations
from novelfinder.core.config import derive_project_root

import inspect
import json
import os
import time
from pathlib import Path
from typing import Any, Callable

import requests

from .token_economy_router_a1 import (
    DIRECT_MODELS,
    OPENROUTER_MODELS,
    RoutePlan,
    build_route_plan,
    estimate_tokens,
    load_policy,
    tier_profiles,
)
from .token_economy_telemetry_a1 import (
    budget_allows,
    estimate_cost_usd,
    record_receipt,
    worst_case_cost_usd,
)

VERSION = "A1.0-token-economy-gateway"


def _root() -> Path:
    return derive_project_root()


def _extract_call(original_method: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    try:
        signature = inspect.signature(original_method)
        bound = signature.bind_partial(*args, **kwargs)
        bound.apply_defaults()
        values.update(bound.arguments)
    except Exception:
        pass

    # Conservative fallbacks for historical NovelFinder chat_text signatures.
    values.setdefault("system", kwargs.get("system", args[0] if len(args) > 0 else ""))
    values.setdefault("user", kwargs.get("user", args[1] if len(args) > 1 else ""))
    values.setdefault("max_tokens", kwargs.get("max_tokens", args[2] if len(args) > 2 else 1200))
    values.setdefault("temperature", kwargs.get("temperature", args[3] if len(args) > 3 else 0.2))
    values.setdefault("task_type", kwargs.get("task_type", args[4] if len(args) > 4 else "research"))
    return values


def _clip_messages(system: str, user: str, *, token_budget: int, reserve_output_tokens: int) -> tuple[str, str, dict[str, Any]]:
    system = str(system or "")
    user = str(user or "")
    usable = max(1024, int(token_budget) - max(128, int(reserve_output_tokens)))
    before = estimate_tokens(system) + estimate_tokens(user)
    if before <= usable:
        return system, user, {"compacted": False, "before_tokens": before, "after_tokens": before}

    # Keep the stable system prefix for prompt-cache reuse, while preserving both
    # the beginning and the most recent tail of dynamic user context.
    sys_budget = min(estimate_tokens(system), max(512, int(usable * 0.35)))
    user_budget = max(512, usable - sys_budget)

    def head(text: str, tokens: int) -> str:
        chars = max(0, int(tokens) * 3)
        if len(text) <= chars:
            return text
        return text[: max(0, chars - 24)] + "\n...[CONTEXT CUT]..."

    def head_tail(text: str, tokens: int) -> str:
        chars = max(0, int(tokens) * 3)
        if len(text) <= chars:
            return text
        if chars < 96:
            return text[-chars:]
        first = int(chars * 0.68)
        last = max(32, chars - first - 30)
        return text[:first] + "\n...[CONTEXT CUT]...\n" + text[-last:]

    compact_system = head(system, sys_budget)
    compact_user = head_tail(user, user_budget)
    after = estimate_tokens(compact_system) + estimate_tokens(compact_user)
    return compact_system, compact_user, {
        "compacted": True,
        "before_tokens": before,
        "after_tokens": after,
        "budget_tokens": usable,
    }


def _valid_output(text: str, policy: dict[str, Any], *, require_json: bool = False, task_type: str = "") -> tuple[bool, str]:
    value = str(text or "").strip()
    minimum = max(1, int(policy.get("minimum_valid_chars", 24)))
    short_types = {
        "classify", "classification", "extract", "metadata", "title", "caption",
        "routing", "triage", "format", "normalize", "dedupe",
    }
    if str(task_type or "").strip().casefold() in short_types:
        minimum = min(minimum, 1)
    if len(value) < minimum:
        return False, "output_too_short"
    if require_json:
        try:
            json.loads(value)
        except Exception:
            return False, "invalid_json"
    return True, "ok"


def _ollama_url() -> str:
    configured = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").strip().rstrip("/")
    return configured or "http://127.0.0.1:11434"


def _ollama_models(timeout: float) -> set[str] | None:
    try:
        response = requests.get(_ollama_url() + "/api/tags", timeout=max(1.0, min(timeout, 5.0)))
        response.raise_for_status()
        data = response.json()
        return {
            str(row.get("name") or "").strip()
            for row in data.get("models", [])
            if isinstance(row, dict) and str(row.get("name") or "").strip()
        }
    except Exception:
        return None


def _ollama_chat(*, model: str, system: str, user: str, max_tokens: int, temperature: float, timeout: float) -> tuple[str, dict[str, Any]]:
    payload = {
        "model": model,
        "stream": False,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "options": {
            "num_predict": max(64, int(max_tokens)),
            "temperature": max(0.0, min(2.0, float(temperature))),
        },
    }
    started = time.monotonic()
    response = requests.post(_ollama_url() + "/api/chat", json=payload, timeout=max(2.0, float(timeout)))
    latency = (time.monotonic() - started) * 1000.0
    response.raise_for_status()
    data = response.json()
    message = data.get("message") if isinstance(data, dict) else None
    text = str(message.get("content") or "").strip() if isinstance(message, dict) else ""
    usage = {
        "input_tokens": int(data.get("prompt_eval_count") or 0) if isinstance(data, dict) else 0,
        "output_tokens": int(data.get("eval_count") or 0) if isinstance(data, dict) else 0,
        "cached_tokens": 0,
        "cache_write_tokens": 0,
        "reasoning_tokens": 0,
    }
    return text, {"provider": "ollama", "model": model, "latency_ms": latency, "usage": usage}


def _openai_output_text(data: dict[str, Any]) -> str:
    direct = str(data.get("output_text") or "").strip()
    if direct:
        return direct
    parts: list[str] = []
    for item in data.get("output", []) if isinstance(data.get("output"), list) else []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []) if isinstance(item.get("content"), list) else []:
            if not isinstance(content, dict):
                continue
            text = content.get("text")
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    return "\n".join(parts).strip()


def _normalize_responses_usage(raw: Any) -> dict[str, int]:
    usage = raw if isinstance(raw, dict) else {}
    input_details = usage.get("input_tokens_details") if isinstance(usage.get("input_tokens_details"), dict) else {}
    output_details = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
    return {
        "input_tokens": int(usage.get("input_tokens") or 0),
        "cached_tokens": int(input_details.get("cached_tokens") or 0),
        "cache_write_tokens": int(input_details.get("cache_write_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "reasoning_tokens": int(output_details.get("reasoning_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }


def _normalize_chat_usage(raw: Any) -> dict[str, int]:
    usage = raw if isinstance(raw, dict) else {}
    prompt_details = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
    completion_details = usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
    return {
        "input_tokens": int(usage.get("prompt_tokens") or 0),
        "cached_tokens": int(prompt_details.get("cached_tokens") or 0),
        "cache_write_tokens": int(prompt_details.get("cache_write_tokens") or 0),
        "output_tokens": int(usage.get("completion_tokens") or 0),
        "reasoning_tokens": int(completion_details.get("reasoning_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }


def _openai_responses(*, model: str, system: str, user: str, max_tokens: int, reasoning_effort: str, verbosity: str, prompt_cache_key: str, timeout: float, api_key: str = "") -> tuple[str, dict[str, Any]]:
    key = str(api_key or os.getenv("OPENAI_API_KEY", "")).strip()
    if not key:
        raise RuntimeError("OPENAI_API_KEY_missing")
    payload = {
        "model": model,
        "instructions": system,
        "input": user,
        "max_output_tokens": max(64, int(max_tokens)),
        "reasoning": {"effort": reasoning_effort},
        "text": {"verbosity": verbosity},
        "prompt_cache_key": prompt_cache_key[:512],
        "store": False,
    }
    started = time.monotonic()
    response = requests.post(
        "https://api.openai.com/v1/responses",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=payload,
        timeout=max(5.0, float(timeout)),
    )
    latency = (time.monotonic() - started) * 1000.0
    response.raise_for_status()
    data = response.json()
    usage = _normalize_responses_usage(data.get("usage"))
    return _openai_output_text(data), {
        "provider": "openai",
        "model": model,
        "latency_ms": latency,
        "usage": usage,
        "response_id": str(data.get("id") or ""),
    }


def _openrouter_chat(*, model: str, system: str, user: str, max_tokens: int, reasoning_effort: str, timeout: float, api_key: str = "") -> tuple[str, dict[str, Any]]:
    key = str(api_key or os.getenv("OPENROUTER_API_KEY", "")).strip()
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY_missing")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_completion_tokens": max(64, int(max_tokens)),
        "temperature": 0.2,
        "reasoning": {"effort": reasoning_effort},
    }
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    site = os.getenv("OPENROUTER_SITE_URL", "").strip()
    title = os.getenv("OPENROUTER_APP_NAME", "NovelFinder").strip()
    if site:
        headers["HTTP-Referer"] = site
    if title:
        headers["X-Title"] = title
    started = time.monotonic()
    response = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers=headers,
        json=payload,
        timeout=max(5.0, float(timeout)),
    )
    latency = (time.monotonic() - started) * 1000.0
    response.raise_for_status()
    data = response.json()
    choices = data.get("choices") if isinstance(data, dict) else None
    message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
    text = str(message.get("content") or "").strip() if isinstance(message, dict) else ""
    usage = _normalize_chat_usage(data.get("usage")) if isinstance(data, dict) else _normalize_chat_usage({})
    return text, {
        "provider": "openrouter",
        "model": model,
        "latency_ms": latency,
        "usage": usage,
        "response_id": str(data.get("id") or "") if isinstance(data, dict) else "",
    }


def _remote_tier_order(start: str) -> list[str]:
    return {"luna": ["luna", "terra", "sol"], "terra": ["terra", "sol"], "sol": ["sol"]}.get(start, ["terra", "sol"])


def _remote_attempt(*, provider: str, tier: str, plan: RoutePlan, system: str, user: str, caller_max_tokens: int, policy: dict[str, Any], api_key: str = "") -> tuple[str, dict[str, Any]]:
    profile = tier_profiles(policy)[tier]
    max_tokens = max(64, min(int(caller_max_tokens), profile.max_output_tokens))
    model = DIRECT_MODELS[tier] if provider == "openai" else OPENROUTER_MODELS[tier]
    timeout = float(policy.get("remote_timeout_seconds", 90))
    if provider == "openai":
        return _openai_responses(
            model=model,
            system=system,
            user=user,
            max_tokens=max_tokens,
            reasoning_effort=profile.reasoning_effort,
            verbosity=profile.verbosity,
            prompt_cache_key=plan.prompt_cache_key.replace(f":{plan.assessment.tier}:", f":{tier}:"),
            timeout=timeout,
            api_key=api_key,
        )
    if provider == "openrouter":
        return _openrouter_chat(
            model=model,
            system=system,
            user=user,
            max_tokens=max_tokens,
            reasoning_effort=profile.reasoning_effort,
            timeout=timeout,
            api_key=api_key,
        )
    raise RuntimeError(f"unsupported_paid_provider:{provider}")


def _credentials_from_broker(broker: Any) -> dict[str, str]:
    values: dict[str, str] = {}
    getter = getattr(broker, "_credentials", None)
    if callable(getter):
        try:
            raw = getter()
            if isinstance(raw, dict):
                values.update({str(k): str(v or "") for k, v in raw.items()})
        except Exception:
            pass
    for name in ("OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        env = os.getenv(name, "").strip()
        if env:
            values[name] = env
    return values


def token_economy_wrap_chat(broker: Any, original_method: Callable[..., Any], *args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
    policy = load_policy(_root())
    if not bool(policy.get("enabled", True)):
        return original_method(*args, **kwargs)

    call = _extract_call(original_method, args, kwargs)
    system = str(call.get("system") or "")
    user = str(call.get("user") or "")
    task_type = str(call.get("task_type") or "research")
    try:
        caller_max_tokens = max(64, int(call.get("max_tokens") or 1200))
    except Exception:
        caller_max_tokens = 1200
    try:
        temperature = float(call.get("temperature") if call.get("temperature") is not None else 0.2)
    except Exception:
        temperature = 0.2

    plan = build_route_plan(task_type=task_type, system=system, user=user, policy=policy, provider="openai")
    profile = tier_profiles(policy)[plan.assessment.tier]
    system_for_ai, user_for_ai, compaction = _clip_messages(
        system,
        user,
        token_budget=profile.context_budget_tokens,
        reserve_output_tokens=min(caller_max_tokens, profile.max_output_tokens),
    )
    require_json = bool(kwargs.get("require_json", False))
    attempts: list[dict[str, Any]] = []
    last_exception: Exception | None = None

    available = _ollama_models(float(policy.get("local_timeout_seconds", 35))) if bool(policy.get("native_first", True)) else set()
    local_attempts_used = 0
    max_local_attempts = max(0, int(policy.get("max_local_attempts", 1)))
    for step in plan.steps:
        if step.kind != "local":
            continue
        if local_attempts_used >= max_local_attempts:
            break
        if available is not None and step.model not in available:
            attempts.append({"provider": "ollama", "model": step.model, "status": "skipped_model_not_installed"})
            continue
        local_attempts_used += 1
        started = time.monotonic()
        try:
            text, meta = _ollama_chat(
                model=step.model,
                system=system_for_ai,
                user=user_for_ai,
                max_tokens=min(caller_max_tokens, step.max_output_tokens),
                temperature=temperature,
                timeout=float(policy.get("local_timeout_seconds", 35)),
            )
            valid, reason = _valid_output(text, policy, require_json=require_json, task_type=task_type)
            attempts.append({"provider": "ollama", "model": step.model, "status": "ok" if valid else reason})
            record_receipt(
                provider="ollama", model=step.model, task_type=task_type,
                status="ok" if valid else reason, latency_ms=meta.get("latency_ms"),
                usage=meta.get("usage"), estimated_cost=0.0, system=system, user=user,
                root=_root(), extra={"tier": plan.assessment.tier, "compaction": compaction},
            )
            if valid:
                meta["token_economy"] = {
                    "version": VERSION,
                    "selected_tier": plan.assessment.tier,
                    "selected_route": "local",
                    "attempts": attempts,
                    "compaction": compaction,
                    "paid_spend": False,
                }
                return text, meta
        except Exception as exc:
            last_exception = exc
            attempts.append({"provider": "ollama", "model": step.model, "status": "error", "error_type": type(exc).__name__})

    # Preserve and reuse the existing NovelFinder verified/free routing before any
    # newly-added paid path. This also preserves its provider hard stops.
    if bool(policy.get("existing_free_broker_before_paid", True)):
        started = time.monotonic()
        try:
            result = original_method(*args, **kwargs)
            if not (isinstance(result, tuple) and len(result) == 2):
                raise RuntimeError("existing_broker_return_contract_changed")
            text, meta = result
            valid, reason = _valid_output(str(text or ""), policy, require_json=require_json, task_type=task_type)
            attempts.append({"provider": "novelfinder", "model": str(meta.get("model") or "auto") if isinstance(meta, dict) else "auto", "status": "ok" if valid else reason})
            if valid:
                out_meta = dict(meta) if isinstance(meta, dict) else {"legacy_metadata": meta}
                out_meta["token_economy"] = {
                    "version": VERSION,
                    "selected_tier": plan.assessment.tier,
                    "selected_route": "existing_broker",
                    "attempts": attempts,
                    "compaction": {"compacted": False, "reason": "legacy_call_preserved"},
                    "paid_spend": None,
                    "existing_broker_policy_preserved": True,
                    "new_paid_route_used": False,
                }
                return str(text), out_meta
            last_exception = RuntimeError(reason)
        except Exception as exc:
            last_exception = exc
            attempts.append({"provider": "novelfinder", "model": "auto", "status": "error", "error_type": type(exc).__name__})

    if not bool(policy.get("paid_remote_enabled", False)):
        if last_exception is not None:
            raise last_exception
        raise RuntimeError("token_economy_no_route_and_paid_disabled")

    daily_budget = float(policy.get("daily_paid_budget_usd", 0.0) or 0.0)
    providers = [str(item).strip().casefold() for item in policy.get("provider_preference", ["openai", "openrouter"]) if str(item).strip()]
    credentials = _credentials_from_broker(broker)
    if not bool(policy.get("allow_openrouter_paid_fallback", True)):
        providers = [item for item in providers if item != "openrouter"]

    for tier in _remote_tier_order(plan.assessment.tier):
        remote_profile = tier_profiles(policy)[tier]
        remote_max = max(64, min(caller_max_tokens, remote_profile.max_output_tokens))
        clipped_system, clipped_user, remote_compaction = _clip_messages(
            system,
            user,
            token_budget=remote_profile.context_budget_tokens,
            reserve_output_tokens=remote_max,
        )
        estimated_input = estimate_tokens(clipped_system) + estimate_tokens(clipped_user)
        direct_model = DIRECT_MODELS[tier]
        worst = worst_case_cost_usd(model=direct_model, estimated_input_tokens=estimated_input, max_output_tokens=remote_max)
        allowed, budget_meta = budget_allows(daily_budget_usd=daily_budget, worst_case_usd=worst, root=_root())
        if not allowed:
            attempts.append({"provider": "paid", "model": direct_model, "status": "blocked", **budget_meta})
            last_exception = RuntimeError(str(budget_meta.get("reason") or "paid_budget_blocked"))
            break

        for provider in providers:
            if provider == "openai" and not credentials.get("OPENAI_API_KEY", "").strip():
                attempts.append({"provider": "openai", "model": direct_model, "status": "skipped_missing_key"})
                continue
            if provider == "openrouter" and not credentials.get("OPENROUTER_API_KEY", "").strip():
                attempts.append({"provider": "openrouter", "model": OPENROUTER_MODELS[tier], "status": "skipped_missing_key"})
                continue
            started = time.monotonic()
            model_used = direct_model if provider == "openai" else OPENROUTER_MODELS[tier]
            try:
                text, meta = _remote_attempt(
                    provider=provider, tier=tier, plan=plan,
                    system=clipped_system, user=clipped_user,
                    caller_max_tokens=caller_max_tokens, policy=policy,
                    api_key=credentials.get("OPENAI_API_KEY" if provider == "openai" else "OPENROUTER_API_KEY", ""),
                )
                valid, reason = _valid_output(text, policy, require_json=require_json, task_type=task_type)
                usage = dict(meta.get("usage") or {})
                actual = estimate_cost_usd(
                    model=model_used,
                    input_tokens=int(usage.get("input_tokens") or 0),
                    cached_tokens=int(usage.get("cached_tokens") or 0),
                    cache_write_tokens=int(usage.get("cache_write_tokens") or 0),
                    output_tokens=int(usage.get("output_tokens") or 0),
                )
                attempts.append({"provider": provider, "model": model_used, "tier": tier, "status": "ok" if valid else reason})
                record_receipt(
                    provider=provider, model=model_used, task_type=task_type,
                    status="ok" if valid else reason, latency_ms=meta.get("latency_ms"),
                    usage=usage, estimated_cost=actual, system=system, user=user,
                    root=_root(), extra={"tier": tier, "budget": budget_meta, "compaction": remote_compaction},
                )
                if valid:
                    meta["token_economy"] = {
                        "version": VERSION,
                        "selected_tier": tier,
                        "selected_route": provider,
                        "attempts": attempts,
                        "compaction": remote_compaction,
                        "paid_spend": True,
                        "estimated_cost_usd": actual,
                        "budget": budget_meta,
                        "reasoning_effort": remote_profile.reasoning_effort,
                        "verbosity": remote_profile.verbosity,
                    }
                    return text, meta
                last_exception = RuntimeError(reason)
                if not bool(policy.get("escalate_on_invalid_output", True)):
                    return text, meta
            except Exception as exc:
                last_exception = exc
                attempts.append({"provider": provider, "model": model_used, "tier": tier, "status": "error", "error_type": type(exc).__name__})
                record_receipt(
                    provider=provider, model=model_used, task_type=task_type,
                    status="error", latency_ms=(time.monotonic() - started) * 1000.0,
                    usage={}, estimated_cost=None, system=system, user=user,
                    root=_root(), extra={"tier": tier, "error_type": type(exc).__name__, "compaction": remote_compaction},
                )

    if last_exception is not None:
        raise last_exception
    raise RuntimeError("token_economy_all_routes_failed")
