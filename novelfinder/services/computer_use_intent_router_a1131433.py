from __future__ import annotations

import re
import unicodedata
from typing import Any

VERSION = "A1.13.14.3.3.1"
AUTOMATIC_PAID = False


CODE_TERMS = {
    "codigo",
    "código",
    "python",
    "powershell",
    "script",
    "funcao",
    "função",
    "classe",
    "pytest",
    "compilar",
    "import",
    "bug",
    "editar arquivo",
    "corrigir arquivo",
    "corrija este arquivo",
    "corrigir codigo",
    "corrigir código",
    "refatorar",
}


BROWSER_TERMS = {
    "navegador",
    "browser",
    "chrome",
    "edge",
    "site",
    "pagina",
    "página",
    "url",
    "login",
    "web",
}


VISION_TERMS = {
    "ver a tela",
    "veja a tela",
    "olhar a tela",
    "olhe a tela",
    "screenshot",
    "captura de tela",
    "imagem da tela",
    "reconhecer botao",
    "reconhecer botão",
    "achar botao",
    "achar botão",
    "encontre na tela",
}


WINDOW_ACTION_TERMS = {
    "abrir",
    "abra",
    "fechar",
    "feche",
    "clicar",
    "clique",
    "digitar",
    "digite",
    "pressionar",
    "pressione",
    "mover",
    "mova",
    "selecionar",
    "selecione",
}


WINDOW_OBJECT_TERMS = {
    "bloco de notas",
    "notepad",
    "janela",
    "programa",
    "aplicativo",
    "desktop",
    "mouse",
    "teclado",
    "botao",
    "botão",
    "menu",
    "interface",
    "explorer",
}


READ_TERMS = {
    "analisar",
    "analise",
    "resumir",
    "resuma",
    "resumo",
    "ler",
    "listar",
    "inspecionar",
    "diagnosticar",
    "verificar",
    "status",
    "auditar",
}


def _normalize(text: str) -> str:
    value = unicodedata.normalize("NFKD", str(text or "").lower().strip())
    value = "".join(char for char in value if not unicodedata.combining(char))
    return re.sub(r"\s+", " ", value)


def _hits(
    text: str,
    terms: set[str],
) -> list[str]:
    return sorted(
        term
        for term in terms
        if term in text
    )


_BROWSER_NEGATION = re.compile(
    r"\b(?:sem(?:\s+(?:abrir|usar|acessar|navegar(?:\s+no)?))?|"
    r"nao\s+(?:abra|use|acesse|navegue(?:\s+no)?|quero\s+usar))\s+"
    r"(?:o\s+)?(?:navegador|browser|chrome|edge|site|pagina|url|web)\b"
)


def _browser_is_explicitly_disabled(text: str) -> bool:
    return bool(_BROWSER_NEGATION.search(text))


def classify(
    task: str,
    *,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:

    text = _normalize(task)

    code_hits = _hits(text, CODE_TERMS)
    browser_hits = _hits(text, BROWSER_TERMS)
    if browser_hits and _browser_is_explicitly_disabled(text):
        browser_hits = []
    vision_hits = _hits(text, VISION_TERMS)

    action_hits = _hits(
        text,
        WINDOW_ACTION_TERMS,
    )

    object_hits = _hits(
        text,
        WINDOW_OBJECT_TERMS,
    )

    read_hits = _hits(
        text,
        READ_TERMS,
    )

    # ----------------------------------------------------------
    # Precedence:
    # explicit domain wins over generic words.
    # ----------------------------------------------------------

    if code_hits:
        route = "code"
        backend = "code_engine"
        needs_computer = False
        read_only = False
        execution_class = "code"

    elif browser_hits:
        route = "browser"
        backend = "browser_runtime"

        needs_computer = bool(
            action_hits
        )

        read_only = not needs_computer

        execution_class = (
            "act"
            if needs_computer
            else "observe"
        )

    elif vision_hits:
        route = "vision"
        backend = "computer_use_vision"
        needs_computer = True

        # Vision request can be observational even though
        # it requires Computer Use authority.
        read_only = not bool(action_hits)

        execution_class = (
            "observe"
            if read_only
            else "act"
        )

    elif action_hits and object_hits:
        route = "computer_use"
        backend = "computer_use_windows"
        needs_computer = True
        read_only = False
        execution_class = "act"

    elif read_hits:
        route = "read_only"
        backend = "planner"
        needs_computer = False
        read_only = True
        execution_class = "observe"

    else:
        route = "general"
        backend = "planner"
        needs_computer = False
        read_only = False
        execution_class = "none"

    return {
        "version": VERSION,
        "task": task,
        "route": route,
        "backend": backend,
        "needs_computer": needs_computer,
        "read_only": read_only,
        "execution_class": execution_class,

        "hits": {
            "code": code_hits,
            "browser": browser_hits,
            "vision": vision_hits,
            "action": action_hits,
            "object": object_hits,
            "read": read_hits,
        },

        "automatic_paid": False,
    }


def route_task(
    task: str,
    *,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:

    result = classify(
        task,
        context=context,
    )

    if result["needs_computer"]:
        from novelfinder.services.computer_use_authority_a1131432 import (
            status,
        )

        authority = status()

        result["computer_authority_ready"] = bool(
            authority.get("ready")
        )

        result["backend_priority"] = authority.get(
            "backend_priority",
            [],
        )

    return result


def capability() -> dict[str, Any]:
    return {
        "version": VERSION,
        "capability":
            "computer_use_intent_router",
        "ready": True,
        "automatic_paid": False,
        "precedence": [
            "code",
            "browser",
            "vision",
            "computer_use_windows",
            "read_only",
            "general",
        ],
    }
