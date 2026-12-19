"""Standalone AI chat panel. The chat shell (history, input, rendering) is
real; the actual AI call is wired to novelfinder.services.research_ai once
that module exists (Fase 2) — until then it honestly reports that no AI
backend is configured rather than fabricating a response.
"""
from __future__ import annotations

import re

from typing import Any


def _artifacts_context() -> str:
    import streamlit as st

    artifacts = st.session_state.get("last_artifacts")
    if hasattr(artifacts, "to_dict"):
        try:
            artifacts = artifacts.to_dict()
        except Exception:
            artifacts = None
    if not isinstance(artifacts, dict):
        return ""
    result = artifacts.get("result") or {}
    video = artifacts.get("video") or {}
    title = str(result.get("title") or (video.get("title") if isinstance(video, dict) else "") or "").strip()
    return f"Obra em análise: {title}" if title else ""


def render_chat() -> None:
    import streamlit as st

    from novelfinder.config import SETTINGS
    from novelfinder.services.api_credentials import load_api_credentials

    st.header("💬 Chat com IA")
    from novelfinder.services.local_media_capabilities import chat_action, registry_status
    capabilities = registry_status()["capabilities"]
    def _cap_label(name, item):
        status = dict(item.get("status") or {})
        state = "sob demanda" if item.get("on_demand") or status.get("on_demand") else ("pronto" if item.get("ready") else "indispon\u00edvel")
        if name == "worker" and bool((status.get("executor_package") or {}).get("update_pending")):
            state += " (A351 update pendente)"
        if name == "voice":
            labels = {"edge": "Edge", "sapi": "SAPI", "xtts_v2": "XTTS v2", "kokoro": "Kokoro"}
            chain = [labels.get(str(x), str(x)) for x in (item.get("fallback_order") or [])]
            details = []
            if chain:
                details.append(" → ".join(chain))
            if item.get("xtts_authorization_pending"):
                details.append("XTTS aguarda voz autorizada/licença compatível")
            if details:
                state += " (" + "; ".join(details) + ")"
        if name == "omniroute":
            if item.get("ready"):
                state += f" ({item.get('model','auto/best-free')} @ {item.get('endpoint','http://127.0.0.1:20128/v1')})"
            elif item.get("service_running") and item.get("auth_pending"):
                state = "online (API aguarda chave registrada)"
        return f"{name}: {state}"
    st.caption("Local: " + " | ".join(_cap_label(name, item) for name, item in capabilities.items()))
    codex_ready = bool((capabilities.get("codex_local") or {}).get("ready"))
    codex_mode = st.toggle(
        "Modo Codex local (read-only)",
        value=bool(st.session_state.get("chat_codex_local_mode", False)),
        key="chat_codex_local_mode",
        disabled=not codex_ready,
        help="Usa Codex CLI + Ollama local com qwen3.5-codex:2b e sandbox somente leitura.",
    )
    codex_web = False
    codex_worker = False
    if codex_mode:
        st.caption("Codex local ativo: Ollama, contexto ampliado e análise read-only. Pedidos de edição continuam no painel de aprovação.")
        option_col1, option_col2 = st.columns(2)
        codex_web = option_col1.toggle(
            "Web local (SearXNG/DDGS)", value=False, key="chat_codex_web_context",
            help="Pesquisa a web pelo broker local e entrega resultados ao Codex como contexto não confiável.",
        )
        codex_worker = option_col2.toggle(
            "Auxílio NF-WORKER01", value=False, key="chat_codex_worker_assist",
            help="Pede uma segunda análise ao worker remoto e entrega o resultado verificado ao Codex.",
        )

    credentials = load_api_credentials()
    api_key = str(credentials.get("OPENROUTER_API_KEY") or "").strip()
    ollama_enabled = bool(getattr(SETTINGS, "ollama_enabled", False))

    if "chat_history" not in st.session_state:
        st.session_state["chat_history"] = []
    if "last_local_media" not in st.session_state:
        st.session_state["last_local_media"] = {}

    for message in st.session_state["chat_history"]:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            media_path = message.get("media_path")
            if media_path and message.get("media_type") in {"image", "audio", "video"}:
                getattr(st, message["media_type"])(media_path)

    pending_edit = st.session_state.get("pending_code_edit")
    if isinstance(pending_edit, dict):
        with st.expander("Proposta de edi\u00e7\u00e3o de c\u00f3digo aguardando aprova\u00e7\u00e3o", expanded=True):
            st.caption("Nada ser\u00e1 alterado at\u00e9 voc\u00ea clicar em Aplicar edi\u00e7\u00e3o.")
            st.code(str(pending_edit.get("file") or ""), language="text")
            before_col, after_col = st.columns(2)
            before_col.markdown("**Antes**")
            before_col.code(str(pending_edit.get("before") or ""), language="python")
            after_col.markdown("**Depois**")
            after_col.code(str(pending_edit.get("after") or ""), language="python")
            apply_col, discard_col = st.columns(2)
            if apply_col.button("Aplicar edi\u00e7\u00e3o", key="chat_apply_pending_code_edit", type="primary", width="stretch"):
                from novelfinder.services.chat_router import apply_pending_edit
                applied = apply_pending_edit(pending_edit)
                if applied.get("ok"):
                    message = f"Edi\u00e7\u00e3o aplicada em `{applied.get('file')}` e validada. Backup: `{applied.get('backup')}`."
                    st.session_state["chat_history"].append({"role": "assistant", "content": message})
                    st.session_state.pop("pending_code_edit", None)
                    st.success(message)
                    st.rerun()
                else:
                    st.error("Edi\u00e7\u00e3o n\u00e3o aplicada: " + str(applied.get("reason") or applied.get("error") or "falha desconhecida"))
            if discard_col.button("Descartar proposta", key="chat_discard_pending_code_edit", width="stretch"):
                st.session_state.pop("pending_code_edit", None)
                st.rerun()

    prompt = st.chat_input("Pergunte algo sobre a obra identificada ou sobre o NovelFinder...")
    if not prompt:
        return

    if not ollama_enabled:
        from novelfinder.services.ollama_ai import ollama_status
        ollama_enabled = bool(ollama_status(
            base_url=getattr(SETTINGS, "ollama_base_url", ""),
            model=getattr(SETTINGS, "ollama_model", ""),
            timeout=2.0,
        ).get("available"))

    st.session_state["chat_history"].append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        local_action = chat_action(prompt, st.session_state["last_local_media"])
        media_path = None
        media_type = None
        pending_created = False
        if local_action is not None:
            reply = local_action["text"]
            media_path = local_action.get("media_path")
            media_type = local_action.get("media_type")
            st.markdown(reply)
            if media_path and media_type in {"image", "audio", "video"}:
                getattr(st, media_type)(media_path)
                st.session_state["last_local_media"][local_action["media_key"]] = media_path
        elif __import__("novelfinder.services.chat_router", fromlist=["detect_intent"]).detect_intent(prompt) == "modify_code":
            try:
                from novelfinder.services.chat_router import route
                from novelfinder.services.chat_session import ChatSession
                code_session = ChatSession("streamlit-code")
                for prior in st.session_state["chat_history"][:-1]:
                    role = str(prior.get("role") or "")
                    if role in {"user", "assistant"}:
                        code_session.add(role, str(prior.get("content") or ""))
                result = route(code_session, prompt)
                reply = result.text
                if result.pending_edit:
                    st.session_state["pending_code_edit"] = result.pending_edit
                    pending_created = True
                    reply += "\n\nA proposta foi preparada. Revise o painel **Proposta de edi\u00e7\u00e3o de c\u00f3digo aguardando aprova\u00e7\u00e3o** antes de aplicar."
                st.markdown(reply)
            except Exception as exc:
                reply = f"N\u00e3o foi poss\u00edvel preparar a proposta de edi\u00e7\u00e3o: {exc}"
                st.error(reply)
        elif codex_mode:
            try:
                from novelfinder.services.local_codex_bridge import ask_local_codex
                result = ask_local_codex(
                    prompt, timeout=180 if codex_worker else 120,
                    use_web=bool(codex_web), use_worker=bool(codex_worker),
                )
                reply = str(result.get("text") or result.get("reason") or "Falha no Codex local.")
                if result.get("ok"):
                    st.markdown(reply)
                else:
                    st.warning(reply)
            except Exception as exc:
                reply = f"Não foi possível consultar o Codex local: {exc}"
                st.error(reply)
        elif not api_key and not ollama_enabled:
            reply = "Nenhuma IA configurada. Adicione uma chave OpenRouter ou ative o Ollama local em Configuração → Chaves de API."
            st.warning(reply)
        else:
            try:
                from novelfinder.services.research_ai import ResearchAIClient

                client: Any = ResearchAIClient(
                    openrouter_api_key=api_key,
                    openrouter_model=getattr(SETTINGS, "openrouter_model", "") or "openrouter/free",
                    timeout=getattr(SETTINGS, "openrouter_timeout", 60.0),
                    gemini_api_key="",
                    gemini_model="auto",
                    use_gemini_fallback=False,
                    ollama_enabled=True,
                    ollama_base_url=getattr(SETTINGS, "ollama_base_url", ""),
                    ollama_model=getattr(SETTINGS, "ollama_model", ""),
                    prefer_local=True,
                )
                context = _artifacts_context()
                system_prompt = "Você é o assistente do NovelFinder. Responda em português, de forma direta e objetiva."
                if context:
                    system_prompt += " " + context
                deep_thinking = bool(re.search(r"(?i)\b(pense profundamente|modo profundo|deep think|deep thinking|raciocine profundamente)\b", prompt))
                reply, _ = client.chat_text(system=system_prompt, user=prompt, max_tokens=1400 if deep_thinking else 800, deep_thinking=deep_thinking)
                reply = reply or "Não foi possível obter uma resposta agora."
            except Exception as exc:
                reply = f"Não foi possível consultar a IA: {exc}"
            st.markdown(reply)

    st.session_state["chat_history"].append({"role": "assistant", "content": reply,
                                              "media_path": media_path, "media_type": media_type})
    if pending_created:
        st.rerun()
