"""Chat router: intent detection, ContentPolicyJudge, tool dispatch.

Tools wired:
  web_search       → novelfinder.services.search.web_search
  generate_image   → diffusers local pipeline (adult or standard)
  read_code        → safe read of project .py files
  modify_code      → AI proposes edit; UI shows diff + confirm button
  project_status   → reads recent analysis results from data/analyses/
"""
from __future__ import annotations

import re
import time
import os
import py_compile
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from novelfinder.services.chat_session import ChatSession

_NF_ROOT = Path(__file__).resolve().parents[2]


# ── Intent detection (ordered, first match wins) ─────────────────────────────

_INTENT_PATTERNS: list[tuple[str, str]] = [
    # Video / pipeline redirects
    ("analyze_video",       r"\b(identifica|qual (anime|novel|obra|manhwa|manhua|webtoon)|analis[ae] (o )?v[ií]deo|que (obra|anime|série)|investigate|identify (this|the))\b"),
    ("translate",           r"\b(traduz|traduzir|translate|tradução|traducao|translate this)\b"),
    ("dub",                 r"\b(dubla|dublar|dublagem|dubbing|dub\b)\b"),
    # Image generation
    ("generate_adult_image",r"(?i)(gera?|cria?|make|draw|desenha|pinta)\b.{0,80}\b(imagem|image|foto|picture|art|ilustra)\b.{0,80}\b(sex|erotico|erotic|adulto?\b|nsfw|lewd|hentai|18\+|explicit)\b"),
    ("generate_adult_image",r"(?i)\b(sex|erotico|erotic|nsfw|lewd|hentai|18\+|explicit)\b.{0,80}\b(imagem|image|foto|picture)\b"),
    ("generate_image",      r"(?i)\b(gera?|cria?|make|draw|desenha|pinta|generate|create)\b.{0,80}\b(imagem|image|foto|picture|artwork|ilustra[çc]ão?)\b"),
    # Adult text
    ("adult_write",         r"(?i)\b(escreve|cria|crie|faz|fa[cç]a|gera|generate|write|create)\b.{0,80}\b(sex|erotico|erotic|adulto?\b|nsfw|lewd|hentai|18\+|explicit|cena (de )?sexo)\b"),
    ("adult_write",         r"(?i)\b(sex|erotico|erotic|nsfw|lewd|hentai|18\+|cena (de )?sexo)\b.{0,80}\b(escreve|cria|crie|gera|generate|write)\b"),
    ("adult_analysis",      r"(?i)\b(analis[ae]|classifica|identifica|review|avalia)\b.{0,60}\b(adult|adulto|nsfw|erotic|hentai|18\+|explicit)\b"),
    # Code operations
    ("modify_code",         r"(?i)\b(altere?|alterar|modifique?|modificar|mude|mudar|edite?|editar|proponha(?:\s+uma)?\s+edi(?:c|\u00e7)(?:a|\u00e3)o|proponha\s+mudan(?:c|\u00e7)a|change|edit|fix|corrija|corrigir|melhore?|melhorar|refatora?|refatorar|refactor)\b.{0,100}\b(c(?:o|\u00f3)digo|code|arquivo|file|fun(?:c|\u00e7)(?:a|\u00e3)o|function|\.py|app\.py|novelfinder)\b"),
    ("read_code",           r"(?i)\b(leia?|mostre?|show|exibe?|read|veja?|abra?|open)\b.{0,80}\b(código|code|arquivo|file|\.py|app\.py|novelfinder)\b"),
    ("modify_code",         r"(?i)\b(novelfinder|app\.py|\.py|arquivo|file|c(?:o|\u00f3)digo|code)\b.{0,100}\b(altere?|alterar|modifique?|modificar|mude|mudar|edite?|editar|proponha(?:\s+uma)?\s+edi(?:c|\u00e7)(?:a|\u00e3)o|change|edit|fix|corrija|corrigir|melhore?|melhorar|refatora?|refatorar)\b"),
    # Project status
    ("project_status",      r"(?i)\b(status|estado|andamento|progresso|progress|análise(s)?|analysis|projetos?|projects?|jobs?|que analise|que obras)\b"),
    # Web search
    ("web_search",          r"(?i)\b(pesquisa|pesquise?|busca|busque?|search|procura|procure?|me (diz|fala|conta)|o que [eé]|quem [eé]|quando foi|onde fica|como funciona|what is|who is|find info|find out)\b"),
]

