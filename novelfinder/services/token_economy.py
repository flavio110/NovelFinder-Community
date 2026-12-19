"""Economia de tokens: gratuito primeiro, tetos, cache e registro.

Politica em ``docs/autonomia/ECONOMIA_DE_TOKENS.md`` (diretriz do
Flavio, 2026-12-19): reduzir o consumo de tokens em tudo que for
possivel, nesta ordem de rotas:

1. ``local``: modelos locais (Ollama), custo zero.
2. ``gratuito``: vias gratuitas: Groq Free e Gemini Free por API, e os
   planos gratuitos de ChatGPT e Claude pelo chat web (departamento
   de IAs pelo navegador), dentro dos limites de cada plano.
3. ``assinatura``: assinaturas que o Flavio ja paga (ChatGPT Business
   e Claude Pro) pelo chat, quando o gratuito nao da conta.
4. ``api_paga``: API paga, decisao do Muse apenas com necessidade
   comprovada (criterio na politica), teto por tarefa e por dia, e
   registro de cada uso com motivo no log de autonomia. Cadastrar
   metodo de pagamento novo ou assinar plano novo continua proibido.

Este modulo e a peca mecanica da politica: tetos de saida por tipo de
tarefa, cache de respostas por hash da entrada (deduplicacao de
chamadas identicas), compactacao de historico, registro de consumo
por tarefa no log unico de autonomia e o portao de necessidade do
uso pago. Ele NAO faz chamadas de rede.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

VERSION = "1.0-token-economy"

# Ordem canonica de rotas (gratuito primeiro, pago so quando necessario).
ROUTE_ORDER: tuple[dict[str, Any], ...] = (
    {"nivel": 1, "rota": "local", "custo": "zero",
     "exemplos": "Ollama local (principal e worker)"},
    {"nivel": 2, "rota": "gratuito", "custo": "zero dentro da cota",
     "exemplos": "Groq Free, Gemini Free, ChatGPT free e Claude free pelo chat web"},
    {"nivel": 3, "rota": "assinatura", "custo": "ja pago",
     "exemplos": "ChatGPT Business e Claude Pro pelo chat (navegador)"},
    {"nivel": 4, "rota": "api_paga", "custo": "por uso, com teto",
     "exemplos": "API paga somente com necessidade comprovada e registro"},
)

# Tetos de saida por tipo de tarefa (tokens). Tarefa sem teto definido
# usa DEFAULT_OUTPUT_CAP. O teto nunca sobe um pedido: so limita.
TASK_OUTPUT_CAPS: dict[str, int] = {
    "classify": 300,
    "classification": 300,
    "extract": 600,
    "metadata": 400,
    "title": 600,
    "seo": 800,
    "caption": 600,
    "summarize": 800,
    "log_summary": 600,
    "reviewer": 2000,
    "review": 1500,
    "translation_segment": 1200,
    "subtitle_repair": 1200,
    "chat": 1000,
    "qa": 1200,
}
DEFAULT_OUTPUT_CAP = 1000
MIN_OUTPUT_TOKENS = 64

# Tetos do uso pago (politica, 2026-12-19): decisao do Muse somente
# com necessidade comprovada; valores em USD por tarefa e por dia.
TETO_PAGO_TAREFA_USD = 0.50
TETO_PAGO_DIA_USD = 5.00

# Tipos de tarefa cuja resposta pode ser reutilizada por cache: sao
# tarefas de entrada fechada e saida curta/deterministica. Traducao e
# dublagem NAO entram: o cache delas e o cache proprio de segmentos.
CACHEABLE_TASKS = frozenset({
    "reviewer", "review", "classify", "classification", "extract",
    "metadata", "title", "seo", "summarize", "log_summary",
})
CACHE_TTL_SECONDS = 7 * 24 * 3600
CACHE_MAX_TEMPERATURE = 0.3


def estimate_tokens(text: str | None) -> int:
    """Estimativa conservadora sem dependencia de tokenizer."""
    if not text:
        return 0
    return max(1, (len(str(text)) + 2) // 3)


def cap_output_tokens(task_type: str, requested: int | None = None) -> int:
    """Aplica o teto de saida da tarefa; nunca aumenta o pedido."""
    cap = TASK_OUTPUT_CAPS.get(str(task_type or "").strip().casefold(), DEFAULT_OUTPUT_CAP)
    if requested is None:
        return max(MIN_OUTPUT_TOKENS, cap)
    return max(MIN_OUTPUT_TOKENS, min(int(requested), cap))


def _root(root: Path | None = None) -> Path:
    if root is not None:
        return Path(root)
    from novelfinder.core.config import derive_project_root

    return derive_project_root()


def cache_dir(root: Path | None = None) -> Path:
    return _root(root) / "data" / "autonomia" / "token_cache"


def cache_key(*, provider: str, model: str, task_type: str, system: str,
              user: str, max_tokens: int, temperature: float) -> str:
    """Hash estavel da chamada: mesma entrada, mesma chave."""
    canonical = json.dumps({
        "provider": str(provider or "").casefold(),
        "model": str(model or ""),
        "task_type": str(task_type or "").casefold(),
        "system": str(system or ""),
        "user": str(user or ""),
        "max_tokens": int(max_tokens),
        "temperature": round(float(temperature), 2),
    }, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def cache_get(key: str, *, root: Path | None = None,
              ttl_seconds: int = CACHE_TTL_SECONDS) -> dict[str, Any] | None:
    """Le uma resposta em cache; vencida ou ilegivel vale como ausente."""
    path = cache_dir(root) / f"{key}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if time.time() - float(data.get("quando") or 0) > ttl_seconds:
            return None
        if not str(data.get("text") or "").strip():
            return None
        return data
    except Exception:
        return None


def cache_put(key: str, *, text: str, provider: str, model: str,
              task_type: str, root: Path | None = None) -> Path:
    """Grava resposta no cache de forma atomica."""
    folder = cache_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{key}.json"
    payload = {
        "version": VERSION,
        "quando": time.time(),
        "provider": str(provider or ""),
        "model": str(model or ""),
        "task_type": str(task_type or ""),
        "text": str(text or ""),
        "tokens_saida_estimados": estimate_tokens(text),
    }
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(folder))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        os.replace(temp_name, path)
    finally:
        try:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        except OSError:
            pass
    return path


def log_path(root: Path | None = None) -> Path:
    return _root(root) / "data" / "autonomia" / "intervencoes.jsonl"


def registrar_uso(*, departamento: str, tarefa: str, rota: str,
                  provedor: str = "", modelo: str = "",
                  tokens_entrada: int = 0, tokens_saida: int = 0,
                  tokens_reais: bool = False, cache_hit: bool = False,
                  custo_usd: float | None = None, motivo: str = "",
                  root: Path | None = None) -> Path:
    """Registra um uso de LLM no log unico de autonomia (JSONL).

    Uso pago (``rota='api_paga'``) exige ``motivo``: sem motivo o
    registro levanta ValueError, porque a politica manda cada uso
    pago ser relatado ao Flavio com a razao.
    """
    if rota == "api_paga" and not str(motivo or "").strip():
        raise ValueError("uso pago exige motivo registrado")
    detalhe = (
        f"tarefa={tarefa} rota={rota} provedor={provedor or '-'} "
        f"modelo={modelo or '-'} entrada={int(tokens_entrada)} "
        f"saida={int(tokens_saida)} "
        f"{'reais' if tokens_reais else 'estimados'}"
    )
    if cache_hit:
        detalhe += " cache_hit=sim (chamada evitada)"
    if custo_usd is not None:
        detalhe += f" custo_usd={float(custo_usd):.4f}"
    if motivo:
        detalhe += f" motivo={motivo}"
    row = {
        "contexto": "economia_tokens",
        "tipo": "uso_pago" if rota == "api_paga" else "uso_llm",
        "departamento": str(departamento or "custo_provedores"),
        "acao": str(tarefa or "llm"),
        "detalhe": detalhe,
        "automatica": True,
        "quando": time.time(),
        "tokens_entrada": int(tokens_entrada),
        "tokens_saida": int(tokens_saida),
        "tokens_reais": bool(tokens_reais),
        "cache_hit": bool(cache_hit),
    }
    path = log_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


_RESULTADOS_NECESSIDADE = frozenset({
    "qualidade_insuficiente", "prazo_impossivel", "indisponivel",
})
ROTAS_NAO_PAGAS = frozenset({"local", "gratuito", "assinatura"})


def avaliar_uso_pago(*, evidencias: Sequence[Mapping[str, Any]],
                     custo_estimado_usd: float,
                     gasto_pago_dia_usd: float,
                     teto_tarefa_usd: float = TETO_PAGO_TAREFA_USD,
                     teto_dia_usd: float = TETO_PAGO_DIA_USD) -> dict[str, Any]:
    """Portao de necessidade do uso pago (decisao delegada ao Muse).

    Permite somente quando TODAS as condicoes valem:

    - existe evidencia de tentativa em rota nao paga (local, gratuito
      ou assinatura) com resultado ``qualidade_insuficiente``,
      ``prazo_impossivel`` ou ``indisponivel`` e detalhe preenchido;
    - o custo estimado cabe no teto por tarefa;
    - o total do dia, somado o custo estimado, cabe no teto diario.

    Sem evidencia ou fora do teto, a resposta e nao permitir, com os
    motivos nomeados. Cadastrar metodo de pagamento novo ou assinar
    plano novo NUNCA passa por este portao: continua proibido.
    """
    motivos: list[str] = []
    evidencia_valida = False
    for item in evidencias or ():
        rota = str(item.get("rota") or "").strip().casefold()
        resultado = str(item.get("resultado") or "").strip().casefold()
        detalhe = str(item.get("detalhe") or "").strip()
        if rota in ROTAS_NAO_PAGAS and resultado in _RESULTADOS_NECESSIDADE and detalhe:
            evidencia_valida = True
            break
    if not evidencia_valida:
        motivos.append("sem_evidencia_de_necessidade")
    custo = max(0.0, float(custo_estimado_usd or 0.0))
    if custo > float(teto_tarefa_usd):
        motivos.append("acima_do_teto_por_tarefa")
    if max(0.0, float(gasto_pago_dia_usd or 0.0)) + custo > float(teto_dia_usd):
        motivos.append("acima_do_teto_diario")
    return {
        "permitido": not motivos,
        "motivos": motivos,
        "custo_estimado_usd": round(custo, 6),
        "teto_tarefa_usd": float(teto_tarefa_usd),
        "teto_dia_usd": float(teto_dia_usd),
    }


def _primeira_sentenca(text: str, limite: int = 120) -> str:
    texto = re.sub(r"\s+", " ", str(text or "")).strip()
    corte = re.split(r"(?<=[.!?])\s", texto, maxsplit=1)[0]
    return corte[:limite].strip()


def compactar_historico(mensagens: Sequence[Mapping[str, Any]], *,
                        orcamento_tokens: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compacta um historico de chat para caber no orcamento.

    Mantem a primeira mensagem (instrucao) e as ultimas que couberem;
    as do meio viram UMA mensagem-resumo extrativa (primeira sentenca
    de cada uma, com teto), marcada como resumo automatico. Retorna
    ``(mensagens, stats)`` com tokens antes/depois estimados.
    """
    lista = [dict(m) for m in mensagens or ()]
    antes = sum(estimate_tokens(str(m.get("content") or "")) for m in lista)
    stats = {"mensagens_antes": len(lista), "mensagens_depois": len(lista),
             "tokens_antes": antes, "tokens_depois": antes,
             "economia_tokens": 0, "compactado": False}
    if not lista or antes <= max(0, int(orcamento_tokens)):
        return lista, stats
    orcamento = max(64, int(orcamento_tokens))
    primeira = lista[0]
    resto = lista[1:]
    mantidas: list[dict[str, Any]] = []
    usados = estimate_tokens(str(primeira.get("content") or ""))
    for mensagem in reversed(resto):
        custo = estimate_tokens(str(mensagem.get("content") or ""))
        if usados + custo > orcamento and mantidas:
            break
        mantidas.append(mensagem)
        usados += custo
    mantidas.reverse()
    omitidas = resto[: len(resto) - len(mantidas)]
    if not omitidas:
        return lista, stats
    resumo = "; ".join(
        _primeira_sentenca(str(m.get("content") or ""), 80) for m in omitidas
    )[:600]
    marcador = {
        "role": "system",
        "content": (
            f"[resumo automatico de {len(omitidas)} mensagens anteriores, "
            f"gerado por economia de tokens] {resumo}"
        ),
    }
    resultado = [primeira, marcador, *mantidas]
    depois = sum(estimate_tokens(str(m.get("content") or "")) for m in resultado)
    if depois >= antes:
        # Resumo extrativo nao economizou (mensagens longas e parecidas):
        # cai para o marcador curto, sem o texto resumido.
        marcador = {
            "role": "system",
            "content": (
                f"[resumo automatico de {len(omitidas)} mensagens anteriores, "
                "gerado por economia de tokens]"
            ),
        }
        resultado = [primeira, marcador, *mantidas]
        depois = sum(estimate_tokens(str(m.get("content") or "")) for m in resultado)
    stats.update({"mensagens_depois": len(resultado), "tokens_depois": depois,
                  "economia_tokens": max(0, antes - depois), "compactado": True})
    return resultado, stats
