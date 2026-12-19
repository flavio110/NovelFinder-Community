from __future__ import annotations
from novelfinder.core.config import derive_project_root

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

VERSION = "A1.0-token-economy-router"

DIRECT_MODELS = {
    "luna": "gpt-5.6-luna",
    "terra": "gpt-5.6-terra",
    "sol": "gpt-5.6-sol",
}
OPENROUTER_MODELS = {
    "luna": "openai/gpt-5.6-luna",
    "terra": "openai/gpt-5.6-terra",
    "sol": "openai/gpt-5.6-sol",
}

SIMPLE_TYPES = {
    "classify", "classification", "extract", "metadata", "cleanup", "clean",
    "dedupe", "normalize", "title", "caption", "log_summary", "summarize",
    "segment_summary", "translation_segment", "format", "routing", "triage",
}
MEDIUM_TYPES = {
    "translation", "translate", "research", "analysis", "analyze", "qa",
    "code", "coding", "repair", "debug", "planning", "plan", "review",
    "subtitle", "subtitle_repair", "book_translation", "novel_translation",
}
HARD_TYPES = {
    "architecture", "complex_debug", "critical_debug", "multi_file_refactor",
    "refactor", "migration", "system_design", "reasoning", "hard_reasoning",
    "production_fix", "autonomous_code", "codex_solo",
}

HARD_HINTS = (
    "architecture", "arquitetura", "multi-file", "multifile", "refactor",
    "race condition", "deadlock", "rollback", "production", "critical",
    "complex bug", "bug dificil", "root cause", "causa raiz", "distributed",
    "concorrencia", "transactional", "transacional",
)
MEDIUM_HINTS = (
    "translate", "traduz", "research", "pesquis", "analy", "analisa", "debug",
    "code", "codigo", "program", "repair", "repar", "review", "revis",
    "subtitle", "legenda", "book", "livro", "novel", "chapter", "capitulo",
)
SIMPLE_HINTS = (
    "classif", "extract", "extrair", "metadata", "clean", "limp", "dedup",
    "normalize", "format", "resum", "summary", "titulo", "title", "caption",
)

@dataclass(frozen=True)
class ModelTier:
    name: str
    direct_model: str
    openrouter_model: str
    reasoning_effort: str
    verbosity: str
    max_output_tokens: int
    context_budget_tokens: int

@dataclass(frozen=True)
class TaskAssessment:
    task_type: str
    complexity_score: int
    tier: str
    reasons: tuple[str, ...]
    estimated_input_tokens: int

@dataclass(frozen=True)
class RouteStep:
    kind: str
    name: str
    provider: str
    model: str
    paid: bool
    reasoning_effort: str = "none"
    verbosity: str = "low"
    max_output_tokens: int = 800

@dataclass(frozen=True)
class RoutePlan:
    assessment: TaskAssessment
    steps: tuple[RouteStep, ...]
    prompt_cache_key: str
    context_budget_tokens: int
    metadata: dict[str, Any] = field(default_factory=dict)


def estimate_tokens(text: str | None) -> int:
    if not text:
        return 0
    # Conservative language-agnostic approximation without an extra tokenizer dependency.
    return max(1, (len(str(text)) + 2) // 3)


def _norm(value: str | None) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().casefold())


def _policy_path(root: Path | None = None) -> Path:
    root = root or derive_project_root()
    return root / "data" / "settings" / "token_economy_a1.json"


def load_policy(root: Path | None = None) -> dict[str, Any]:
    path = _policy_path(root)
    data: dict[str, Any] = {}
    try:
        if path.exists():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
    except Exception:
        data = {}

    defaults = {
        "enabled": True,
        "native_first": True,
        "existing_free_broker_before_paid": True,
        "paid_remote_enabled": False,
        "daily_paid_budget_usd": 0.0,
        "provider_preference": ["openai", "openrouter"],
        "allow_openrouter_paid_fallback": True,
        "local_timeout_seconds": 35,
        "max_local_attempts": 1,
        "remote_timeout_seconds": 90,
        "minimum_valid_chars": 24,
        "escalate_on_invalid_output": True,
        "local_models": {
            "general": ["qwen3.5:2b", "qwen3.5:2b", "qwen3.5:2b"],
            "code": ["qwen3.5:2b", "qwen3.5:2b"],
            "simple": ["qwen3.5:2b", "qwen3.5:2b"],
        },
        "tiers": {
            "luna": {"reasoning_effort": "none", "verbosity": "low", "max_output_tokens": 900, "context_budget_tokens": 24000},
            "terra": {"reasoning_effort": "low", "verbosity": "low", "max_output_tokens": 1800, "context_budget_tokens": 64000},
            "sol": {"reasoning_effort": "medium", "verbosity": "low", "max_output_tokens": 3600, "context_budget_tokens": 128000},
        },
    }
    merged = dict(defaults)
    for key, value in data.items():
        if key in {"local_models", "tiers"} and isinstance(value, dict):
            base = dict(defaults[key])
            for sub_key, sub_value in value.items():
                if isinstance(sub_value, dict) and isinstance(base.get(sub_key), dict):
                    nested = dict(base[sub_key])
                    nested.update(sub_value)
                    base[sub_key] = nested
                else:
                    base[sub_key] = sub_value
            merged[key] = base
        else:
            merged[key] = value

    # Paid-routing authority is the persisted policy file. Environment variables
    # cannot silently raise or enable the user-selected spending limit.
    return merged