_ADULT_INTENTS = frozenset({"adult_write", "adult_analysis", "generate_adult_image"})
_REDIRECT_INTENTS = frozenset({"analyze_video", "translate", "dub"})


def detect_intent(text: str) -> str:
    for intent, pattern in _INTENT_PATTERNS:
        if re.search(pattern, text, re.I | re.S):
            return intent
    return "chat"


# ── Result ───────────────────────────────────────────────────────────────────

@dataclass
class ChatResult:
    text: str
    ai_used: str
    intent: str
    tool_output: dict[str, Any] | None = None
    error: str | None = None
    elapsed: float = 0.0
    pending_edit: dict[str, Any] | None = None  # {file, before, after}
    image_path: str | None = None              # path to generated image


# ── System prompts ────────────────────────────────────────────────────────────

_BASE_SYSTEM = (
    "Voc\u00ea \u00e9 o assistente de IA do NovelFinder, sistema local especializado em "
    "identifica\u00e7\u00e3o de obras (novels, manhwa, anime, webtoon), tradu\u00e7\u00e3o, dublagem e pesquisa. "
    "Responda em portugu\u00eas do Brasil de forma direta, objetiva e \u00fatil. "
    "Quando for propor uma edi\u00e7\u00e3o de c\u00f3digo, use EXATAMENTE este formato:\n\n"
    "ARQUIVO: <caminho relativo ao projeto>\n"
    "ANTES:\n```python\n<c\u00f3digo original exato>\n```\n"
    "DEPOIS:\n```python\n<c\u00f3digo novo exato>\n```\n"
)

_WEB_SYSTEM = _BASE_SYSTEM + (
    "\nOs resultados de pesquisa ser\u00e3o fornecidos no contexto; use-os para responder "
    "de forma precisa, citando as informa\u00e7\u00f5es encontradas."
)

_CODE_SYSTEM = (
    _BASE_SYSTEM
    + "\nVoc\u00ea pode ler e propor modifica\u00e7\u00f5es em arquivos do projeto NovelFinder. "
    "Ao propor uma edi\u00e7\u00e3o, use o formato ARQUIVO/ANTES/DEPOIS acima. "
    "Se for apenas leitura, analise o c\u00f3digo e responda \u00e0 pergunta do usu\u00e1rio."
)


def _adult_system() -> str:
    from novelfinder.services.sovereign_ai import load_sovereign_policy
    policy = load_sovereign_policy()
    return policy.local_system_prefix() + "\nTAREFA DO M\u00d3DULO:\n" + _BASE_SYSTEM


# ── AI client ────────────────────────────────────────────────────────────────

def _build_client():
    from novelfinder.config import SETTINGS
    from novelfinder.services.research_ai import ResearchAIClient
    from novelfinder.services.ollama_ai import DEFAULT_OLLAMA_URL, DEFAULT_OLLAMA_MODEL
    s = SETTINGS
    return ResearchAIClient(
        openrouter_api_key=getattr(s, "openrouter_api_key", "") or "",
        openrouter_model=getattr(s, "openrouter_model", "") or "",
        timeout=getattr(s, "openrouter_timeout", 60),
        gemini_api_key=getattr(s, "gemini_api_key", "") or "",
        gemini_model=getattr(s, "gemini_model", "auto") or "auto",
        use_gemini_fallback=getattr(s, "use_gemini_fallback", True),
        ollama_enabled=True,
        ollama_base_url=DEFAULT_OLLAMA_URL,
        ollama_model=DEFAULT_OLLAMA_MODEL,
        prefer_local=True,
        allow_local_only=False,
        use_omniroute_fallback=True,
        omniroute_model="auto/best-free",
        omniroute_timeout=min(float(getattr(s, "openrouter_timeout", 60) or 60), 12.0),
    )


