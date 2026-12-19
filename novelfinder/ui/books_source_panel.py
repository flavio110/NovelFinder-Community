"""Explicit source discovery and resumable collection in the Books workspace."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from novelfinder.services import books_source_collection as source


def _friendly_source_error(exc: Exception) -> str:
    text = str(exc)
    if any(token in text for token in ("401", "403", "429")) or "BOOKS_SOURCE_HTTP" in text:
        return ("O site recusou o acesso (login, proteção ou limite de requisições). "
                "O NovelFinder não contorna paywall, login nem proteção; "
                "use o arquivo local ou uma fonte que você tem direito de usar.")
    return text


def render_books_source_panel(st: Any, *, data_dir: Path | str,
                              initial_url: str = "", key_prefix: str = "nf_books_source",
                              expanded: bool = False) -> None:
    with st.expander("Livro a partir de URL", expanded=expanded):
        st.caption("Confira o índice, escolha os capítulos e informe sua autorização de uso. A coleta conserva as URLs e o texto original de cada capítulo.")
        st.warning("Colete apenas material que você tem direito de usar. O NovelFinder não contorna paywall, login nem proteção do site.")
        url_key = key_prefix + "_url"
        seeded_key = key_prefix + "_seeded_url"
        if initial_url and st.session_state.get(seeded_key) != initial_url:
            st.session_state[seeded_key] = initial_url
            st.session_state[url_key] = initial_url
        index_url = st.text_input("URL do índice da obra", key=url_key).strip()
        try:
            from novelfinder.services.multi_platform_source import classify_entry_url
            entry = classify_entry_url(index_url) if index_url else {}
        except Exception:
            entry = {}
        if entry.get("mirror"):
            st.warning("Este domínio é um mirror conhecido: a origem do texto é não oficial. Confirme sua autorização de uso antes de coletar.")
        scope_url = st.text_input("Pasta das URLs dos capítulos (opcional)", key=key_prefix + "_scope",
                                 help="Exemplo: https://site.example/book/minha-obra/. Use uma pasta específica, terminada por /. A origem deve ser a mesma do índice.").strip()
        request_key = hashlib.sha256((index_url + "\0" + scope_url).encode()).hexdigest()[:20]
        if st.button("Conferir índice", disabled=not index_url, key=key_prefix + "_discover"):
            try:
                with st.spinner("Conferindo páginas do índice..."):
                    preview = source.discover_source(index_url, work_scope_url=scope_url)
                st.session_state[key_prefix + "_preview"] = {"request_key": request_key, "value": preview}
                st.session_state.pop(key_prefix + "_outcome", None)
            except Exception as exc:
                st.session_state.pop(key_prefix + "_preview", None)
                st.error("Índice não conferido: " + _friendly_source_error(exc))
        stored = st.session_state.get(key_prefix + "_preview")
        if not isinstance(stored, dict) or stored.get("request_key") != request_key:
            return
        preview = stored["value"]
        discovery = preview["discovery"]
        candidates = discovery.get("chapter_candidates", [])
        conflicts = {row["number"] for row in discovery.get("conflicts", [])}
        usable = sorted({row["number"] for row in candidates
                         if row.get("scope_status") == "within" and row["number"] not in conflicts})
        if preview.get("title") or preview.get("author"):
            st.write({"Título no índice": preview.get("title") or "—",
                      "Autor no índice": preview.get("author") or "—"})
        if discovery.get("truncated") or discovery.get("candidates_truncated") or discovery.get("errors"):
            st.warning("Descoberta limitada (discovery_limited): o índice lido pode não ser o índice completo da obra.")
        st.write({"Capítulos com URL na pasta da obra": len(usable),
                  "Páginas de índice lidas": len(discovery.get("pages_visited", [])),
                  "Números com URLs conflitantes": len(conflicts)})
        scope = discovery.get("scope") or {}
        if not scope.get("url_prefix"):
            st.info("Informe a pasta das URLs dos capítulos e confira o índice novamente para delimitar esta obra.")
            return
        st.caption("Pasta da obra: " + scope["url_prefix"])
        if discovery.get("truncated") or discovery.get("errors"):
            st.warning("A descoberta do índice tem páginas pendentes ou recusadas. A coleta só pode cobrir os capítulos selecionados que têm URLs conferidas; isso não comprova o índice completo da obra.")
        if discovery.get("candidates_truncated"):
            st.warning("O limite de candidatos do índice foi atingido. Escolha um índice menor antes de coletar.")
            return
        if not usable:
            st.info("Nenhum capítulo sem conflito foi identificado dentro da pasta da obra.")
            return
        st.dataframe([{"Capítulo": row["number"], "Título no índice": row["anchor_text"],
                       "URL": row["url"], "Escopo": row["scope_status"]} for row in candidates[:200]],
                     hide_index=True, width="stretch")
        if len(candidates) > 200:
            st.caption("Mostrando os primeiros 200 candidatos do índice.")
        prefix = key_prefix + "_" + request_key
        title = st.text_input("Título da edição na biblioteca", value=preview.get("title") or "Livro coletado",
                              max_chars=300, key=prefix + "_title")
        language = st.selectbox("Idioma original da fonte", ["zh-CN", "en-US", "pt-BR"], key=prefix + "_language")
        first = int(st.number_input("Primeiro capítulo da edição", min_value=1, max_value=99999,
                                    value=usable[0], step=1, key=prefix + "_first"))
        last = int(st.number_input("Último capítulo da edição", min_value=1, max_value=99999,
                                   value=min(usable[-1], usable[0] + 4999), step=1, key=prefix + "_last"))
        st.caption("A edição cobrirá apenas o intervalo informado. Os capítulos precisam ter URLs distintas e texto completo; a numeração encontrada sozinha não confirma a extensão da obra.")
        basis = st.text_input("Base da autorização de uso", key=prefix + "_basis",
                              max_chars=2000, help="Por exemplo: autoria própria, autorização do titular ou fonte e condição de domínio público aplicável.")
        authorized = st.checkbox("Tenho autorização para coletar e usar estes capítulos", key=prefix + "_authorized")
        selection_key = hashlib.sha256(json.dumps([request_key, title, language, first, last, basis, authorized],
                                                   ensure_ascii=False).encode()).hexdigest()
        if st.button("Coletar ou continuar capítulos", disabled=not authorized or not basis.strip(), key=prefix + "_collect"):
            try:
                plan = source.prepare_collection(preview, title=title, source_language=language,
                                                  first_chapter=first, last_chapter=last,
                                                  license_authorized=authorized, authorization_basis=basis)
                with st.spinner("Coletando e conferindo os próximos capítulos..."):
                    outcome = source.collect_source_book(data_dir, plan)
                st.session_state[key_prefix + "_outcome"] = {"selection_key": selection_key, "value": outcome}
                if outcome["status"] == "imported":
                    st.session_state["nf_novel_selection"] = outcome["reference"]
                    st.session_state["nf_novel_import_notice"] = (
                        "Capítulos coletados e importados para a biblioteca. "
                        "Próximo passo: abra o livro na biblioteca para traduzir ou exportar."
                        if outcome["created"] else
                        "Esta edição já estava na biblioteca; a coleta foi conferida sem duplicá-la. "
                        "Abra o livro na biblioteca para traduzir ou exportar.")
                    st.rerun()
            except Exception as exc:
                st.error("Coleta não concluída: " + _friendly_source_error(exc))
        saved = st.session_state.get(key_prefix + "_outcome")
        if isinstance(saved, dict) and saved.get("selection_key") == selection_key:
            outcome = saved["value"]
            done, total = outcome["completed_chapters"], outcome["total_chapters"]
            st.progress(done / max(1, total), text=f"{done} de {total} capítulos conferidos")
            for row in outcome.get("errors", [])[:3]:
                label = f"Capítulo {row['chapter_number']}: " if row.get("chapter_number") else ""
                st.warning(label + row["error"])
            if outcome["status"] == "imported":
                st.success("A edição está disponível na biblioteca. Próximo passo: traduzir ou exportar a partir do livro salvo.")
            else:
                st.caption("Use o mesmo botão para continuar. Os capítulos já conferidos são recuperados do progresso salvo; o livro entra na biblioteca quando todo o intervalo estiver validado.")
