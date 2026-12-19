"""User-facing feedback for the translation-engine smoke test."""
from __future__ import annotations

from typing import Any


def translation_test_feedback(result: Any, fallback_engine: str) -> tuple[bool, str]:
    """Convert the backend's test result into a safe message for the UI."""
    if not isinstance(result, dict):
        return False, "O motor retornou uma resposta inválida."

    engine = str(result.get("engine") or fallback_engine or "Motor de tradução")
    if not result.get("ok"):
        return False, str(result.get("error") or "O motor ainda não está disponível.")

    sample = str(result.get("sample_output") or result.get("translated") or "").strip()
    if not sample:
        return False, f"{engine}: o teste terminou sem retornar texto traduzido."
    return True, f"{engine}: {sample}"