# ── Tool: web search ──────────────────────────────────────────────────────────

def _extract_search_query(message: str) -> str:
    """Strip common question prefixes to get a clean search query."""
    cleaned = re.sub(
        r"(?i)^\s*(pesquise?|busque?|search|procure?|me (diz[ae]?|fala|conta)|find info about|find out about)\s*(sobre|about)?\s*",
        "", message, count=1,
    ).strip()
    return cleaned or message


def _tool_web_search(message: str) -> dict[str, Any]:
    query = _extract_search_query(message)
    try:
        from novelfinder.services.search import web_search
        raw = web_search([query], results_per_query=6)
        results = [
            {"title": r.get("title", ""), "snippet": r.get("snippet", ""), "url": r.get("url", "")}
            for r in (raw or [])[:6]
        ]
        return {"ok": True, "query": query, "results": results}
    except Exception as exc:
        return {"ok": False, "query": query, "results": [], "error": str(exc)}


def _format_search_results(results: list[dict[str, Any]]) -> str:
    if not results:
        return "Nenhum resultado encontrado."
    return "\n".join(
        f"- {r['title']}: {r['snippet']}"
        for r in results
        if r.get("title") or r.get("snippet")
    )[:2000]


# ── Tool: image generation ────────────────────────────────────────────────────

def _image_backend_ready(*, adult: bool) -> dict[str, Any]:
    try:
        if adult:
            from novelfinder.services.adult_creative_studio import image_backend_status
            return image_backend_status(_NF_ROOT)
        else:
            from novelfinder.services.creative_cover_agent import image_backend_status
            return image_backend_status(_NF_ROOT)
    except Exception as exc:
        return {"ready": False, "reason": str(exc)}


_DIFFUSION_CACHE = None


def _diffusion_cache():
    """Process-wide diffusion pipeline cache, evicted after 300 s idle."""
    global _DIFFUSION_CACHE
    if _DIFFUSION_CACHE is None:
        from novelfinder.services.model_idle_cache import IdleModelCache

        _DIFFUSION_CACHE = IdleModelCache(idle_seconds=300.0)
    return _DIFFUSION_CACHE


def _tool_generate_image(prompt: str, *, adult: bool) -> dict[str, Any]:
    status = _image_backend_ready(adult=adult)
    if not status.get("ready"):
        reason = status.get("reason", "GENERIC_LOCAL_MODEL_NOT_CONFIGURED")
        return {
            "ok": False,
            "image_path": None,
            "error": "backend_not_ready",
            "reason": reason,
            "help": (
                "Para gerar imagens, configure um modelo Stable Diffusion local:\n"
                "1. Instale: `pip install diffusers transformers accelerate torch`\n"
                "2. Baixe um modelo compatível (ex: `stable-diffusion-v1-5`)\n"
                "3. Configure `NOVELFINDER_ADULT_IMAGE_MODEL` ou `NOVELFINDER_COVER_IMAGE_MODEL` "
                "apontando para a pasta do modelo."
            ),
        }
    model_path = status.get("model_path", "")
    full_prompt = prompt
    if adult:
        from novelfinder.services.sovereign_ai import load_sovereign_policy
        policy = load_sovereign_policy()
        if not policy.allow_lawful_adult_content:
            return {"ok": False, "error": "adult_blocked_by_policy"}
        full_prompt = (
            "fictional synthetic adult characters, clearly age 25 or older, "
            f"consensual mature scene, no real person, {prompt}"
        )
    try:
        import torch
        from diffusers import DiffusionPipeline
        import tempfile

        dtype = torch.float32 if Path(model_path).name.casefold() == "tiny-sd" else (torch.float16 if torch.cuda.is_available() else torch.float32)
        device = "cuda" if torch.cuda.is_available() else "cpu"

        def _load_pipe():
            loaded = DiffusionPipeline.from_pretrained(model_path, local_files_only=True, dtype=dtype)
            loaded = loaded.to(device)
            loaded.safety_checker = None  # owner-controlled local model, policy enforced upstream
            return loaded

        with _diffusion_cache().acquire((str(model_path), str(dtype), device), _load_pipe) as pipe:
            result = pipe(full_prompt, num_inference_steps=25)
        image = result.images[0]

        out_dir = _NF_ROOT / "data" / "chat_images"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"chat_{int(time.time())}.png"
        image.save(str(out_path))

        return {"ok": True, "image_path": str(out_path)}
    except Exception as exc:
        return {"ok": False, "image_path": None, "error": str(exc)}


