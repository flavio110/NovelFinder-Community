from __future__ import annotations
from typing import Any
from .resource_runtime_gateway_r34 import research_assist, route_task, status_summary

VERSION = "3.4"

def research_bridge_status() -> dict[str, Any]:
    status = status_summary()
    state = status.get("state") if isinstance(status.get("state"), dict) else {}
    return {
        "version": VERSION,
        "ready": state.get("state") == "active_local_reasoning" and bool(state.get("research_bridge_ready")),
        "provider": state.get("provider"),
        "model": state.get("model"),
        "think_required": True,
        "remote_automatic": False,
        "automatic_spend": False,
    }


def synthesize_research(evidence: str, question: str, *, max_output_tokens: int = 384) -> str:
    route = route_task("research")
    if route.get("status") != "ready":
        raise RuntimeError("R3.4 research bridge is not ready")
    prompt = (
        "Use somente as evidencias fornecidas. Se nao houver suporte suficiente, diga que falta evidencia.\n\n"
        "PERGUNTA:\n" + str(question).strip() + "\n\nEVIDENCIAS:\n" + str(evidence).strip()
    )
    return research_assist(prompt, max_output_tokens=max_output_tokens)