def tier_profiles(policy: dict[str, Any] | None = None) -> dict[str, ModelTier]:
    policy = policy or load_policy()
    result: dict[str, ModelTier] = {}
    for name in ("luna", "terra", "sol"):
        spec = policy["tiers"][name]
        result[name] = ModelTier(
            name=name,
            direct_model=DIRECT_MODELS[name],
            openrouter_model=OPENROUTER_MODELS[name],
            reasoning_effort=str(spec.get("reasoning_effort", "low")),
            verbosity=str(spec.get("verbosity", "low")),
            max_output_tokens=max(64, int(spec.get("max_output_tokens", 900))),
            context_budget_tokens=max(2048, int(spec.get("context_budget_tokens", 24000))),
        )
    return result


def assess_task(*, task_type: str | None, system: str = "", user: str = "") -> TaskAssessment:
    kind = _norm(task_type) or "research"
    text = _norm(f"{system}\n{user}")
    score = 2
    reasons: list[str] = []

    if kind in SIMPLE_TYPES:
        score = 1
        reasons.append(f"simple_task_type:{kind}")
    elif kind in HARD_TYPES:
        score = 7
        reasons.append(f"hard_task_type:{kind}")
    elif kind in MEDIUM_TYPES:
        score = 4
        reasons.append(f"medium_task_type:{kind}")

    hard_hits = sum(1 for hint in HARD_HINTS if hint in text)
    medium_hits = sum(1 for hint in MEDIUM_HINTS if hint in text)
    simple_hits = sum(1 for hint in SIMPLE_HINTS if hint in text)
    if hard_hits:
        score = max(score, 6 + min(2, hard_hits // 2))
        reasons.append(f"hard_hints:{hard_hits}")
    elif medium_hits >= 2:
        score = max(score, 4)
        reasons.append(f"medium_hints:{medium_hits}")
    elif simple_hits and score <= 2:
        score = 1
        reasons.append(f"simple_hints:{simple_hits}")

    estimated = estimate_tokens(system) + estimate_tokens(user)
    if estimated > 60000:
        score = max(score, 6)
        reasons.append("large_context_gt_60k")
    elif estimated > 20000:
        score = max(score, 4)
        reasons.append("context_gt_20k")

    if score <= 2:
        tier = "luna"
    elif score <= 5:
        tier = "terra"
    else:
        tier = "sol"
    if not reasons:
        reasons.append("default_balanced_classification")
    return TaskAssessment(kind, score, tier, tuple(reasons), estimated)


def _cache_key(system: str, task_type: str, tier: str) -> str:
    digest = hashlib.sha256(str(system or "").encode("utf-8", "ignore")).hexdigest()[:20]
    safe_task = re.sub(r"[^a-z0-9._-]+", "-", _norm(task_type))[:32] or "task"
    return f"novelfinder:{safe_task}:{tier}:{digest}"


def build_route_plan(*, task_type: str | None, system: str = "", user: str = "", policy: dict[str, Any] | None = None, provider: str = "openai") -> RoutePlan:
    policy = policy or load_policy()
    profiles = tier_profiles(policy)
    assessment = assess_task(task_type=task_type, system=system, user=user)
    start = assessment.tier

    steps: list[RouteStep] = []
    if bool(policy.get("native_first", True)):
        local_group = "code" if assessment.task_type in {"code", "coding", "debug", "repair", "refactor", "production_fix", "autonomous_code"} else ("simple" if start == "luna" else "general")
        local_models = policy.get("local_models", {}).get(local_group, [])
        for model in local_models[:3]:
            steps.append(RouteStep("local", f"ollama:{model}", "ollama", str(model), False, "none", "low", profiles[start].max_output_tokens))

    # The existing NovelFinder broker keeps verified free/renewable providers ahead of paid inference.
    if bool(policy.get("existing_free_broker_before_paid", True)):
        steps.append(RouteStep("existing_broker", "existing_verified_free_broker", "novelfinder", "auto", False, "none", "low", profiles[start].max_output_tokens))

    order = {"luna": ["luna", "terra", "sol"], "terra": ["terra", "sol"], "sol": ["sol"]}[start]
    for name in order:
        profile = profiles[name]
        model = profile.direct_model if provider == "openai" else profile.openrouter_model
        steps.append(RouteStep("remote", name, provider, model, True, profile.reasoning_effort, profile.verbosity, profile.max_output_tokens))

    return RoutePlan(
        assessment=assessment,
        steps=tuple(steps),
        prompt_cache_key=_cache_key(system, assessment.task_type, start),
        context_budget_tokens=profiles[start].context_budget_tokens,
        metadata={
            "version": VERSION,
            "paid_remote_enabled": bool(policy.get("paid_remote_enabled", False)),
            "daily_paid_budget_usd": float(policy.get("daily_paid_budget_usd", 0.0) or 0.0),
        },
    )


def public_plan_dict(plan: RoutePlan) -> dict[str, Any]:
    return {
        "version": VERSION,
        "assessment": {
            "task_type": plan.assessment.task_type,
            "complexity_score": plan.assessment.complexity_score,
            "tier": plan.assessment.tier,
            "reasons": list(plan.assessment.reasons),
            "estimated_input_tokens": plan.assessment.estimated_input_tokens,
        },
        "steps": [
            {
                "kind": step.kind,
                "name": step.name,
                "provider": step.provider,
                "model": step.model,
                "paid": step.paid,
                "reasoning_effort": step.reasoning_effort,
                "verbosity": step.verbosity,
                "max_output_tokens": step.max_output_tokens,
            }
            for step in plan.steps
        ],
        "prompt_cache_key": plan.prompt_cache_key,
        "context_budget_tokens": plan.context_budget_tokens,
        "metadata": plan.metadata,
    }