# ── Tool: read project file ───────────────────────────────────────────────────

def _safe_code_path(raw: str) -> Path | None:
    """Return resolved path if it's within allowed project code paths, else None."""
    try:
        from novelfinder.services.full_autonomy_mode import is_project_code_path
    except ImportError:
        return None
    path = Path(raw.strip())
    if not path.is_absolute():
        path = _NF_ROOT / path
    if is_project_code_path(_NF_ROOT, path, allow_new=False):
        return path.resolve()
    return None


def _extract_file_path(message: str) -> str:
    """Try to extract a file path mentioned in the message."""
    # Match patterns like novelfinder/services/foo.py or app.py or .\foo\bar.py
    patterns = [
        r"([a-zA-Z0-9_\\/.]+\.py)",
        r"([a-zA-Z0-9_\\/.]+\.json)",
        r"([a-zA-Z0-9_\\/.]+\.toml)",
    ]
    for pat in patterns:
        match = re.search(pat, message)
        if match:
            return match.group(1).replace("\\", "/")
    return ""


def _tool_read_file(message: str) -> dict[str, Any]:
    raw = _extract_file_path(message)
    if not raw:
        return {"ok": False, "error": "Não consegui identificar o arquivo na mensagem. Especifique o caminho, ex: `novelfinder/services/dubbing.py`."}
    path = _safe_code_path(raw)
    if path is None:
        return {"ok": False, "error": f"Arquivo `{raw}` não está em um caminho de código autorizado ou não existe."}
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
        lines = content.splitlines()
        # Limit to first 300 lines to avoid flooding the context
        truncated = len(lines) > 300
        preview = "\n".join(lines[:300])
        return {"ok": True, "path": str(path.relative_to(_NF_ROOT)), "content": preview, "truncated": truncated, "total_lines": len(lines)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# ── Tool: parse AI-proposed edit ──────────────────────────────────────────────

def _parse_edit_proposal(ai_text: str) -> dict[str, Any] | None:
    """Parse ARQUIVO / ANTES / DEPOIS format from AI response."""
    file_match = re.search(r"ARQUIVO:\s*(.+?)[\n\r]", ai_text)
    before_match = re.search(r"ANTES:\s*```(?:python)?\s*(.*?)```", ai_text, re.S)
    after_match = re.search(r"DEPOIS:\s*```(?:python)?\s*(.*?)```", ai_text, re.S)
    if not (file_match and before_match and after_match):
        return None
    return {
        "file": file_match.group(1).strip().strip("`").strip(),
        "before": before_match.group(1),
        "after": after_match.group(1),
    }


def apply_pending_edit(pending: dict[str, Any]) -> dict[str, Any]:
    """Apply one AI-proposed edit after explicit UI approval.

    The path must already be authorized project code, the BEFORE block must
    match exactly once, and Python edits must compile. A backup is retained
    under data/chat_code_backups and a failed compile is rolled back.
    """
    if not isinstance(pending, dict):
        return {"ok": False, "reason": "invalid_pending_edit"}
    raw_file = str(pending.get("file") or "").strip()
    before = str(pending.get("before") or "")
    after = str(pending.get("after") or "")
    path = _safe_code_path(raw_file)
    if path is None or not path.is_file():
        return {"ok": False, "reason": "unauthorized_or_missing_path", "file": raw_file}
    try:
        original = path.read_text(encoding="utf-8")
    except Exception as exc:
        return {"ok": False, "reason": "read_failed", "error": f"{type(exc).__name__}: {exc}"}
    matches = original.count(before) if before else 0
    if matches != 1:
        return {"ok": False, "reason": "before_block_must_match_exactly_once", "matches": matches}
    relative = path.resolve().relative_to(_NF_ROOT.resolve())
    backup = _NF_ROOT / "data" / "chat_code_backups" / (str(int(time.time() * 1000)) + "_" + "__".join(relative.parts))
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, backup)
    updated = original.replace(before, after, 1)
    temp = path.with_suffix(path.suffix + ".chat-edit.tmp")
    try:
        temp.write_text(updated, encoding="utf-8")
        os.replace(temp, path)
        if path.suffix.casefold() == ".py":
            py_compile.compile(str(path), doraise=True)
    except Exception as exc:
        try:
            shutil.copy2(backup, path)
        except Exception:
            pass
        try:
            temp.unlink(missing_ok=True)
        except Exception:
            pass
        return {"ok": False, "reason": "validation_failed_rolled_back", "error": f"{type(exc).__name__}: {exc}", "backup": str(backup)}
    return {"ok": True, "file": str(relative), "backup": str(backup), "compiled": path.suffix.casefold() == ".py"}


