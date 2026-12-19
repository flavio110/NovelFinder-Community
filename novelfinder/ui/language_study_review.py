"""Streamlit study review panel: user decisions only, independent from dubbing."""
from __future__ import annotations


def _mark_study_conflict(st, root, source_path, source_sha256, row_index):
    """Snapshot the remote revision without touching the unsaved local edit."""
    from novelfinder.services.study_review_drafts import read_study_draft_receipt
    row_key = f"{source_sha256[:16]}_{row_index}"
    remote = read_study_draft_receipt(
        root, source_path=source_path, source_sha256=source_sha256,
        row_index=row_index,
    )
    st.session_state[f"_study_conflict_{row_key}"] = remote or {
        "pt": "", "en": "", "revision": None,
    }
    st.session_state[f"_study_autosave_status_{row_key}"] = (
        "Conflito entre sessões: sua edição continua nesta aba, mas não foi salva."
    )


def _remember_draft(st, widget_key, shadow_key, root, source_path, source_sha256, row_index, pt_draft, en_draft):
    """Persist human edits on Streamlit change events, never as approvals."""
    st.session_state[shadow_key] = st.session_state[widget_key]
    from novelfinder.services.study_review_drafts import save_study_draft
    revision_key = f"_study_revision_{source_sha256[:16]}_{row_index}"
    status_key = f"_study_autosave_status_{source_sha256[:16]}_{row_index}"
    try:
        receipt = save_study_draft(
            root, source_path=source_path, source_sha256=source_sha256,
            row_index=row_index,
            pt=st.session_state[pt_draft], en=st.session_state[en_draft],
            expected_revision=st.session_state.get(revision_key),
            with_receipt=True,
        )
        st.session_state[revision_key] = receipt["revision"]
    except ValueError as exc:
        if str(exc) == "STUDY_DRAFT_CONFLICT":
            _mark_study_conflict(st, root, source_path, source_sha256, row_index)
        else:
            st.session_state[status_key] = f"Não foi possível salvar automaticamente: {exc}"
    except OSError as exc:
        st.session_state[status_key] = f"Não foi possível salvar automaticamente: {exc}"
    else:
        st.session_state.pop(f"_study_conflict_{source_sha256[:16]}_{row_index}", None)
        st.session_state[status_key] = "Rascunho salvo automaticamente (não aprovado)."


def _resolve_conflict(st, action, root, item, row_key, pt_key, en_key, pt_draft, en_draft, revision_key, conflict_key):
    from novelfinder.services.study_review_drafts import (
        read_study_draft_receipt, save_study_draft,
    )
    conflict = st.session_state.get(conflict_key)
    if conflict is None:
        return
    try:
        latest = read_study_draft_receipt(
            root, source_path=item["source_path"],
            source_sha256=item["source_sha256"], row_index=item["row_index"],
        )
        if latest is None or latest["revision"] != conflict["revision"]:
            _mark_study_conflict(
                st, root, item["source_path"], item["source_sha256"], item["row_index"]
            )
            return
        if action == "remote":
            values = {"pt": latest["pt"], "en": latest["en"]}
            revision = latest["revision"]
        else:
            values = {"pt": st.session_state[pt_draft], "en": st.session_state[en_draft]}
            saved = save_study_draft(
                root, source_path=item["source_path"],
                source_sha256=item["source_sha256"], row_index=item["row_index"],
                pt=values["pt"], en=values["en"],
                expected_revision=latest["revision"], with_receipt=True,
            )
            revision = saved["revision"]
        for key, shadow, field in ((pt_key, pt_draft, "pt"), (en_key, en_draft, "en")):
            st.session_state[key] = values[field]
            st.session_state[shadow] = values[field]
        st.session_state[revision_key] = revision
        st.session_state.pop(conflict_key, None)
        st.session_state[f"_study_autosave_status_{row_key}"] = (
            "Conflito resolvido. Rascunho não aprovado."
        )
    except (OSError, ValueError) as exc:
        st.session_state[f"_study_autosave_status_{row_key}"] = (
            f"Conflito não resolvido: {exc}"
        )


