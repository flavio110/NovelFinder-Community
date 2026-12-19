"""'Diagnóstico econômico': a read-only report on whether a full analysis/
translation/dubbing cycle would hit a cost or resource problem, without
running any of it. Every check only reads already-persisted state (policy
files, credential presence, disk, a local Ollama /tags probe) — nothing is
downloaded, translated, dubbed or rendered.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

FINAL_DIAGNOSTICS_VERSION = "1.0.2-dev-economic-1"

_MIN_DISK_GB_BLOCKER = 1.0
_MIN_DISK_GB_WARNING = 5.0


def _root(project_root: Path | str) -> Path:
    return Path(project_root).resolve()


def _credentials_summary() -> dict[str, Any]:
    try:
        from novelfinder.services.api_credentials import load_api_credentials

        credentials = load_api_credentials()
    except Exception:
        credentials = {}
    return {name: bool(str(value or "").strip()) for name, value in credentials.items()}


def _sovereign_summary(root: Path) -> dict[str, Any]:
    try:
        from novelfinder.services.sovereign_ai import load_sovereign_policy

        policy = load_sovereign_policy(root)
        return {
            "mode": policy.mode,
            "allow_external_ai_fallback": policy.allow_external_ai_fallback,
            "adult_project_mode": policy.adult_project_mode,
        }
    except Exception:
        return {"mode": "unknown", "allow_external_ai_fallback": False, "adult_project_mode": False}


def _ollama_summary() -> dict[str, Any]:
    try:
        from novelfinder.services.ollama_ai import ollama_status

        return ollama_status(timeout=1.5)
    except Exception as exc:
        return {"available": False, "service_available": False, "model_available": False, "error": str(exc)[:200]}


def _budget_summary(root: Path) -> dict[str, Any]:
    try:
        from novelfinder.services.resource_budget_manager import load_policy, snapshot

        policy = load_policy(root)
        snap = snapshot(root)
        return {"policy": {"enabled": policy.enabled}, "level": snap.get("level"), "cpu_pressure": snap.get("cpu_pressure")}
    except Exception as exc:
        return {"policy": {}, "level": "unknown", "error": str(exc)[:200]}


def _cost_limits_summary(root: Path) -> dict[str, Any]:
    try:
        from novelfinder.services.whole_pipeline_resource_orchestrator_a11310 import (
            _resource_policy,
            _runpod_chatterbox_configured,
        )

        policy = _resource_policy(root, "economic_diagnostic_probe")
        return {
            "allow_paid_external": bool(policy.get("allow_paid_external", False)),
            "max_cost_per_task_usd": float(policy.get("max_cost_per_task_usd") or 0.0),
            "max_cost_per_hour_usd": float(policy.get("max_cost_per_hour_usd") or 0.0),
            "max_cost_per_day_usd": float(policy.get("max_cost_per_day_usd") or 0.0),
            "runpod_chatterbox_configured": _runpod_chatterbox_configured(),
        }
    except Exception as exc:
        return {"allow_paid_external": False, "max_cost_per_task_usd": 0.0, "max_cost_per_hour_usd": 0.0,
                "max_cost_per_day_usd": 0.0, "runpod_chatterbox_configured": False, "error": str(exc)[:200]}


def _spend_summary(root: Path) -> dict[str, Any]:
    try:
        from novelfinder.services.completion_store_a113 import CompletionStore

        store = CompletionStore(root / "data" / "work_control" / "a113_completion.sqlite")
        return {"spend_last_24h_usd": round(store.spend_since(86400.0), 4)}
    except Exception:
        return {"spend_last_24h_usd": 0.0}


def economic_system_report(project_root: Path | str) -> dict[str, Any]:
    root = _root(project_root)
    blockers: list[str] = []
    warnings: list[str] = []

    try:
        free_gb = shutil.disk_usage(root).free / (1024 ** 3)
    except OSError as exc:
        free_gb = None
        warnings.append(f"Não foi possível medir o espaço livre em disco: {exc}")
    if free_gb is not None:
        if free_gb < _MIN_DISK_GB_BLOCKER:
            blockers.append(f"Apenas {free_gb:.1f} GB livres em disco; downloads e renderização vão falhar.")
        elif free_gb < _MIN_DISK_GB_WARNING:
            warnings.append(f"Só {free_gb:.1f} GB livres em disco; um ciclo completo (vídeo + dublagem) pode não caber.")

    credentials = _credentials_summary()
    sovereign = _sovereign_summary(root)
    ollama = _ollama_summary()
    budget = _budget_summary(root)
    cost_limits = _cost_limits_summary(root)
    spend = _spend_summary(root)

    has_external_key = any(credentials.get(name) for name in ("OPENROUTER_API_KEY", "GEMINI_API_KEY"))
    local_ai_ready = bool(ollama.get("available"))
    if not has_external_key and not local_ai_ready:
        warnings.append(
            "Nenhuma IA configurada (nem Ollama local, nem OpenRouter/Gemini): a identificação usará somente "
            "evidência determinística, sem conclusão por IA."
        )
    if sovereign.get("mode") == "local_only" and has_external_key:
        warnings.append("Modo Soberano é local_only: as chaves de IA externa configuradas não serão usadas.")
    if has_external_key and cost_limits.get("allow_paid_external") and not any(
        cost_limits.get(key) for key in ("max_cost_per_task_usd", "max_cost_per_hour_usd", "max_cost_per_day_usd")
    ):
        warnings.append("Gasto externo automático está permitido sem nenhum limite de custo configurado (tarefa/hora/dia).")
    if credentials.get("RUNPOD_API_KEY") and not cost_limits.get("runpod_chatterbox_configured"):
        warnings.append("Chave da Runpod configurada, mas o endpoint/preço da voz Chatterbox Turbo ainda não foi definido.")
    if not bool(budget.get("policy", {}).get("enabled", True)):
        warnings.append("O orçamento de recursos (CPU/GPU/RAM) está desativado; nada limita o uso simultâneo da máquina.")
    if str(budget.get("level")) in {"pressure", "recovery", "emergency"}:
        warnings.append(f"A máquina já está sob pressão de recursos (nível: {budget.get('level')}).")

    if blockers:
        status = "blocked"
    elif warnings:
        status = "ready_with_warnings"
    else:
        status = "ready"

    return {
        "version": FINAL_DIAGNOSTICS_VERSION,
        "status": status,
        "blockers": blockers,
        "warnings": warnings,
        "credentials_configured": credentials,
        "sovereign_policy": sovereign,
        "local_ai": ollama,
        "resource_budget": budget,
        "cost_limits": cost_limits,
        "spend": spend,
        "disk_free_gb": round(free_gb, 1) if free_gb is not None else None,
        "generated_at_unix": time.time(),
    }