# ── Prompt assembly ───────────────────────────────────────────────────────────

def _user_with_history(message: str, session: ChatSession, max_hist: int = 3000) -> str:
    history = session.history_prompt(max_chars=max_hist)
    if history:
        return f"[Histórico da conversa]\n{history}\n\n[Mensagem atual]\n{message}"
    return message


def _user_with_search(message: str, tool_output: dict[str, Any], session: ChatSession) -> str:
    snippets = _format_search_results(tool_output.get("results", []))
    history = session.history_prompt(max_chars=2000)
    parts: list[str] = []
    if history:
        parts.append(f"[Histórico]\n{history}")
    parts.append(f"[Resultados de pesquisa web para '{tool_output.get('query', '')}']")
    parts.append(snippets)
    parts.append(f"[Pergunta]\n{message}")
    return "\n\n".join(parts)


def _user_with_file(message: str, tool_output: dict[str, Any], session: ChatSession) -> str:
    path = tool_output.get("path", "")
    content = tool_output.get("content", "")
    trunc = " (primeiras 300 linhas)" if tool_output.get("truncated") else ""
    history = session.history_prompt(max_chars=1500)
    parts: list[str] = []
    if history:
        parts.append(f"[Histórico]\n{history}")
    parts.append(f"[Conteúdo do arquivo `{path}`{trunc}]\n```python\n{content}\n```")
    parts.append(f"[Solicitação do usuário]\n{message}")
    return "\n\n".join(parts)


# ── Tool: project status ──────────────────────────────────────────────────────

def _tool_project_status() -> dict[str, Any]:
    analyses_dir = _NF_ROOT / "data" / "analyses"
    if not analyses_dir.is_dir():
        return {"ok": True, "analyses": [], "message": "Nenhuma análise encontrada."}
    import json
    results: list[dict[str, Any]] = []
    for item in sorted(analyses_dir.iterdir(), key=lambda p: p.stat().st_mtime if p.is_dir() else 0, reverse=True)[:10]:
        if not item.is_dir():
            continue
        result_file = item / "result.json"
        if result_file.is_file():
            try:
                data = json.loads(result_file.read_text(encoding="utf-8"))
                ident = data.get("identification") or {}
                results.append({
                    "id": item.name,
                    "title": ident.get("portuguese_name") or ident.get("english_name") or item.name,
                    "type": ident.get("type") or "",
                    "modified": item.stat().st_mtime,
                })
            except Exception:
                results.append({"id": item.name, "title": item.name, "type": "", "modified": 0})
        else:
            results.append({"id": item.name, "title": item.name, "type": "", "modified": 0})
    return {"ok": True, "analyses": results}


