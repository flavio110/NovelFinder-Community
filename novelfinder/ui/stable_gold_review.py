from __future__ import annotations

from pathlib import Path
from typing import Any


def render_stable_gold_review(
    st: Any,
    *,
    item: dict[str, Any],
    review_queue_store: Any,
    key_prefix: str,
) -> bool:
    """Render the dedicated per-row Stable PT/EN gold-corpus reviewer.

    Returns True when the item was recognized/handled, so callers must skip
    their generic approve button and cannot bypass the per-reference contract.
    """
    if str(item.get("kind") or "") != "stable_translation_gold_corpus":
        return False

    corpus_path = Path(str(item.get("corpus_path") or ""))
    if not corpus_path.is_file():
        st.error("Corpus ouro não encontrado. Gere primeiro as traduções PT e EN pelo fluxo multilíngue.")
        return True

    if corpus_path.name == "translation_gold_corpus_pt_en.json" and corpus_path.parent.name == "diagnostics" and corpus_path.parent.parent.name == "data":
        from novelfinder.ui.automatic_reference_review import render_automatic_reference_review
        if render_automatic_reference_review(st, corpus_path.resolve().parents[2], scope="gold"):
            return True
    from novelfinder.services.stable_review_capture import (
        approve_corpus_reference,
        corpus_review_snapshot,
        finalize_corpus_review,
    )

    try:
        snapshot = corpus_review_snapshot(corpus_path)
    except Exception as exc:
        st.error(f"Não foi possível abrir o corpus ouro: {type(exc).__name__}: {exc}")
        return True

    counts = snapshot.get("counts") or {}
    pt = counts.get("pt") or {}
    en = counts.get("en") or {}
    st.caption(
        f"Revisão independente por referência: PT {pt.get('approved', 0)}/{pt.get('total', 0)} · "
        f"EN {en.get('approved', 0)}/{en.get('total', 0)}"
    )

    language = st.radio(
        "Idioma do corpus",
        options=("pt", "en"),
        format_func=lambda value: "Português" if value == "pt" else "English",
        horizontal=True,
        key=f"{key_prefix}_lang",
    )
    rows = list((snapshot.get("rows") or {}).get(language) or [])
    if not rows:
        st.warning("Nenhuma referência disponível neste idioma.")
        return True

    labels = []
    for index, row in enumerate(rows, start=1):
        approved = row.get("independent_review_status") == "approved"
        automatic = row.get("review_provenance") == "local_ai_independent" and approved
        status = "✓ IA" if automatic else "✓" if approved else "○"
        labels.append(f"{status} {index:02d} · {str(row.get('category') or 'general')}")
    selected = st.selectbox(
        "Referência",
        options=list(range(len(rows))),
        format_func=lambda idx: labels[idx],
        key=f"{key_prefix}_{language}_row",
    )
    row = rows[int(selected)]
    row_id = str(row.get("id") or selected)

    st.text_area(
        "Original",
        value=str(row.get("source") or ""),
        disabled=True,
        height=90,
        key=f"{key_prefix}_{language}_{row_id}_source",
    )
    st.text_area(
        "Tradução atual",
        value=str(row.get("current_translation") or ""),
        disabled=True,
        height=90,
        key=f"{key_prefix}_{language}_{row_id}_candidate",
    )
    reference = st.text_area(
        "Referência aprovada após conferência independente",
        value=str(row.get("approved_reference") or ""),
        height=90,
        key=f"{key_prefix}_{language}_{row_id}_reference",
        help="Não é aprovação automática. Informe a referência que você realmente conferiu.",
    )
    provenance = st.selectbox(
        "Fonte da conferência",
        options=("", "bilingual_human", "trusted_reference", "independent_ai_plus_human"),
        format_func=lambda value: {
            "": "Selecione a proveniência",
            "bilingual_human": "Revisor humano bilíngue",
            "trusted_reference": "Referência confiável independente",
            "independent_ai_plus_human": "IA independente + confirmação humana",
        }[value],
        key=f"{key_prefix}_{language}_{row_id}_provenance",
    )
    reviewer_role = st.text_input(
        "Papel do revisor",
        value=str(row.get("reviewer_role") or "local_human"),
        key=f"{key_prefix}_{language}_{row_id}_role",
    )
    note = st.text_area(
        "Nota da revisão (opcional)",
        value=str(row.get("review_note") or ""),
        height=70,
        key=f"{key_prefix}_{language}_{row_id}_note",
    )

    save_disabled = not bool(str(reference).strip() and provenance)
    if st.button(
        "Salvar aprovação desta referência",
        key=f"{key_prefix}_{language}_{row_id}_save",
        disabled=save_disabled,
        width="stretch",
    ):
        try:
            approve_corpus_reference(
                corpus_path,
                language=language,
                row_id=row_id,
                approved_reference=reference,
                provenance=provenance,
                reviewer_role=reviewer_role,
                review_note=note,
            )
            st.success("Referência registrada com hashes e proveniência independente.")
            st.rerun()
        except Exception as exc:
            st.error(f"Não foi possível salvar a referência: {type(exc).__name__}: {exc}")

    certification = snapshot.get("certification") or {}
    if snapshot.get("ready_to_finalize"):
        st.success("Todos os casos PT/EN passaram na certificação do corpus.")
    else:
        pt_cert = certification.get("portuguese_gold_corpus") or {}
        en_cert = certification.get("english_gold_corpus") or {}
        st.caption(
            f"Gate: PT {pt_cert.get('passed', 0)}/{pt_cert.get('total', 0)} · "
            f"EN {en_cert.get('passed', 0)}/{en_cert.get('total', 0)} · mínimo 20 por idioma."
        )

    if st.button(
        "Finalizar corpus ouro e registrar evidência Stable",
        key=f"{key_prefix}_finalize",
        disabled=not bool(snapshot.get("ready_to_finalize")),
        width="stretch",
    ):
        try:
            root = corpus_path.parents[2]
            finalize_corpus_review(root, corpus_path=corpus_path, review_store=review_queue_store)
            st.success("Corpus ouro certificado e evidência Stable registrada.")
            st.rerun()
        except Exception as exc:
            st.error(f"Finalização bloqueada: {type(exc).__name__}: {exc}")
    return True


__all__ = ["render_stable_gold_review"]
