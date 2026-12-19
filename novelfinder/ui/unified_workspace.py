"""Central inteligente — a curated summary/review screen, reached via the
sidebar's interface_mode toggle instead of the full technical flow. It is not
a wrapper around that flow: app.py's ~2,300-line inline translation/dubbing/
publish UI stays fully intact and independently reachable (the toggle has an
explicit "abrir controles completos" escape hatch back to it). This screen's
job is to summarize what already happened — identification, translation,
dubbing, publication readiness — and surface the human review queue that a
just-finished automatic full cycle drops items into.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional


def _work_title(result: Optional[dict]) -> str:
    result = result or {}
    return str(result.get("title") or result.get("titulo") or "Obra não identificada")


def render_unified_workspace(
    st: Any,
    *,
    video_id: str,
    transcript_path: Path,
    video_path: Path,
    multimedia_dir: Path,
    result: Optional[dict],
    scene_analysis_path: Optional[Path],
    evolutionary_memory_path: Optional[Path],
    local_ai_ready: bool,
    local_ai_model: str,
    ollama_base_url: str,
    openrouter_api_key: str,
    openrouter_model: str,
    gemini_api_key: str,
    gemini_model: str,
    use_gemini_fallback: bool,
    allow_external_services: bool,
    request_timeout: float,
    runtime_activity_store: Any,
    review_queue_store: Any,
    youtube_status: dict[str, Any],
) -> None:
    st.title(f"🧭 Central inteligente — {_work_title(result)}")
    st.caption(f"video_id: {video_id}")

    _render_ai_readiness(st, local_ai_ready=local_ai_ready, local_ai_model=local_ai_model,
                          openrouter_api_key=openrouter_api_key, gemini_api_key=gemini_api_key,
                          use_gemini_fallback=use_gemini_fallback, allow_external_services=allow_external_services)

    st.subheader("📝 Tradução")
    from novelfinder.ui.translation_status import render_translation_status
    render_translation_status(video_id=video_id)

    st.subheader("🎙️ Dublagem")
    _render_dubbing_status(st, video_path=video_path, multimedia_dir=multimedia_dir)

    st.subheader("🎬 Análise de cenas")
    if scene_analysis_path and Path(scene_analysis_path).is_file():
        st.caption("✅ Relatório de análise visual disponível em disco.")
    else:
        st.caption("Nenhuma análise de cenas persistida ainda.")

    st.subheader("📺 Publicação no YouTube")
    _render_youtube_readiness(st, youtube_status)

    st.subheader("🗂️ Fila de revisão")
    _render_review_queue(st, review_queue_store=review_queue_store, video_id=video_id)

    st.subheader("📡 Atividade em tempo real")
    _render_runtime_activity(st, runtime_activity_store=runtime_activity_store)

    if evolutionary_memory_path:
        _render_memory_summary(st, evolutionary_memory_path=evolutionary_memory_path)


def _render_ai_readiness(
    st: Any, *, local_ai_ready: bool, local_ai_model: str, openrouter_api_key: str, gemini_api_key: str,
    use_gemini_fallback: bool, allow_external_services: bool,
) -> None:
    col1, col2, col3 = st.columns(3)
    col1.metric("IA local (Qwen3/Ollama)", "pronta" if local_ai_ready else "indisponível",
                help=local_ai_model if local_ai_ready else None)
    col2.metric("OpenRouter", "configurado" if openrouter_api_key.strip() else "sem chave")
    col3.metric("Gemini (fallback)", "ativo" if (gemini_api_key.strip() and use_gemini_fallback) else "inativo")
    if not allow_external_services and not local_ai_ready:
        st.caption("⚠️ Nenhum motor de IA local pronto e serviços externos não autorizados; revisões automáticas ficarão limitadas.")


def _render_dubbing_status(st: Any, *, video_path: Path, multimedia_dir: Path) -> None:
    multimedia_dir = Path(multimedia_dir)
    stem = Path(video_path).stem
    if not multimedia_dir.is_dir():
        st.caption("Nenhuma dublagem gerada ainda.")
        return
    dubbed_videos = sorted(multimedia_dir.glob(f"{stem}.*.dubbed.mp4"))
    if not dubbed_videos:
        st.caption("Nenhuma dublagem gerada ainda.")
        return
    for dubbed_path in dubbed_videos:
        language = dubbed_path.name[len(stem) + 1:-len(".dubbed.mp4")]
        st.caption(f"✅ Dublagem em {language}: {dubbed_path.name}")


def _render_youtube_readiness(st: Any, youtube_status: dict[str, Any]) -> None:
    checklist = [
        ("Dependências instaladas", bool(youtube_status.get("dependencies_ready"))),
        ("OAuth configurado", bool(youtube_status.get("oauth_ready"))),
        ("Conta autorizada", bool(youtube_status.get("account_authorized"))),
    ]
    for label, ready in checklist:
        st.caption(("✅ " if ready else "⬜ ") + label)
    channel_name = str(youtube_status.get("channel_name") or "")
    if channel_name:
        st.caption(f"Canal: {channel_name} · privacidade padrão: {youtube_status.get('default_privacy', 'private')} "
                   f"· modo: {youtube_status.get('publication_mode', 'multilanguage')}")


def _render_review_queue(st: Any, *, review_queue_store: Any, video_id: str) -> None:
    try:
        pending = review_queue_store.list("pending", limit=20) if review_queue_store is not None else []
    except Exception as exc:
        st.caption(f"Não foi possível ler a fila de revisão: {exc}")
        return
    if not pending:
        st.caption("Nenhum item aguardando revisão humana.")
        return
    for item in pending:
        item_id = str(item.get("item_id") or "")
        label = str(item.get("title") or item.get("summary") or item.get("kind") or item_id or "item")
        with st.expander(f"🔎 {label}", expanded=False):
            if str(item.get('kind') or '') == 'stable_translation_gold_corpus':
                from novelfinder.ui.stable_gold_review import render_stable_gold_review
                render_stable_gold_review(
                    st, item=item, review_queue_store=review_queue_store,
                    key_prefix=f'stable_gold_workspace_{video_id}_{item_id}',
                )
                continue
            st.json(item, expanded=False)
            approve_col, reject_col = st.columns(2)
            if approve_col.button("✅ Aprovar", key=f"review_approve_{video_id}_{item_id}", width="stretch"):
                review_queue_store.decide(item_id, "approved")
                st.rerun()
            if reject_col.button("❌ Não aprovar", key=f"review_reject_{video_id}_{item_id}", width="stretch"):
                review_queue_store.decide(item_id, "rejected")
                st.rerun()


def _render_runtime_activity(st: Any, *, runtime_activity_store: Any) -> None:
    try:
        snapshot = runtime_activity_store.snapshot() if runtime_activity_store is not None else {"entries": []}
    except Exception as exc:
        st.caption(f"Não foi possível ler a atividade em tempo real: {exc}")
        return
    entries = snapshot.get("entries") or []
    if not entries:
        st.caption("Nenhuma atividade em andamento.")
        return
    rows = [
        {
            "Estágio": str(entry.get("stage") or entry.get("key") or ""),
            "Estado": str(entry.get("state") or ""),
            "Mensagem": str(entry.get("message") or ""),
            "Progresso": f"{float(entry.get('current') or 0):.0f}/{float(entry.get('total') or 0):.0f}"
            if entry.get("total") else "",
        }
        for entry in entries[:15]
    ]
    st.dataframe(rows, width="stretch", hide_index=True)


def _render_memory_summary(st: Any, *, evolutionary_memory_path: Path) -> None:
    try:
        from novelfinder.services.evolutionary_memory import EvolutionaryMemory

        memory = EvolutionaryMemory(Path(evolutionary_memory_path))
        summary = memory.summary()
    except Exception:
        return
    st.caption(
        f"🧠 Memória evolutiva: {summary.get('translations', 0)} traduções "
        f"({summary.get('verified_translations', 0)} verificadas), {summary.get('facts', 0)} fatos, "
        f"{summary.get('user_corrections', 0)} correções do usuário."
    )