# ── Redirect messages ─────────────────────────────────────────────────────────

_REDIRECT_MSGS = {
    "analyze_video": (
        "Para **identificar uma obra** por vídeo, use a aba **🔎 Identificar Obra** "
        "e cole a URL do vídeo."
    ),
    "translate": (
        "Para **traduzir**, use a aba **🔎 Identificar Obra** após identificar a obra. "
        "O sistema suporta tradução automática com revisão por IA."
    ),
    "dub": (
        "Para **dublar**, use a aba **🔎 Identificar Obra** após a tradução. "
        "Múltiplos backends de TTS estão disponíveis (Chatterbox, XTTS, Kokoro, Edge TTS)."
    ),
}


# ── Main entry ────────────────────────────────────────────────────────────────

def route(session: ChatSession, message: str) -> ChatResult:
    """Detect intent → judge policy → dispatch tool → call AI → return ChatResult."""
    t0 = time.perf_counter()
    intent = detect_intent(message)

    # ── Pipeline redirects ────────────────────────────────────────────────────
    if intent in _REDIRECT_INTENTS:
        return ChatResult(
            text=_REDIRECT_MSGS[intent],
            ai_used="router",
            intent=intent,
            tool_output={"redirect": intent},
            elapsed=time.perf_counter() - t0,
        )

    # ── Adult content policy check ────────────────────────────────────────────
    if intent in _ADULT_INTENTS:
        from novelfinder.services.sovereign_ai import load_sovereign_policy
        policy = load_sovereign_policy()
        if not policy.allow_lawful_adult_content:
            return ChatResult(
                text=(
                    "A política soberana atual não permite conteúdo adulto. "
                    "Ative em **Configurações → Política Soberana → Conteúdo adulto legal**."
                ),
                ai_used="policy_block",
                intent=intent,
                error="adult_blocked_by_policy",
                elapsed=time.perf_counter() - t0,
            )

    # ── Image generation ──────────────────────────────────────────────────────
    if intent in ("generate_image", "generate_adult_image"):
        adult = intent == "generate_adult_image"
        tool_out = _tool_generate_image(message, adult=adult)
        if tool_out.get("ok"):
            return ChatResult(
                text="Imagem gerada com sucesso.",
                ai_used="diffusers/local",
                intent=intent,
                tool_output=tool_out,
                image_path=tool_out.get("image_path"),
                elapsed=time.perf_counter() - t0,
            )
        # Backend not ready — explain to user via AI with context
        help_text = tool_out.get("help") or tool_out.get("error") or "Backend de imagem indisponível."
        return ChatResult(
            text=help_text,
            ai_used="router",
            intent=intent,
            tool_output=tool_out,
            error=tool_out.get("error"),
            elapsed=time.perf_counter() - t0,
        )

    # ── Project status ────────────────────────────────────────────────────────
    if intent == "project_status":
        tool_out = _tool_project_status()
        analyses = tool_out.get("analyses", [])
        if not analyses:
            msg = "Nenhuma análise encontrada em `data/analyses/`."
        else:
            lines = [f"**{a['title']}** (`{a['id']}`)" + (f" — {a['type']}" if a.get("type") else "") for a in analyses]
            msg = "**Análises recentes:**\n" + "\n".join(f"- {l}" for l in lines)
        return ChatResult(
            text=msg,
            ai_used="local",
            intent=intent,
            tool_output=tool_out,
            elapsed=time.perf_counter() - t0,
        )

    # ── Code read / modify ────────────────────────────────────────────────────
    if intent in ("read_code", "modify_code"):
        system = _CODE_SYSTEM
        tool_out = _tool_read_file(message)
        if not tool_out.get("ok"):
            user_prompt = _user_with_history(message, session)
        else:
            user_prompt = _user_with_file(message, tool_out, session)
        try:
            client = _build_client()
            if intent == "modify_code" and tool_out.get("ok"):
                proposal = client.chat_json(
                    system=(
                        system
                        + "\nPara esta tarefa de edicao, devolva JSON estruturado. "
                        "O campo before deve copiar EXATAMENTE um trecho existente do arquivo; "
                        "after deve conter a substituicao completa. Nao invente outro arquivo."
                    ),
                    user=user_prompt,
                    schema={
                        "file": str(tool_out.get("path") or ""),
                        "before": "trecho exato existente no arquivo",
                        "after": "trecho substituto completo",
                        "summary": "resumo curto da alteracao",
                    },
                    schema_name="novelfinder_code_edit_proposal",
                    max_tokens=700,
                    temperature=0.0,
                )
                meta = dict(proposal.pop("_openrouter", {}) or {})
                before = str(proposal.get("before") or "")
                after = str(proposal.get("after") or "")
                source = str(tool_out.get("content") or "")
                pending = None
                validation_note = ""
                if before and after and source.count(before) == 1:
                    pending = {
                        "file": str(tool_out.get("path") or ""),
                        "before": before,
                        "after": after,
                    }
                else:
                    validation_note = " A proposta nao passou na validacao de trecho exato e nao foi liberada para aplicacao."
                summary = str(proposal.get("summary") or "Proposta de edicao preparada.").strip()
                text = summary + validation_note
                if pending:
                    text += (
                        "\n\nARQUIVO: " + pending["file"]
                        + "\n\nANTES:\n```python\n" + pending["before"] + "\n```"
                        + "\n\nDEPOIS:\n```python\n" + pending["after"] + "\n```"
                    )
                ai_used = meta.get("provider") or meta.get("model") or getattr(client, "model", "ai")
            else:
                text, meta = client.chat_text(system=system, user=user_prompt, max_tokens=800)
                ai_used = meta.get("provider") or meta.get("model") or getattr(client, "model", "ai")
                pending = None
        except Exception as exc:
            return ChatResult(
                text=f"IA indispon\u00edvel: {exc}", ai_used="none", intent=intent, error=str(exc),
                elapsed=time.perf_counter() - t0,
            )
        return ChatResult(
            text=str(text),
            ai_used=str(ai_used),
            intent=intent,
            tool_output=tool_out if tool_out.get("ok") else None,
            pending_edit=pending,
            elapsed=time.perf_counter() - t0,
        )

    # ── Select system prompt ──────────────────────────────────────────────────
    if intent in _ADULT_INTENTS:
        system = _adult_system()
    elif intent == "web_search":
        system = _WEB_SYSTEM
    else:
        system = _BASE_SYSTEM

    # ── Web search tool ───────────────────────────────────────────────────────
    tool_output: dict[str, Any] | None = None
    if intent == "web_search":
        tool_output = _tool_web_search(message)
        user_prompt = _user_with_search(message, tool_output, session)
    else:
        user_prompt = _user_with_history(message, session)

    # ── AI call ───────────────────────────────────────────────────────────────
    try:
        client = _build_client()
        if intent in _ADULT_INTENTS and not policy.external_adult_allowed():
            client.allow_local_only = True
        text, meta = client.chat_text(system=system, user=user_prompt, max_tokens=2000)
        ai_used = meta.get("provider") or meta.get("model") or getattr(client, "model", "ai") or "ai"
    except Exception as exc:
        return ChatResult(
            text=(
                f"Nenhuma IA disponível. Verifique se o Ollama está em execução "
                f"ou configure uma chave de API. Detalhe: {exc}"
            ),
            ai_used="none",
            intent=intent,
            error=str(exc),
            elapsed=time.perf_counter() - t0,
        )

    return ChatResult(
        text=str(text),
        ai_used=str(ai_used),
        intent=intent,
        tool_output=tool_output,
        elapsed=time.perf_counter() - t0,
    )