def render_study_review(st, root):
    from novelfinder.ui.automatic_reference_review import render_automatic_reference_review
    if render_automatic_reference_review(st, root, scope="study"):
        return
    from novelfinder.services.language_study_human_review import (
        approved_study_references, decide_study_case, list_study_cases,
    )
    cases = list_study_cases(root, limit=200)
    pending = [x for x in cases if x["decision"] == "pending"]
    flagged = [x for x in pending if x.get("warnings")]
    approved = len(approved_study_references(root))
    from novelfinder.services.study_approval_audit import audit_study_approvals
    audit = audit_study_approvals(root)
    with st.expander(f"Estudo de idiomas: {len(pending)} pendentes, {len(flagged)} alertas", expanded=False):
        st.caption("Fontes identificadas; nenhuma sugestao aprova automaticamente a dublagem ou o corpus Gold.")
        st.metric("Referencias revisadas e aprovadas", approved)
        with st.expander("Integridade das decisões (somente leitura)", expanded=False):
            st.caption("Auditoria em tempo real, sem alterar aprovações, rascunhos ou produção.")
            st.write(
                f"Pendentes: {audit['pending']} | Aprovações válidas: {audit['valid_approved']} | "
                f"Rejeições válidas: {audit['valid_rejected']} | "
                f"Comprovantes inválidos: {audit['invalid_receipts']} | "
                f"Órfãos: {audit['orphan_receipts']}"
            )
            if not audit["complete"]:
                st.warning("Auditoria parcial: existem fontes ou comprovantes não examinados.")
            for problem in audit["issues"][:10]:
                st.caption(f"{problem['reason']}: {problem['source']} (linha {problem['row_index']})")
        if not pending:
            st.info("Nenhum exemplo aguardando revisao.")
            return
        ordered = flagged + [row for row in pending if not row.get("warnings")]
        index = st.selectbox(
            "Escolha o trecho para revisar",
            range(len(ordered)),
            format_func=lambda n: (
                ("Revisar alerta | " if ordered[n].get("warnings") else "")
                + f"Trecho {ordered[n]['row_index'] + 1} - {ordered[n]['timestamp']}"
            ),
            key="study_review_select_case",
        )
        item = ordered[index]
        st.caption(f"Exemplo {item['row_index'] + 1} - tempo {item['timestamp']}")
        from novelfinder.services.study_context_window import study_context_window
        try:
            neighbors = study_context_window(
                root, source_path=item["source_path"],
                source_sha256=item["source_sha256"], row_index=item["row_index"]
            )
            with st.expander("Falas vizinhas (contexto temporal, não verificado)", expanded=False):
                st.caption("Proximidade temporal não prova mesma cena ou falante. Falas vizinhas não são aprovadas junto com o trecho.")
                for label, adjacent in (("Anterior", neighbors["previous"]), ("Seguinte", neighbors["next"])):
                    if adjacent:
                        st.markdown(f"**{label} ({adjacent['seconds_apart']} s):**")
                        st.write(f"ZH: {adjacent['zh']}")
                        st.write(f"PT: {adjacent['pt-BR']}")
                        st.write(f"EN: {adjacent['en']}")
                    else:
                        st.caption(f"{label}: sem trecho próximo verificado.")
        except (OSError, ValueError) as exc:
            st.warning(f"Contexto indisponível: {exc}")
        if item.get("warnings"):
            st.warning("Alertas automaticos: " + ", ".join(item["warnings"]))
        # Every segment must have independent widget state: never carry edits
        # from the previously reviewed row into the next row after st.rerun().
        row_key = f"{item['source_sha256'][:16]}_{item['row_index']}"
        from novelfinder.services.study_review_drafts import read_study_draft_receipt, save_study_draft, list_study_draft_history, restore_study_draft
        try:
            saved_draft = read_study_draft_receipt(
                root, source_path=item["source_path"],
                source_sha256=item["source_sha256"], row_index=item["row_index"],
            ) or {}
        except (OSError, ValueError) as exc:
            st.warning(f"Rascunho salvo indisponível: {exc}")
            saved_draft = {}
        revision_key = f"_study_revision_{row_key}"
        if revision_key not in st.session_state:
            st.session_state[revision_key] = saved_draft.get("revision")
        pt_key, en_key = f"study_pt_{row_key}", f"study_en_{row_key}"
        pt_draft, en_draft = f"_study_pt_draft_{row_key}", f"_study_en_draft_{row_key}"
        for widget_key, draft_key, initial in (
            (pt_key, pt_draft, saved_draft.get("pt", item["pt-BR"])),
            (en_key, en_draft, saved_draft.get("en", item["en"])),
        ):
            if draft_key not in st.session_state:
                st.session_state[draft_key] = initial
            if widget_key not in st.session_state:
                st.session_state[widget_key] = st.session_state[draft_key]
        from novelfinder.services.study_suggestion_jobs import (
            launch_study_suggestion, study_suggestion_status,
        )
        if st.button("Gerar sugestão local com Ollama", key=f"study_suggest_{row_key}"):
            try:
                launch_study_suggestion(
                    root, source_path=item["source_path"],
                    source_sha256=item["source_sha256"], row_index=item["row_index"],
                )
            except (OSError, ValueError) as exc:
                st.error(f"Não foi possível iniciar a sugestão: {exc}")

        @st.fragment(run_every=2.0)
        def _study_suggestion_panel():
            status = study_suggestion_status(
                source_sha256=item["source_sha256"], row_index=item["row_index"],
                root=root, source_path=item["source_path"],
            )
            if status["state"] == "running":
                st.info("Ollama preparando sugestão; a revisão continua disponível.")
            elif status["state"] == "failed":
                st.warning(f"Sugestão não disponível: {status.get('reason', 'erro local')}")
            elif status["state"] == "ready":
                result = status["result"]
                st.caption("Sugestão automática, não aprovada. Confira o sentido no chinês.")
                st.text_area(
                    "Rascunho sugerido pelo Ollama",
                    value=result["suggested_portuguese"], disabled=True,
                    key=f"study_suggested_text_{row_key}",
                )
                if result.get("suggestion_review_warnings"):
                    st.warning("Alertas na sugestão: " + ", ".join(result["suggestion_review_warnings"]))
                edit_key = f"study_pt_{row_key}"
                already_edited = st.session_state.get(pt_draft, item["pt-BR"]) != item["pt-BR"]
                if already_edited:
                    st.info("Você já editou este trecho. A sugestão não substituirá sua edição.")
                if st.button("Copiar sugestão para edição (sem aprovar)", key=f"study_use_{row_key}", disabled=already_edited):
                    st.session_state[edit_key] = result["suggested_portuguese"]
                    st.session_state[pt_draft] = result["suggested_portuguese"]
                    st.rerun()
        _study_suggestion_panel()
        st.text_area("Mandarim original", value=item["zh"], disabled=True, key=f"study_zh_{row_key}")
        autosave_args = (root, item["source_path"], item["source_sha256"],
                         item["row_index"], pt_draft, en_draft)
        st.text_area("Portugues brasileiro revisado", key=pt_key,
                     on_change=_remember_draft, args=(st, pt_key, pt_draft, *autosave_args))
        st.text_area("Ingles revisado", key=en_key,
                     on_change=_remember_draft, args=(st, en_key, en_draft, *autosave_args))
        autosave_notice = st.session_state.get(
            f"_study_autosave_status_{item['source_sha256'][:16]}_{item['row_index']}"
        )
        if autosave_notice:
            st.caption(autosave_notice)
        if st.button("Salvar rascunho (sem aprovar)", key=f"study_save_draft_{row_key}"):
            try:
                receipt = save_study_draft(
                    root, source_path=item["source_path"],
                    source_sha256=item["source_sha256"], row_index=item["row_index"],
                    pt=st.session_state[pt_draft], en=st.session_state[en_draft],
                    expected_revision=st.session_state.get(revision_key),
                    with_receipt=True,
                )
                st.session_state[revision_key] = receipt["revision"]
                st.success("Rascunho salvo para recuperar em outra sessão. Não aprovado.")
            except (OSError, ValueError) as exc:
                st.error(f"Rascunho não salvo: {exc}")
        with st.expander("Versões anteriores do rascunho", expanded=False):
            try:
                history = list_study_draft_history(
                    root, source_path=item["source_path"],
                    source_sha256=item["source_sha256"], row_index=item["row_index"],
                )
                if history:
                    options = list(range(len(history)))
                    chosen = st.selectbox(
                        "Versão anterior", options,
                        format_func=lambda i: history[i]["saved_at_utc"],
                        key=f"study_history_choice_{row_key}",
                    )
                    st.text_area("Português anterior", value=history[chosen]["pt"],
                                 disabled=True, key=f"study_history_pt_{row_key}_{chosen}")
                    if st.button("Restaurar versão anterior (sem aprovar)",
                                 key=f"study_restore_{row_key}"):
                        receipt = restore_study_draft(
                            root, source_path=item["source_path"],
                            source_sha256=item["source_sha256"], row_index=item["row_index"],
                            history_revision=history[chosen]["revision"],
                            expected_revision=st.session_state.get(revision_key),
                        )
                        st.session_state[revision_key] = receipt["revision"]
                        st.session_state[pt_draft] = history[chosen]["pt"]
                        st.session_state[en_draft] = history[chosen]["en"]
                        st.session_state[pt_key] = history[chosen]["pt"]
                        st.session_state[en_key] = history[chosen]["en"]
                        st.rerun()
                else:
                    st.caption("Nenhuma versão anterior disponível.")
            except (OSError, ValueError) as exc:
                st.warning(f"Histórico indisponível ou desatualizado: {exc}")
        conflict_key = f"_study_conflict_{row_key}"
        conflict = st.session_state.get(conflict_key)
        if conflict is not None:
            st.error("Conflito de edição: a outra sessão salvou uma versão diferente.")
            st.warning("Compare a versão local com a salva antes de decidir. A aprovação está bloqueada até resolver o conflito.")
            with st.expander("Comparar versões em conflito", expanded=True):
                left, right = st.columns(2)
                with left:
                    st.caption("Minha edição não salva")
                    st.text_area("Meu português", value=st.session_state[pt_draft],
                                 disabled=True, key=f"my_pt_{row_key}")
                    st.text_area("Meu inglês", value=st.session_state[en_draft],
                                 disabled=True, key=f"my_en_{row_key}")
                with right:
                    st.caption("Última versão salva")
                    st.text_area("Português salvo", value=conflict["pt"],
                                 disabled=True, key=f"remote_pt_{row_key}")
                    st.text_area("Inglês salvo", value=conflict["en"],
                                 disabled=True, key=f"remote_en_{row_key}")
                callback_args = (root, item, row_key, pt_key, en_key, pt_draft, en_draft, revision_key, conflict_key)
                st.button("Carregar versão salva", key=f"study_accept_remote_{row_key}",
                          on_click=_resolve_conflict, args=(st, "remote", *callback_args))
                st.button("Manter minha edição e substituir a salva",
                          key=f"study_keep_local_{row_key}",
                          on_click=_resolve_conflict, args=(st, "local", *callback_args))
        with st.form(f"study_human_review_form_{row_key}"):
            approve = st.form_submit_button(
                "Aprovar exemplo revisado",
                disabled=conflict is not None or st.session_state.get(revision_key) is None,
            )
            reject = st.form_submit_button("Rejeitar exemplo", disabled=conflict is not None)
        pt = st.session_state.get(pt_draft, item["pt-BR"])
        en = st.session_state.get(en_draft, item["en"])
        if st.session_state.get(revision_key) is None:
            st.caption("Salve o rascunho antes de aprovar. Rejeitar sem rascunho continua permitido.")
        if approve or reject:
            try:
                decide_study_case(
                    root, source_path=item["source_path"], source_sha256=item["source_sha256"],
                    row_index=item["row_index"],
                    decision="approved_reference" if approve else "rejected",
                    portuguese=pt, english=en,
                    expected_draft_revision=st.session_state.get(revision_key),
                )
                st.success("Decisao humana registrada com rastreabilidade.")
                st.rerun()
            except ValueError as exc:
                if str(exc) in {"STUDY_DECISION_STALE_DRAFT", "STUDY_DECISION_UNSAVED_EDIT"}:
                    _mark_study_conflict(
                        st, root, item["source_path"], item["source_sha256"],
                        item["row_index"],
                    )
                    st.error("Este rascunho mudou ou ainda não foi salvo. Compare a versão local com a salva antes de decidir.")
                    st.rerun()
                else:
                    st.error(f"Não foi possível registrar: {exc}")
            except OSError as exc:
                st.error(f"Não foi possível registrar: {exc}")
