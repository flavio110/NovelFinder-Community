"""Render only allowlisted cycle-error metadata in the Streamlit UI."""

from __future__ import annotations

import json
import unicodedata
from typing import Any

_MAX_ERROR_LENGTH = 4096
_VALIDATION_PREFIX = "JOB_RESULT_FAILED_TECHNICAL_VALIDATION:"
_GENERIC_ERROR = "A etapa foi pausada; o detalhe técnico não está disponível em formato seguro."
_RESOURCE_ERROR = "A etapa aguarda a liberação de recursos; os checkpoints foram preservados."
_MEMORY_RESOURCE_ERROR = "Pausa preventiva por falta de RAM livre; checkpoint e áudios concluídos foram preservados."

_STAGE_LABELS = {
    "translation": "da tradução",
    "multilingual": "da mídia multilíngue",
    "dubbing": "da dublagem",
    "pipeline": "do pipeline",
    "sleep": "do teste interno",
}
_LANGUAGE_LABELS = {
    "pt-BR": "Português (Brasil)",
    "en-US": "Inglês (EUA)",
    "zh-CN": "Chinês (Simplificado)",
}
_LANGUAGE_ORDER = ("pt-BR", "en-US", "zh-CN")
_STATUS_LABELS = {
    "partial": "parcial",
    "failed": "falhou",
    "failure": "falhou",
    "error": "falhou",
    "blocked": "bloqueado",
    "rejected": "rejeitado",
    "rejeitado": "rejeitado",
    "paused": "pausado",
    "incomplete": "incompleto",
    "needs_review": "revisão necessária",
    "pending": "pendente",
}
_CATEGORY_LABELS = {
    "translation_incomplete": "tradução incompleta",
    "semantic_review_required": "revisão semântica necessária",
    "missing_file": "arquivo ausente",
    "permission": "permissão negada",
    "transport_issue": "falha de comunicação",
    "missing_dependency": "dependência ausente",
    "invalid_data": "dados inválidos",
    "contract_error": "inconsistencia de contrato",
    "io_error": "erro de leitura ou gravação",
    "runtime_error": "erro de execução",
    "resource_error": "limite de recursos",
    "other_exception": "outra falha técnica",
}


def format_multilingual_report_diagnostic(errors: Any, languages: Any) -> str:
    """Summarize persisted multilingual errors without exposing their contents."""
    if type(errors) is not dict or not errors:
        return ""
    if type(languages) is not dict:
        languages = {}

    from novelfinder.services.autonomous_accept_reject import _MULTILINGUAL_ERROR_CATEGORIES
    # Persisted error types are untrusted metadata. Map only exact local
    # allowlist keys; never render raw errors, exception names, paths, subtitles,
    # or provider replies.
    details: list[str] = []
    for scope in _LANGUAGE_ORDER:
        if scope not in errors:
            continue
        language_result = languages.get(scope)
        error_type = language_result.get("error_type") if type(language_result) is dict else None
        category = "other_exception"
        if type(error_type) is str:
            category = _MULTILINGUAL_ERROR_CATEGORIES.get(error_type, error_type)
            if category not in _CATEGORY_LABELS:
                category = "other_exception"
        details.append(f"{_LANGUAGE_LABELS[scope]}: {_CATEGORY_LABELS[category]}")

    if "master" in errors:
        details.append("montagem do arquivo mestre falhou")
    if "package_integrity" in errors:
        details.append("integridade do pacote não confirmada")
    if not details:
        return "Falhas multilíngues: causa não classificada; detalhes técnicos ocultados"
    return "Falhas multilíngues: " + "; ".join(details)


def format_cycle_error_for_display(error: Any) -> str:
    """Return a bounded Portuguese summary without echoing raw exception text."""
    if type(error) is not str:
        return ""
    message = error.strip()
    if not message:
        return ""
    if len(message) > _MAX_ERROR_LENGTH:
        return _GENERIC_ERROR
    if message.startswith("DecisionRejected: "):
        message = message[len("DecisionRejected: ") :]
    normalized = unicodedata.normalize("NFKD", message).encode("ascii", "ignore").decode("ascii").casefold()
    if normalized.startswith("resource_guard_pause:"):
        return _RESOURCE_ERROR
    if normalized.startswith((
        "memoria livre caiu abaixo do limite aprovado",
        "memoria livre abaixo do limite aprovado",
    )):
        return _MEMORY_RESOURCE_ERROR
    if message == "DURABLE_SERVER_MIGRATION":
        return "A etapa aguarda reconciliação do servidor de jobs."
    if not message.startswith(_VALIDATION_PREFIX):
        return _GENERIC_ERROR

    stage_and_context = message[len(_VALIDATION_PREFIX) :]
    stage, separator, context_json = stage_and_context.partition(":")
    if not separator or stage not in _STAGE_LABELS:
        return _GENERIC_ERROR
    try:
        context = json.loads(context_json)
    except (TypeError, ValueError):
        return _GENERIC_ERROR
    if type(context) is not dict:
        return _GENERIC_ERROR

    status_value = context.get("status")
    status = (
        _STATUS_LABELS.get(status_value.casefold())
        if type(status_value) is str
        else None
    )
    error_count = context.get("errors_count")
    if type(error_count) is not int or not 0 <= error_count <= 1_000_000:
        error_count = None

    categories: dict[str, str] = {}
    raw_categories = context.get("error_categories")
    if type(raw_categories) is list:
        for item in raw_categories[:16]:
            if type(item) is not dict:
                continue
            scope = item.get("scope")
            category = item.get("category")
            if (
                type(scope) is str
                and scope in _LANGUAGE_LABELS
                and type(category) is str
                and category in _CATEGORY_LABELS
            ):
                categories.setdefault(scope, _CATEGORY_LABELS[category])

    scopes = set(categories)
    raw_scopes = context.get("error_scopes")
    if type(raw_scopes) is list:
        scopes.update(
            scope for scope in raw_scopes[:16]
            if type(scope) is str and scope in _LANGUAGE_LABELS
        )
    if stage == "translation":
        raw_status = context.get("translation_status")
        if not status and type(raw_status) is str:
            status = _STATUS_LABELS.get(raw_status.casefold())
        counts = []
        for key, singular, plural in (
            ("blocking_review_count", "bloqueio", "bloqueios"),
            ("repair_segment_count", "trecho para corrigir", "trechos para corrigir"),
        ):
            value = context.get(key)
            if type(value) is int and 0 <= value <= 1_000_000:
                counts.append(f"{value} {singular if value == 1 else plural}")
        if counts:
            description = ", ".join(([status] if status else []) + counts)
            return "Resultado da tradução (" + description + ")"
    if not status and error_count is None and not scopes:
        return _GENERIC_ERROR

    header = "Resultado " + _STAGE_LABELS[stage]
    if status or error_count is not None:
        details = []
        if status:
            details.append(status)
        if error_count is not None:
            details.append(f"{error_count} {'erro' if error_count == 1 else 'erros'}")
        header += " (" + ", ".join(details) + ")"

    language_details = [
        f"{_LANGUAGE_LABELS[scope]}: {categories[scope]}"
        for scope in _LANGUAGE_ORDER
        if scope in categories
    ]
    if language_details:
        return header + " — " + "; ".join(language_details)
    if scopes:
        languages = ", ".join(
            _LANGUAGE_LABELS[scope]
            for scope in _LANGUAGE_ORDER
            if scope in scopes
        )
        return header + " — idiomas envolvidos: " + languages
    return header
