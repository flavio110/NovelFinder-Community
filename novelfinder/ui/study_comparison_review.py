"""Comparison UI: hold-out test feedback, never production approval."""
from __future__ import annotations


def render_comparison_review(st, root):
    from novelfinder.ui.automatic_reference_review import render_automatic_reference_review
    if render_automatic_reference_review(st, root, scope="comparison"):
        return
    from novelfinder.services.study_comparison_review import list_comparisons, decide_comparison
    pending = [row for row in list_comparisons(root) if row["decision"] == "pending"]
    from novelfinder.services.study_semantic_review_context import verified_semantic_alerts
    try:
        semantic = verified_semantic_alerts(root, pending)
    except (OSError, ValueError, TypeError, KeyError):
        semantic = {"state": "stale", "by_case": {}, "runs": 0, "findings": 0}
    semantic_cases = semantic.get("by_case") or {}
    if semantic.get("state") == "verified":
        pending.sort(key=lambda row: (
            not bool(semantic_cases.get(row["id"], {}).get("signals")), row["id"]
        ))
    from pathlib import Path
    import json
    report_file = Path(root).resolve() / "data/diagnostics/study_ab_holdout/multirun_consistency_latest.json"
    if report_file.is_file():
        report = json.loads(report_file.read_text(encoding="utf-8"))
        if report.get("protocol") == "study_multirun_consistency_v1":
            comparisons = report.get("results") or []
            stable = sum(bool(row.get("all_outputs_identical")) for row in comparisons)
            with st.expander("Consistência do tradutor (teste local)", expanded=False):
                st.caption("Somente avaliação: estabilidade não significa qualidade comprovada.")
                st.write(f"Execuções: {report.get('runs', 0)} | Combinações: {len(comparisons)} | Idênticas: {stable}")
                st.caption("Promoção automática: bloqueada; revisão semântica ainda necessária.")
    with st.expander(f"Comparação de traduções: {len(pending)} revisões pendentes", expanded=False):
        st.caption("Teste de qualidade; esta decisão não aprova dublagem, publicação nem corpus Gold.")
        if semantic.get("state") == "verified":
            alerted = sum(bool(item.get("signals")) for item in semantic_cases.values())
            st.caption(f"Revisão semântica: {alerted} frase(s) com sinais em {semantic['runs']} execuções; sinais não comprovam erro.")
        elif semantic.get("state") == "stale":
            st.warning("Alertas semânticos não exibidos: versão ou integridade dos relatórios precisa ser verificada.")
        if not pending:
            st.info("Nenhuma comparação aguardando revisão.")
            return
        index = st.selectbox(
            "Escolha uma frase",
            range(len(pending)),
            format_func=lambda n: (
                ("Revisar sentido | " if semantic_cases.get(pending[n]["id"], {}).get("signals") else "")
                + f"Frase {pending[n]['id']}: {pending[n]['source'][:55]}"
            ),
            key="comparison_review_index",
        )
        case = pending[index]
        row_key = f"{case['report_sha256'][:12]}_{case['id']}"
        st.text_area("Chinês original", case["source"], disabled=True, key=f"compare_source_{row_key}")
        st.text_area("Sem glossário", case["baseline"], disabled=True, key=f"compare_baseline_{row_key}")
        st.text_area("Com glossário", case["with_glossary"], disabled=True, key=f"compare_glossary_{row_key}")
        st.caption("Motivos da análise: " + ", ".join(case.get("review_reasons") or []))
        alert = semantic_cases.get(case["id"], {})
        labels = {
            "possible_grammatical_person_shift_review": "possível mudança de pessoa gramatical",
            "possible_time_reference_contradiction_review": "possível contradição temporal",
            "possible_time_reference_omission_review": "possível omissão de referência temporal",
            "possible_event_order_reversal_review": "possível inversão de ordem dos acontecimentos",
            "possible_event_order_omission_review": "possível omissão de ordem dos acontecimentos",
            "possible_clock_time_mismatch_review": "possível mudança de horário",
            "possible_named_agent_reversal_review": "possível troca de quem realiza a ação",
        }
        for signal in alert.get("signals", []):
            code = signal["code"]
            description = labels.get(code, code.replace("_", " "))
            st.warning(
                f"Atenção: {description}. Sinal encontrado em {signal['runs']} "
                f"de {alert['runs_matched']} execuções compatíveis. Confirme o sentido no chinês."
            )
        with st.form(f"comparison_decision_{row_key}"):
            decision = st.radio("Qual resultado é mais adequado?", [
                "baseline_preferred", "glossary_preferred", "equivalent", "both_inadequate"
            ], format_func=lambda v: {
                "baseline_preferred": "Sem glossário",
                "glossary_preferred": "Com glossário",
                "equivalent": "Ambas equivalentes",
                "both_inadequate": "Ambas inadequadas",
            }[v], key=f"comparison_choice_{row_key}")
            note = st.text_area("Justificativa da revisão", key=f"comparison_note_{row_key}")
            submitted = st.form_submit_button("Registrar avaliação humana")
        if submitted:
            try:
                decide_comparison(root, report_sha256=case["report_sha256"],
                                  case_id=case["id"], decision=decision, note=note)
                st.success("Avaliação registrada sem promoção automática.")
                st.rerun()
            except (ValueError, OSError) as exc:
                st.error(str(exc))
