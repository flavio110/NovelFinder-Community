"""Status for independent automatic reference review; no mandatory human form."""
from __future__ import annotations


def render_automatic_reference_review(st, root, *, scope: str) -> bool:
    from novelfinder.services import automatic_reference_reviews as reviews
    if reviews.configuration(root).get("enabled") is not True:
        return False
    if not callable(getattr(reviews, "review_panel_status", None)):
        st.caption("O painel de revis\u00e3o aguarda o carregamento da vers\u00e3o atual.")
        return True

    @st.fragment(run_every=30.0)
    def panel():
        reviews.launch_automatic_reviews(root)
        report = reviews.review_panel_status(root)
        totals = report["scopes"][scope]
        st.caption("Revisão independente automática por IA. Nenhuma confirmação humana é necessária.")
        st.write(f"Avaliados: {totals['evaluated']} · Aceitos: {totals['accepted']} · "
                 f"Rejeitados: {totals['rejected']} · Aguardando fonte/contexto: {totals['deferred'] + totals.get('origin_wait', 0)}")
        if scope == "gold":
            from pathlib import Path
            from novelfinder.services.stable_review_capture import corpus_review_snapshot
            path = Path(root) / "data/diagnostics/translation_gold_corpus_pt_en.json"
            if path.is_file():
                snapshot = corpus_review_snapshot(path)
                for lang in ("pt", "en"):
                    counts = snapshot["counts"][lang]
                    pool = report["pool"][lang]
                    st.caption(f"{lang.upper()}: acumulado preservado {pool['accumulated_retained']} · "
                        f"elegíveis na janela do pool {pool['eligible']} · arquivadas sem evidência bilíngue {pool['archived_ineligible']} · "
                        f"avaliadas no pool {pool['evaluated']} · aceitas no pool {pool['accepted']} · "
                        f"Corpus selecionado: {counts['approved']}/{counts['total']} aceitos.")
                st.caption("Stable exige no mínimo 20 casos por idioma e aprovação de todos os casos selecionados. "
                           "A IA precisa confrontar uma fonte suficiente; copiar a tradução não certifica a referência.")
        elif scope == "comparison":
            st.caption("Comparação de teste: os resultados não aprovam Gold, dublagem ou publicação.")
        else:
            from novelfinder.services.language_study_human_review import approved_study_references
            st.metric("Referências revisadas e aprovadas", len(approved_study_references(root)))
            st.caption("Conferência do texto original. Áudio, sincronização, cena e falante permanecem não verificados. "
                       "As decisões não aprovam Gold, dublagem ou publicação.")
        last = report.get("last_cycle") or {}
        reason = str(last.get("reason") or "")
        if reason == "INDEPENDENT_REVIEWER_NOT_CONFIGURED":
            st.info("As avaliações independentes registradas estão disponíveis. Novos lotes aguardam o revisor local independente.")
        elif reason == "AUTOMATIC_REVIEW_WAITING_FOR_MODEL_IDLE":
            st.info("A fila retoma automaticamente quando o modelo em uso for descarregado.")
        elif reason in {'AUTOMATIC_REVIEW_WAITING_FOR_ACTIVE_JOB','AUTOMATIC_REVIEW_WAITING_FOR_RUNTIME_ACTIVITY'}:
            st.info('A revisão aguarda a tarefa em andamento e retoma automaticamente depois.')
        elif reason == 'AUTOMATIC_REVIEW_WAITING_FOR_SHARED_LEASE':
            st.info('Outra tarefa está usando a IA local. A revisão permanece na fila automática.')
        elif reason == 'AUTOMATIC_REVIEW_WAITING_FOR_8_GIB_FREE_RAM':
            st.info('A revisão retoma quando houver pelo menos 8 GiB livres para carregar o modelo com reserva.')
        elif reason == 'AUTOMATIC_REVIEW_WAITING_FOR_LOW_CPU':
            st.info('A revisão aguarda o uso de CPU voltar ao limite configurado.')
        elif reason.startswith('AUTOMATIC_REVIEW_ORIGIN_'):
            st.info('A fila está recuperando a fonte e a identidade do tradutor antes da revisão independente.')
        elif reason:
            st.caption("A revisão aguarda uma nova tentativa. Os detalhes estão no diagnóstico local.")
    panel()
    return True
