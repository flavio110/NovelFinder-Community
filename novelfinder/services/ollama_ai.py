"""Real local Ollama HTTP client (no API key needed — talks to a locally
running `ollama serve` instance) plus an availability probe."""
from __future__ import annotations

import json as _json
from typing import Any

import requests

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434/api"
DEFAULT_OLLAMA_MODEL = "qwen3.5:2b"


def _adaptive_context_length(system: str, user: str, max_tokens: int) -> int:
    # Conservative token estimate (CJK can approach one token per char)
    # plus the requested output, rounded up to a power of two.
    chars = len(str(system or "")) + len(str(user or ""))
    needed = chars + max(0, int(max_tokens or 0))
    for size in (4096, 8192, 16384, 32768, 65536):
        if needed <= size:
            return size
    return 65536


def ollama_status(*, base_url: str = DEFAULT_OLLAMA_URL, model: str = DEFAULT_OLLAMA_MODEL, timeout: float = 2.0) -> dict[str, Any]:
    base_url = str(base_url or DEFAULT_OLLAMA_URL).rstrip("/")
    model = str(model or DEFAULT_OLLAMA_MODEL)
    try:
        response = requests.get(f"{base_url}/tags", timeout=timeout)
        response.raise_for_status()
        data = response.json()
    except requests.RequestException as exc:
        return {"available": False, "service_available": False, "model_available": False, "error": f"{type(exc).__name__}: {exc}"}
    except ValueError as exc:
        return {"available": False, "service_available": True, "model_available": False, "error": f"resposta inválida: {exc}"}

    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        return {"available": False, "service_available": True, "model_available": False,
                "error": "invalid_model_inventory"}
    # Ollama resolves an omitted tag to :latest; an explicitly requested tag
    # must not be certified by another size/version in the same model family.
    def canonical_tag(value: str) -> str:
        return value if ":" in value.rsplit("/", 1)[-1] else value + ":latest"

    wanted = canonical_tag(model)
    models = [
        item["name"] for item in data["models"]
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]
    ]
    model_available = any(canonical_tag(name) == wanted for name in models)
    return {
        "available": model_available,
        "service_available": True,
        "model_available": model_available,
        "error": "" if model_available else f"Modelo {model} não encontrado localmente.",
    }


class OllamaClient:
    def __init__(self, model: str, timeout: float, base_url: str = DEFAULT_OLLAMA_URL) -> None:
        self.model = str(model or DEFAULT_OLLAMA_MODEL)
        self.timeout = float(timeout or 60)
        self.base_url = str(base_url or DEFAULT_OLLAMA_URL).rstrip("/")

    def chat_text(self, *, system: str, user: str, max_tokens: int = 800, temperature: float = 0.2, deep_thinking: bool = False) -> tuple[str, dict[str, Any]]:
        num_ctx = _adaptive_context_length(system, user, max_tokens)
        effective_max_tokens = max(int(max_tokens), 512) if deep_thinking else int(max_tokens)
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "think": bool(deep_thinking),
            "options": {
                "temperature": float(temperature),
                "num_predict": effective_max_tokens,
                "num_ctx": num_ctx,
            },
        }
        try:
            response = requests.post(f"{self.base_url}/chat", json=payload, timeout=self.timeout)
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as exc:
            return "", {"provider": "ollama_local", "model": self.model, "error": f"{type(exc).__name__}: {exc}"}
        except ValueError as exc:
            return "", {"provider": "ollama_local", "model": self.model, "error": f"resposta inválida: {exc}"}
        message = data.get("message") or {}
        content = str(message.get("content") or "")
        thinking = str(message.get("thinking") or "")
        return content, {
            "provider": "ollama_local", "model": self.model, "num_ctx": num_ctx,
            "done_reason": str(data.get("done_reason") or ""),
            "deep_thinking": bool(deep_thinking), "thinking_chars": len(thinking),
        }

    def chat_json(self, *, system: str, user: str, schema: dict[str, Any], schema_name: str, max_tokens: int = 1200, temperature: float = 0.0) -> dict[str, Any]:
        from novelfinder.utils import extract_json_object

        instruction = (
            system.rstrip()
            + "\n\nRetorne SOMENTE um objeto JSON válido, sem comentários, seguindo este schema:\n"
            + _json.dumps(schema)[:12000]
        )
        text, metadata = self.chat_text(system=instruction, user=user, max_tokens=max_tokens, temperature=temperature)
        parsed = extract_json_object(text) if text else None
        if not isinstance(parsed, dict):
            raise RuntimeError("ollama_invalid_json: " + str(metadata.get("error") or "resposta não continha JSON válido"))
        parsed["_openrouter"] = {
            **metadata,
            "output_mode": "json_schema",
            "schema_name": str(schema_name)[:120],
            "fallback_provider": metadata.get("provider"),
        }
        return parsed
