"""Revisores gratuitos opt-in (Groq Free e Gemini Free) sobre o broker.

Regras desta fatia (fail-closed, teto zero):

- Nenhum dos dois revisores roda por padrao. Cada provedor exige opt-in
  explicito em duas chaves nao-secretas do cofre de configuracoes
  (``<PROVEDOR>_FREE_REVIEWER_ENABLED`` e
  ``<PROVEDOR>_FREE_TIER_ONLY_CONFIRMED``), alem da politica do broker
  (``enabled`` + ``allow_external_llm``) e da politica soberana.
- Teto zero: se ``allow_metered_providers`` estiver ligado na politica do
  broker, a rota de revisor gratuito RECUSA a chamada. Revisor gratuito
  nunca coexiste com gasto pago autorizado; nao ha fallback pago aqui.
- As chaves vivem somente no cofre seguro do NovelFinder
  (``api_credentials``, DPAPI no Windows) sob os nomes ``GROQ_API_KEY`` e
  ``GEMINI_API_KEY``. Este modulo nunca le .env, nunca registra chave,
  prompt ou resposta nas metricas do broker.
- Gemini Free e SOMENTE para material nao-sensivel: nos termos dos
  servicos nao pagos da Gemini API, o conteudo enviado e as respostas
  podem ser usados para melhorar produtos do Google e podem ser lidos e
  anotados por revisores humanos. Por isso a rota do Gemini exige
  ``sensitivity="non_sensitive"`` explicito (o padrao ``"unknown"`` e
  recusado, assim como ``"sensitive"``) e ainda barra padroes obvios de
  segredo no texto. Material sensivel, confidencial ou pessoal nunca vai
  para o Gemini gratuito.
- Groq Free (plano gratuito, sem cartao): limites documentados por modelo
  em console.groq.com/docs/rate-limits (resumo publico; os valores exatos
  da organizacao ficam na pagina Limits do console). Para os modelos de
  chat do plano gratuito (openai/gpt-oss-120b, openai/gpt-oss-20b,
  qwen/qwen3.8-27b): 30 requisicoes/min, 1.000 requisicoes/dia,
  8.000 tokens/min e 200.000 tokens/dia, por organizacao. Ao atingir
  qualquer limite a API responde 429; nao ha cobranca no plano gratuito.
  A rota limita entrada e saida para caber nesses tetos.
- A URL base e fixada na especificacao do provedor (sem override por
  variavel de ambiente) e redirects nao sao seguidos, para a chave nunca
  ser enviada a um destino diferente do oficial.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

# Metadados dos revisores gratuitos. ``credential_env`` e o nome esperado
# no cofre seguro; os demais nomes sao configuracoes nao-secretas.
FREE_REVIEWERS: dict[str, dict[str, Any]] = {
    "groq": {
        "label": "Groq Free",
        "credential_env": "GROQ_API_KEY",
        "opt_in_setting": "GROQ_FREE_REVIEWER_ENABLED",
        "free_tier_confirmed_setting": "GROQ_FREE_TIER_ONLY_CONFIRMED",
        "model_setting": "GROQ_REVIEWER_MODEL",
        "default_model": "openai/gpt-oss-120b",
        "non_sensitive_only": False,
        "free_limits": {
            "requests_per_minute": 30,
            "requests_per_day": 1000,
            "tokens_per_minute": 8000,
            "tokens_per_day": 200000,
            "scope": "por organizacao, por modelo de chat do plano gratuito",
            "source": "console.groq.com/docs/rate-limits (Free Plan Limits)",
        },
    },
    "gemini": {
        "label": "Gemini Free",
        "credential_env": "GEMINI_API_KEY",
        "opt_in_setting": "GEMINI_FREE_REVIEWER_ENABLED",
        "free_tier_confirmed_setting": "GEMINI_FREE_TIER_ONLY_CONFIRMED",
        "model_setting": "GEMINI_REVIEWER_MODEL",
        "default_model": "",
        "non_sensitive_only": True,
        "data_use_warning": (
            "Gemini gratuito (servicos nao pagos): prompts e respostas podem "
            "ser usados para melhorar produtos do Google e podem ser lidos "
            "por revisores humanos. Nunca envie material sensivel, "
            "confidencial ou pessoal."
        ),
    },
}

# Tetos locais da rota, compativeis com o plano gratuito do Groq
# (8.000 tokens/min): entrada limitada e saida limitada por chamada.
MAX_INPUT_CHARS = 24000
MAX_OUTPUT_TOKENS = 2000

_SENSITIVITIES = frozenset({"non_sensitive", "sensitive", "unknown"})

# Padroes obvios de segredo: mesmo marcado como nao-sensivel, texto com
# cara de credencial nunca vai para o Gemini gratuito.
_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(api[_-]?key|secret|password|senha|token)\s*[:=]\s*\S{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().casefold() in {"1", "true", "yes", "sim", "on"}


def _looks_like_secret(text: str) -> bool:
    return any(pattern.search(text or "") for pattern in _SECRET_PATTERNS)


def reviewer_gate(broker: Any, provider_id: str) -> dict[str, Any]:
    """Estado do portao opt-in/teto-zero de um revisor, sem rede.

    Retorna ``eligible`` somente quando TODAS as condicoes valem; cada
    recusa vem nomeada em ``blocked_reasons`` para a UI/documentacao.
    """
    provider_id = str(provider_id or "").strip().casefold()
    meta = FREE_REVIEWERS.get(provider_id)
    if meta is None:
        return {"provider": provider_id, "eligible": False,
                "blocked_reasons": ["unknown_free_reviewer"]}
    policy = broker.load_policy()
    settings: Mapping[str, Any] = broker._settings()
    credentials: Mapping[str, str] = broker._credentials()
    spec = broker.PROVIDER_MAP[provider_id] if hasattr(broker, "PROVIDER_MAP") else None
    if spec is None:
        from novelfinder.services.resource_compute_broker import PROVIDER_MAP

        spec = PROVIDER_MAP[provider_id]

    reasons: list[str] = []
    if not policy.enabled:
        reasons.append("broker_disabled")
    if not policy.allow_external_llm:
        reasons.append("external_llm_not_allowed")
    if policy.allow_metered_providers:
        # Teto zero: gasto pago autorizado desliga a rota gratuita.
        reasons.append("paid_spending_enabled_zero_ceiling")
    if not broker._sovereign_allowed(spec):
        reasons.append("sovereign_policy_blocks_external_provider")
    configured = bool(str(credentials.get(meta["credential_env"]) or "").strip())
    if not configured:
        reasons.append("credential_missing_in_vault")
    opt_in = _truthy(settings.get(meta["opt_in_setting"]))
    if not opt_in:
        reasons.append("reviewer_opt_in_disabled")
    free_confirmed = _truthy(settings.get(meta["free_tier_confirmed_setting"]))
    if not free_confirmed:
        reasons.append("free_tier_only_not_confirmed")

    model = str(settings.get(meta["model_setting"]) or "").strip() or meta["default_model"]
    if not model:
        reasons.append("reviewer_model_not_configured")

    return {
        "provider": provider_id,
        "label": meta["label"],
        "credential_env": meta["credential_env"],
        "configured": configured,
        "opt_in": opt_in,
        "free_tier_only_confirmed": free_confirmed,
        "paid_spending_allowed": bool(policy.allow_metered_providers),
        "zero_ceiling": not bool(policy.allow_metered_providers),
        "non_sensitive_only": bool(meta["non_sensitive_only"]),
        "model": model,
        "eligible": not reasons,
        "blocked_reasons": reasons,
    }


def free_reviewer_status(broker: Any) -> list[dict[str, Any]]:
    """Status dos dois revisores gratuitos (sem rede, sem valores)."""
    status = []
    for provider_id, meta in FREE_REVIEWERS.items():
        row = reviewer_gate(broker, provider_id)
        if "free_limits" in meta:
            row["free_limits"] = dict(meta["free_limits"])
        if "data_use_warning" in meta:
            row["data_use_warning"] = meta["data_use_warning"]
        status.append(row)
    return status


def review_text(
    broker: Any,
    provider_id: str,
    *,
    system: str,
    user: str,
    sensitivity: str = "unknown",
    max_tokens: int = 1200,
    temperature: float = 0.2,
) -> dict[str, Any]:
    """Uma chamada de revisao pelo provedor gratuito escolhido.

    Fail-closed: qualquer portao fechado retorna ``ok=False`` com o motivo
    e nenhuma chamada de rede e feita (a chave nem e lida para envio).
    """
    provider_id = str(provider_id or "").strip().casefold()
    meta = FREE_REVIEWERS.get(provider_id)
    if meta is None:
        return {"ok": False, "provider": provider_id, "reason": "unknown_free_reviewer"}

    sensitivity = str(sensitivity or "unknown").strip().casefold()
    if sensitivity not in _SENSITIVITIES:
        sensitivity = "unknown"
    if meta["non_sensitive_only"]:
        if sensitivity != "non_sensitive":
            return {
                "ok": False,
                "provider": provider_id,
                "reason": "gemini_non_sensitive_only",
                "detail": meta["data_use_warning"],
            }
        if _looks_like_secret(f"{system}\n{user}"):
            return {
                "ok": False,
                "provider": provider_id,
                "reason": "gemini_secret_pattern_blocked",
                "detail": meta["data_use_warning"],
            }

    gate = reviewer_gate(broker, provider_id)
    if not gate["eligible"]:
        return {
            "ok": False,
            "provider": provider_id,
            "reason": "free_reviewer_not_eligible",
            "blocked_reasons": gate["blocked_reasons"],
        }

    from novelfinder.services.resource_compute_broker import PROVIDER_MAP

    spec = PROVIDER_MAP[provider_id]
    key = str(broker._credentials().get(meta["credential_env"]) or "").strip()
    effective_max = max(64, min(MAX_OUTPUT_TOKENS, int(max_tokens)))
    # Economia de tokens: mesma revisao repetida volta do cache local
    # (data/autonomia/token_cache) sem nova chamada; o uso e registrado
    # no log de autonomia. Melhor esforco: qualquer falha aqui segue
    # para a chamada normal, sem bloquear a revisao.
    root = getattr(broker, "root", None)
    cache_key_value = None
    if float(temperature) <= 0.3:
        try:
            from novelfinder.services import token_economy as _te

            cache_key_value = _te.cache_key(
                provider=provider_id, model=gate["model"], task_type="reviewer",
                system=str(system or ""), user=str(user or ""),
                max_tokens=effective_max, temperature=float(temperature))
            cached = _te.cache_get(cache_key_value, root=root)
            if cached:
                _te.registrar_uso(
                    departamento="custo_provedores", tarefa="reviewer",
                    rota="gratuito", provedor=provider_id, modelo=gate["model"],
                    tokens_entrada=0,
                    tokens_saida=int(cached.get("tokens_saida_estimados") or 0),
                    cache_hit=True, root=root)
                return {
                    "ok": True, "provider": provider_id, "model": gate["model"],
                    "text": str(cached.get("text") or ""), "free_tier": True,
                    "zero_ceiling": True,
                    "non_sensitive_only": bool(meta["non_sensitive_only"]),
                    "cache_hit": True,
                }
        except Exception:
            cache_key_value = None
    payload = {
        "model": gate["model"],
        "messages": [
            {"role": "system", "content": str(system or "")[:MAX_INPUT_CHARS]},
            {"role": "user", "content": str(user or "")[:MAX_INPUT_CHARS]},
        ],
        "max_tokens": effective_max,
        "temperature": max(0.0, min(2.0, float(temperature))),
    }
    try:
        response = broker._session.post(
            spec.base_url.rstrip("/") + "/chat/completions",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            json=payload,
            timeout=broker.load_policy().request_timeout_seconds,
            allow_redirects=False,
        )
        status_code = int(getattr(response, "status_code", 0) or 0)
        if 300 <= status_code < 400:
            raise RuntimeError("free_reviewer_redirect_blocked")
        if provider_id == "groq":
            from novelfinder.services.resource_compute_broker import (
                _a1957_capture_groq_response_headers,
            )

            _a1957_capture_groq_response_headers(
                response,
                model_id=gate["model"],
                capability="reviewer",
                source_ref="free_tier_reviewers.review_text",
            )
        response.raise_for_status()
        data = response.json()
    except Exception as exc:
        broker._record(
            provider_id, ok=False, event_type="free_review",
            task_type="reviewer", model=gate["model"],
            detail={"error_class": type(exc).__name__},
        )
        return {"ok": False, "provider": provider_id, "reason": type(exc).__name__}

    text = ""
    choices = data.get("choices") if isinstance(data, dict) else None
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        message = choices[0].get("message") or {}
        if isinstance(message, dict):
            text = str(message.get("content") or "").strip()
    if not text:
        broker._record(
            provider_id, ok=False, event_type="free_review",
            task_type="reviewer", model=gate["model"],
            detail={"error_class": "empty_provider_response"},
        )
        return {"ok": False, "provider": provider_id, "reason": "empty_provider_response"}

    broker._record(
        provider_id, ok=True, event_type="free_review",
        task_type="reviewer", model=gate["model"],
    )
    # Economia de tokens: registra o consumo (real quando a API devolve
    # ``usage``; estimado caso contrario) e guarda a resposta no cache
    # para deduplicar repeticoes. Melhor esforco, nunca bloqueia.
    try:
        from novelfinder.services import token_economy as _te

        usage = data.get("usage") if isinstance(data, dict) else None
        if isinstance(usage, dict) and usage.get("prompt_tokens") is not None:
            tok_in = int(usage.get("prompt_tokens") or 0)
            tok_out = int(usage.get("completion_tokens") or 0)
            reais = True
        else:
            tok_in = (_te.estimate_tokens(str(system or ""))
                      + _te.estimate_tokens(str(user or "")))
            tok_out = _te.estimate_tokens(text)
            reais = False
        _te.registrar_uso(
            departamento="custo_provedores", tarefa="reviewer", rota="gratuito",
            provedor=provider_id, modelo=gate["model"],
            tokens_entrada=tok_in, tokens_saida=tok_out,
            tokens_reais=reais, root=root)
        if cache_key_value:
            _te.cache_put(cache_key_value, text=text, provider=provider_id,
                          model=gate["model"], task_type="reviewer", root=root)
    except Exception:
        pass
    return {
        "ok": True,
        "provider": provider_id,
        "model": gate["model"],
        "text": text,
        "free_tier": True,
        "zero_ceiling": True,
        "non_sensitive_only": bool(meta["non_sensitive_only"]),
    }
