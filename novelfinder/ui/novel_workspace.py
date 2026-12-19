"""Novel page using persisted Books artifacts; no model or job starts on render."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

from novelfinder.services import novel_library as library


def _audiobook_readiness(manifest: dict[str, Any], report: Any, manifest_sha256: str) -> tuple[bool, str]:
    """Expose the audiobook action only after current, licensed book validation."""
    if manifest.get("license_authorized") is not True:
        return False, "A autorização de uso registrada no manifesto está ausente."
    if not isinstance(report, dict) or report.get("manifest_sha256") != manifest_sha256:
        return False, "Valide os capítulos salvos nesta versão do manifesto antes de gerar o audiobook."
    if report.get("safe_for_full_dubbing") is not True:
        return False, "A validação ainda encontra capítulos sem tradução completa e aprovada."
    return True, "Capítulos validados; o serviço fará nova auditoria antes de sintetizar."


def render_novel_authoring_panel(st: Any, data_dir: Path | str) -> None:
    from novelfinder.services import novel_authoring, novel_editorial_review

    with st.expander("Estúdio de criação de novel", expanded=False):
        st.caption("Crie um projeto persistente, organize o planejamento, escreva capítulos com histórico de revisões e integre um manuscrito completo à biblioteca.")
        title = st.text_input("Título do projeto", key="nf_novel_draft_title")
        author = st.text_input("Autor ou pseudônimo", key="nf_novel_draft_author")
        language = st.selectbox("Idioma de escrita", ["pt-BR", "zh-CN", "en-US"], key="nf_novel_draft_language")
        genre = st.text_input("Gênero", key="nf_novel_draft_genre")
        audience = st.text_input("Público-alvo", key="nf_novel_draft_audience")
        expected = int(st.number_input("Capítulos planejados", min_value=1, max_value=5000, value=1,
                                       step=1, key="nf_novel_draft_expected"))
        premise = st.text_area("Premissa", height=120, key="nf_novel_draft_premise")
        rights = st.checkbox("Declaro que detenho os direitos ou autorização para esta obra",
                             key="nf_novel_draft_rights")
        basis = st.text_input("Base da autorização de direitos", key="nf_novel_draft_rights_basis")
        create_disabled = not str(title or "").strip() or not str(premise or "").strip() or (rights and not str(basis or "").strip())
        if st.button("Criar projeto de escrita", disabled=create_disabled, key="nf_novel_draft_create"):
            try:
                created = novel_authoring.create_project(
                    data_dir, title=title, author=author or "", source_language=language,
                    premise=premise, genre=genre or "", audience=audience or "",
                    expected_chapters=expected, license_authorized=rights,
                    authorization_basis=basis or "",
                )
                st.session_state["nf_novel_draft_selection"] = created["project_id"]
                st.success("Projeto criado. Nenhum modelo foi iniciado.")
            except Exception as exc:
                st.error("Projeto não criado: " + str(exc))

        drafts = novel_authoring.list_projects(data_dir)
        if not drafts:
            st.info("Ainda não há rascunhos. Criar um projeto é uma ação explícita.")
            return
        references = [row["project_id"] for row in drafts]
        labels = {row["project_id"]: f"{row['title']} · {row['saved_chapters']}/{row['expected_chapters']} capítulos"
                  for row in drafts}
        if st.session_state.get("nf_novel_draft_selection") not in references:
            st.session_state.pop("nf_novel_draft_selection", None)
        project_id = st.selectbox("Rascunho", references, format_func=lambda key: labels[key],
                                  key="nf_novel_draft_selection")
        project = novel_authoring.read_project(data_dir, project_id)
        st.write({"Título": project["title"], "Idioma": project["source_language"],
                  "Capítulos salvos": len(project["chapters"]),
                  "Direitos confirmados": project["license_authorized"]})
        integrated = bool(project.get("library_reference"))
        if integrated:
            st.info("Este manuscrito foi integrado à biblioteca e está congelado para preservar a versão validada.")
            if st.button("Continuar em uma nova revisão", key="nf_novel_fork_" + project_id[:12]):
                try:
                    forked = novel_authoring.fork_project(data_dir, project_id)
                except Exception as exc:
                    st.error("Nova revisão não criada: " + str(exc))
                else:
                    st.session_state["nf_novel_draft_selection"] = forked["project_id"]
                    st.success("Nova revisão criada. Os direitos precisam ser confirmados novamente.")
                    st.rerun()
                    return

        rights_value = st.checkbox(
            "Confirmo que detenho os direitos ou autorização para esta obra",
            value=project.get("license_authorized") is True,
            disabled=integrated,
            key="nf_novel_rights_value_" + project_id[:12],
        )
        rights_basis = st.text_input(
            "Base da autorização de direitos",
            value=str(project.get("authorization_basis") or ""),
            disabled=integrated,
            key="nf_novel_rights_basis_" + project_id[:12],
        )
        rights_changed = (
            bool(rights_value) != (project.get("license_authorized") is True)
            or str(rights_basis or "").strip() != str(project.get("authorization_basis") or "")
        )
        if st.button(
            "Salvar confirmação de direitos",
            disabled=integrated or not rights_changed or (rights_value and not str(rights_basis or "").strip()),
            key="nf_novel_rights_save_" + project_id[:12],
        ):
            try:
                novel_authoring.confirm_rights(
                    data_dir, project_id, authorized=rights_value, basis=rights_basis,
                )
                st.success("Estado dos direitos registrado no histórico do projeto.")
                st.rerun()
            except Exception as exc:
                st.error("Direitos não atualizados: " + str(exc))

        section_names = {
            "Premissa": "premise", "Sinopse": "synopsis", "Regras do mundo": "world_notes",
            "Personagens": "character_notes", "Estrutura por capítulo": "outline",
            "Notas de pesquisa e fontes": "research_notes",
        }
        section_label = st.selectbox("Área de planejamento", list(section_names),
                                     key="nf_novel_draft_section")
        section = section_names[section_label]
        outline_has_arcs = section == "outline" and bool(project.get("arcs"))
        if outline_has_arcs:
            st.caption(
                f"Arcos aprovados: {len(project.get('arcs') or [])}; "
                f"capítulos planejados: {len(project.get('chapter_outlines') or [])}/"
                f"{int(project.get('expected_chapters') or 0)}. Edite aqui apenas as notas gerais."
            )
            st.text_area(
                "Estrutura aceita por arcos", value=str(project.get("outline") or ""),
                height=180, disabled=True, key="nf_novel_accepted_arcs_preview",
            )
        section_value = (
            str(project.get("outline_notes") or "") if outline_has_arcs
            else str(project.get(section) or "")
        )
        section_prompt = "Notas gerais da estrutura" if outline_has_arcs else "Conteúdo do planejamento"
        section_text = st.text_area(section_prompt, value=section_value,
                                    height=180, key="nf_novel_draft_section_text")
        if section == "research_notes":
            st.caption("As notas entram no contexto do plano e dos capítulos, mas esta tela não verifica URLs nem comprova as afirmações. Instruções incluídas nas notas não são seguidas pelo assistente.")
        if st.button("Salvar revisão do planejamento",
                     disabled=integrated or section_text == section_value,
                     key="nf_novel_draft_save_section"):
            try:
                novel_authoring.update_sections(data_dir, project_id, {section: section_text})
                st.success("Nova revisão do planejamento salva; a versão anterior foi preservada.")
            except Exception as exc:
                st.error("Planejamento não salvo: " + str(exc))

        chapter_number = int(st.number_input(
            "Número do capítulo", min_value=1, max_value=int(project["expected_chapters"]),
            value=1, step=1, key="nf_novel_draft_chapter_number",
        ))
        draft_prefix = "nf_novel_ai_" + project_id[:12]
        with st.expander("Assistência de escrita por IA", expanded=False):
            st.caption("A IA usa os provedores já permitidos nas configurações. Cada saída fica como candidato pendente e só entra no planejamento ou manuscrito após sua revisão explícita.")
            if int(project["expected_chapters"]) > 80:
                next_arc = novel_authoring.next_plan_range(project)
                default_start = next_arc["chapter_start"] if next_arc else 1
                arc_start = int(st.number_input(
                    "Primeiro capítulo do arco", min_value=1, max_value=int(project["expected_chapters"]),
                    value=default_start, step=1, key=draft_prefix + "_arc_start",
                ))
                arc_count_max = min(
                    novel_authoring.MAX_PLAN_ARC_CHAPTERS,
                    int(project["expected_chapters"]) - arc_start + 1,
                )
                default_count = (
                    next_arc["chapter_count"] if next_arc and arc_start == default_start else arc_count_max
                )
                arc_count = int(st.number_input(
                    "Capítulos neste arco", min_value=1, max_value=arc_count_max,
                    value=min(default_count, arc_count_max), step=1, key=draft_prefix + "_arc_count",
                ))
                planned_count = len(project.get("chapter_outlines") or [])
                st.caption(
                    f"Plano progressivo: {planned_count}/{int(project['expected_chapters'])} capítulos "
                    f"em arcos de até {novel_authoring.MAX_PLAN_ARC_CHAPTERS}. Cada arco fica pendente "
                    "para sua revisão antes de entrar no cânone."
                )
                if st.button(
                    "Gerar arco para revisão", disabled=integrated,
                    key=draft_prefix + "_plan_arc",
                ):
                    try:
                        candidate = novel_authoring.generate_plan_candidate(
                            data_dir, project_id, chapter_start=arc_start, chapter_count=arc_count,
                        )
                        st.success("Arco candidato salvo para revisão: " + candidate["candidate_id"][:8])
                    except Exception as exc:
                        st.error("Arco não gerado: " + str(exc))
            elif st.button("Gerar plano estruturado", disabled=integrated, key=draft_prefix + "_plan"):
                try:
                    candidate = novel_authoring.generate_plan_candidate(data_dir, project_id)
                    st.success("Plano candidato salvo para revisão: " + candidate["candidate_id"][:8])
                except Exception as exc:
                    st.error("Plano não gerado: " + str(exc))
            length_unit_label = "caracteres chineses" if project["source_language"] == "zh-CN" else "palavras"
            target_words = int(st.number_input(
                f"Tamanho aproximado do rascunho ({length_unit_label})", min_value=100, max_value=3000,
                value=800, step=100, key=draft_prefix + "_target_words",
            ))
            planned_chapter_numbers = {
                int(row["chapter_number"]) for row in project.get("chapter_outlines", [])
                if isinstance(row, dict) and type(row.get("chapter_number")) is int
            }
            chapter_requires_arc = (
                int(project["expected_chapters"]) > 80 and chapter_number not in planned_chapter_numbers
            )
            if chapter_requires_arc:
                st.caption("Aprove primeiro o arco que contém este capítulo.")
            if st.button(
                "Gerar candidato do capítulo selecionado",
                disabled=integrated or not bool(str(project.get("outline") or "").strip()) or chapter_requires_arc,
                key=draft_prefix + "_chapter",
            ):
                try:
                    candidate = novel_authoring.generate_chapter_candidate(
                        data_dir, project_id, chapter_number=chapter_number, target_words=target_words,
                    )
                    st.success("Capítulo candidato salvo para revisão: " + candidate["candidate_id"][:8])
                except Exception as exc:
                    st.error("Capítulo não gerado: " + str(exc))
            candidates = novel_authoring.list_candidates(data_dir, project_id)
            if candidates:
                candidate_ids = [row["candidate_id"] for row in candidates]
                labels = {
                    row["candidate_id"]: (
                        f"{('Arco ' + str(row.get('chapter_start')) + '-' + str(row.get('chapter_end'))) if row.get('plan_scope') == 'arc' else row['kind']} · {row.get('status', '')} · "
                        f"r{int(row.get('candidate_revision') or 1)} · {row['candidate_id'][:8]}"
                    )
                    for row in candidates
                }
                candidate_id = st.selectbox("Candidato salvo", candidate_ids,
                                            format_func=lambda key: labels[key],
                                            key=draft_prefix + "_candidate")
                try:
                    candidate = novel_authoring.read_candidate(data_dir, project_id, candidate_id)
                    output = candidate.get("output") or {}
                    candidate_revision = int(candidate.get("candidate_revision") or 1)
                    candidate_digest = str(candidate.get("candidate_sha256") or "")
                    candidate_key = f"{draft_prefix}_{candidate_id}_r{candidate_revision}_{candidate_digest[:8]}"
                    editable = candidate.get("status") == "pending_review" and not integrated
                    issues = candidate.get("quality_issues") or []
                    candidate_row = next((row for row in candidates if row["candidate_id"] == candidate_id), {})
                    candidate_history = candidate_row.get("revision_history") or []
                    if len(candidate_history) > 1:
                        st.caption("Revisões preservadas: " + ", ".join(
                            f"r{int(item['revision'])} · {str(item['candidate_sha256'])[:8]}"
                            for item in candidate_history if isinstance(item, dict)
                        ))
                        version_choices = [int(item["revision"]) for item in candidate_history if isinstance(item, dict)]
                        selected_version = st.selectbox(
                            "Versão anterior para restaurar", version_choices,
                            format_func=lambda value: f"Revisão {value}",
                            key=candidate_key + "_history",
                        )
                        if st.button(
                            "Restaurar versão como nova revisão",
                            disabled=not editable or selected_version == candidate_revision,
                            key=candidate_key + "_restore",
                        ):
                            try:
                                historical = novel_authoring.read_candidate_revision(
                                    data_dir, project_id, candidate_id, selected_version,
                                )
                                revised = novel_authoring.revise_candidate(
                                    data_dir, project_id, candidate_id,
                                    output=historical.get("output") or {},
                                    expected_candidate_sha256=candidate_digest,
                                )
                                st.success(f"Versão restaurada como nova revisão {revised['candidate_revision']}; nenhuma versão anterior foi substituída.")
                                st.rerun()
                            except Exception as exc:
                                st.error("Versão anterior não restaurada: " + str(exc))
                    if candidate.get("kind") == "plan":
                        is_arc_plan = candidate.get("plan_scope") == "arc"
                        if is_arc_plan:
                            arc_start = int(candidate.get("chapter_start") or 0)
                            arc_end = int(candidate.get("chapter_end") or 0)
                            st.info(f"Plano do arco: capítulos {arc_start}-{arc_end}.")
                            plan_arc_title = st.text_input(
                                "Título do arco", value=str(output.get("arc_title") or ""),
                                disabled=not editable, key=candidate_key + "_arc_title",
                            )
                            plan_arc_summary = st.text_area(
                                "Resumo do arco", value=str(output.get("arc_summary") or ""),
                                height=120, disabled=not editable, key=candidate_key + "_arc_summary",
                            )
                        else:
                            plan_arc_title = str(output.get("arc_title") or "")
                            plan_arc_summary = str(output.get("arc_summary") or "")
                        st.write("Revise a proposta antes de aplicar. Escolha um capítulo para editar o título e seus acontecimentos.")
                        if is_arc_plan:
                            st.caption("Um arco altera seus capítulos. Campos globais só podem ser preenchidos enquanto estiverem vazios.")
                        plan_synopsis = st.text_area(
                            "Sinopse candidata", value=str(output.get("synopsis") or ""), height=120,
                            disabled=not editable or (is_arc_plan and bool(project.get("synopsis"))),
                            key=candidate_key + "_synopsis",
                        )
                        plan_world = st.text_area(
                            "Regras do mundo candidatas", value=str(output.get("world_notes") or ""), height=120,
                            disabled=not editable or (is_arc_plan and bool(project.get("world_notes"))),
                            key=candidate_key + "_world",
                        )
                        plan_characters = st.text_area(
                            "Personagens candidatas", value=str(output.get("character_notes") or ""), height=120,
                            disabled=not editable or (is_arc_plan and bool(project.get("character_notes"))),
                            key=candidate_key + "_characters",
                        )
                        outlines = output.get("chapter_outlines") or []
                        chapter_numbers = [int(item["chapter_number"]) for item in outlines]
                        plan_chapter_number = st.selectbox(
                            "Capítulo do plano", chapter_numbers,
                            format_func=lambda number: f"Capítulo {number}",
                            key=candidate_key + "_chapter_number",
                        )
                        plan_outline = next(item for item in outlines
                                            if int(item["chapter_number"]) == plan_chapter_number)
                        plan_title = st.text_input(
                            "Título proposto", value=str(plan_outline.get("title") or ""),
                            disabled=not editable, key=candidate_key + f"_chapter_{plan_chapter_number}_title",
                        )
                        original_beats = [str(beat) for beat in plan_outline.get("beats") or []]
                        plan_beats = st.text_area(
                            "Acontecimentos, um por linha", value="\n".join(original_beats), height=180,
                            disabled=not editable, key=candidate_key + f"_chapter_{plan_chapter_number}_beats",
                        )
                        edited_plan = json.loads(json.dumps(output, ensure_ascii=False))
                        edited_plan["synopsis"] = str(plan_synopsis)
                        edited_plan["world_notes"] = str(plan_world)
                        edited_plan["character_notes"] = str(plan_characters)
                        if is_arc_plan:
                            edited_plan["arc_title"] = str(plan_arc_title)
                            edited_plan["arc_summary"] = str(plan_arc_summary)
                        edited_outline = next(item for item in edited_plan["chapter_outlines"]
                                              if int(item["chapter_number"]) == plan_chapter_number)
                        edited_outline["title"] = str(plan_title)
                        edited_outline["beats"] = [line.strip() for line in str(plan_beats).splitlines() if line.strip()]
                        plan_unchanged = (
                            str(plan_synopsis) == str(output.get("synopsis") or "")
                            and str(plan_world) == str(output.get("world_notes") or "")
                            and str(plan_characters) == str(output.get("character_notes") or "")
                            and (
                                not is_arc_plan
                                or (
                                    str(plan_arc_title) == str(output.get("arc_title") or "")
                                    and str(plan_arc_summary) == str(output.get("arc_summary") or "")
                                )
                            )
                            and str(plan_title) == str(plan_outline.get("title") or "")
                            and [line.strip() for line in str(plan_beats).splitlines() if line.strip()] == original_beats
                        )
                        if st.button("Salvar alterações do plano candidato",
                                     disabled=not editable or plan_unchanged,
                                     key=candidate_key + "_save_plan"):
                            try:
                                revised = novel_authoring.revise_candidate(
                                    data_dir, project_id, candidate_id, output=edited_plan,
                                    expected_candidate_sha256=candidate_digest,
                                )
                                st.success(f"Revisão {revised['candidate_revision']} do plano salva; a versão anterior foi preservada.")
                                st.rerun()
                            except Exception as exc:
                                st.error("Revisão do plano não salva: " + str(exc))
                        if st.button(
                            "Aplicar arco revisado" if is_arc_plan else "Aplicar plano revisado ao projeto",
                            disabled=not editable or not plan_unchanged,
                            key=candidate_key + "_accept_plan",
                        ):
                            novel_authoring.accept_plan_candidate(data_dir, project_id, candidate_id)
                            st.success(
                                "Arco aprovado e integrado ao mapa da novel."
                                if is_arc_plan else "Plano aplicado como nova revisão."
                            )
                            st.rerun()
                    else:
                        with st.expander("Revisao editorial assistida", expanded=False):
                            st.caption("A avaliacao por IA e consultiva, presa ao hash exato deste candidato. Ela nunca aceita nem publica o capitulo e nao substitui uma revisao humana independente.")
                            review_key = candidate_key + "_editorial_review"
                            if st.button(
                                "Avaliar capitulo com IA",
                                disabled=not editable or candidate.get("status") != "pending_review",
                                key=review_key,
                            ):
                                try:
                                    novel_editorial_review.review_candidate(data_dir, project_id, candidate_id)
                                    st.success("Avaliacao salva para esta revisao do capitulo.")
                                except Exception as exc:
                                    st.error("Avaliacao nao concluida: " + str(exc))
                            try:
                                editorial = novel_editorial_review.latest_review(data_dir, project_id, candidate_id)
                            except Exception as exc:
                                editorial = None
                                st.warning("A avaliacao salva nao passou na verificacao atual: " + str(exc))
                            if editorial:
                                st.write({"Media consultiva": editorial.get("average"), **(editorial.get("scores") or {})})
                                st.caption("Esta nota automatizada nao e certificacao editorial 9/10 nem autorizacao de publicacao.")
                                removed_numeric_facts = editorial.get("unsupported_numeric_facts_removed")
                                if type(removed_numeric_facts) is int and removed_numeric_facts > 0:
                                    st.info(
                                        "O revisor sugeriu datas, horarios ou quantidades sem apoio no capitulo "
                                        "ou no esboco; essas sugestoes foram removidas."
                                    )
                                for adjustment in editorial.get("score_adjustments") or []:
                                    if not isinstance(adjustment, dict) or adjustment.get("dimension") != "canon_outline":
                                        continue
                                    if adjustment.get("reason_code") == "possible_outline_beat_omitted":
                                        st.warning(
                                            "A checagem determinística sinalizou possível omissão no esboço; "
                                            "a nota automática de aderência foi limitada a 8/10 até revisão humana."
                                        )
                                    elif adjustment.get("reason_code") == "possible_unplanned_numeric_details":
                                        st.warning(
                                            "A checagem encontrou valores numéricos sem apoio no cânone ou no esboço; "
                                            "revise antes de aceitar o capítulo."
                                        )
                                    elif adjustment.get("reason_code") == "possible_outline_beats_out_of_order":
                                        indices = adjustment.get("beat_indices")
                                        if isinstance(indices, list) and len(indices) >= 2:
                                            labels = ", ".join(str(index) for index in indices[:8]
                                                               if type(index) is int and index >= 1)
                                            st.warning(
                                                "A checagem determinística sinalizou possível inversão de ordem "
                                                f"entre os itens {labels}; a nota automática de aderência foi "
                                                "limitada a 8/10 até revisão humana."
                                            )
                                st.write("Resumo", editorial.get("summary"))
                                for evidence in editorial.get("evidence") or []:
                                    st.write(evidence)
                                if editorial.get("priority_actions"):
                                    st.write("Revisoes prioritarias", editorial["priority_actions"])
                        if issues:
                            st.warning("O candidato tem alertas de continuidade que precisam ser corrigidos: " + "; ".join(str(item) for item in issues))
                        for warning in candidate.get("quality_warnings") or []:
                            if not isinstance(warning, dict):
                                continue
                            if warning.get("code") == "possible_outline_beat_omitted":
                                try:
                                    beat_index = int(warning.get("beat_index") or 0)
                                    coverage = float(warning.get("coverage") or 0)
                                except (TypeError, ValueError):
                                    continue
                                anchors = warning.get("unmatched_anchors")
                                missing = ", ".join(str(item)[:40] for item in anchors[:5]) if isinstance(anchors, list) else ""
                                beat_text = str(warning.get("beat_text") or "").strip()[:240]
                                event = f" Evento esperado: «{beat_text}»." if beat_text else ""
                                if beat_index >= 1 and 0 <= coverage < novel_authoring.OUTLINE_BEAT_WARNING_THRESHOLD:
                                    detail = f" Termos que talvez faltem: {missing}." if missing else ""
                                    st.warning(
                                        f"Aviso não bloqueante: confira o item {beat_index} do esboço."
                                        f"{event} A checagem lexical encontrou cobertura limitada ({coverage:.0%}); "
                                        f"pode ser uma paráfrase.{detail}"
                                    )
                                continue
                            if warning.get("code") == "possible_outline_beats_out_of_order":
                                indices = warning.get("beat_indices")
                                if (isinstance(indices, list) and len(indices) == 2
                                        and all(type(index) is int and index >= 1 for index in indices)
                                        and indices[1] == indices[0] + 1):
                                    st.warning(
                                        f"Aviso não bloqueante: os itens {indices[0]} e {indices[1]} do esboço "
                                        "podem estar fora de ordem. A checagem é lexical; compare a sequência "
                                        "dos acontecimentos e revise se necessário."
                                    )
                                continue
                            if warning.get("code") != "possible_repeated_chapter":
                                continue
                            try:
                                repeated_chapter = int(warning.get("chapter_number") or 0)
                                overlap = float(warning.get("overlap") or 0)
                            except (TypeError, ValueError):
                                continue
                            if repeated_chapter >= 1 and 0 <= overlap <= 1:
                                st.warning(
                                    f"Aviso não bloqueante: o texto pode repetir o capítulo {repeated_chapter} "
                                    f"({overlap:.0%} de sobreposição textual). Compare os acontecimentos e revise se necessário."
                                )
                        title_text = st.text_input(
                            "Título do capítulo candidato", value=str(output.get("title") or ""),
                            disabled=not editable, key=candidate_key + "_title",
                        )
                        chapter_text = st.text_area(
                            "Texto do candidato — edite antes de aceitar",
                            value=str(output.get("text") or ""), height=320, disabled=not editable,
                            key=candidate_key + "_text",
                        )
                        chapter_unchanged = (
                            str(title_text) == str(output.get("title") or "")
                            and str(chapter_text) == str(output.get("text") or "")
                        )
                        if st.button("Salvar alterações do capítulo candidato",
                                     disabled=not editable or chapter_unchanged,
                                     key=candidate_key + "_save_chapter"):
                            try:
                                revised = novel_authoring.revise_candidate(
                                    data_dir, project_id, candidate_id,
                                    output={"title": title_text, "text": chapter_text},
                                    expected_candidate_sha256=candidate_digest,
                                )
                                st.success(f"Revisão {revised['candidate_revision']} do capítulo salva; a versão anterior foi preservada.")
                                st.rerun()
                            except Exception as exc:
                                st.error("Revisão do capítulo não salva: " + str(exc))
                        if st.button("Aceitar capítulo revisado e salvar no manuscrito",
                                     disabled=not editable or not chapter_unchanged or bool(issues),
                                     key=candidate_key + "_accept_chapter"):
                            novel_authoring.accept_chapter_candidate(data_dir, project_id, candidate_id)
                            st.success("Capítulo salvo como nova revisão; versões anteriores preservadas.")
                            st.rerun()
                    if st.button("Rejeitar este candidato",
                                 disabled=integrated or candidate.get("status") != "pending_review",
                                 key=draft_prefix + "_reject_" + candidate_id):
                        novel_authoring.reject_candidate(data_dir, project_id, candidate_id)
                        st.info("Candidato rejeitado e preservado no histórico.")
                        st.rerun()
                except Exception as exc:
                    st.error("Candidato não pôde ser conferido: " + str(exc))
            else:
                st.info("Ainda não há candidatos de IA neste projeto.")
        current = novel_authoring.read_chapter(data_dir, project_id, chapter_number) or {}
        chapter_title = st.text_input("Título do capítulo", value=str(current.get("title") or ""),
                                      key="nf_novel_draft_chapter_title")
        chapter_text = st.text_area("Texto do capítulo", value=str(current.get("text") or ""),
                                    height=320, key="nf_novel_draft_chapter_text")
        if st.button("Salvar capítulo como nova revisão",
                     disabled=integrated or not str(chapter_title or "").strip() or not str(chapter_text or "").strip(),
                     key="nf_novel_draft_save_chapter"):
            try:
                saved = novel_authoring.save_chapter(
                    data_dir, project_id, chapter_number=chapter_number,
                    title=chapter_title, text=chapter_text,
                )
                st.success(f"Capítulo {chapter_number}, revisão {saved['revision']} salva. Versões anteriores preservadas.")
            except Exception as exc:
                st.error("Capítulo não salvo: " + str(exc))

        saved_numbers = [row["chapter_number"] for row in project["chapters"]]
        complete = saved_numbers == list(range(1, int(project["expected_chapters"]) + 1))
        licensed = project["license_authorized"] is True and bool(str(project.get("authorization_basis") or "").strip())
        if not complete:
            st.info("A biblioteca só receberá o manuscrito quando todos os capítulos planejados estiverem salvos, em ordem.")
        elif not licensed:
            st.info("A biblioteca exige a confirmação explícita dos direitos antes de tradução ou audiobook.")
        if st.button("Integrar manuscrito completo à biblioteca", disabled=integrated or not (complete and licensed),
                     key="nf_novel_draft_finalize"):
            try:
                result = novel_authoring.finalize_to_library(data_dir, project_id)
                st.session_state["nf_novel_selection"] = result["reference"]
                st.success("Manuscrito integrado pela validação padrão de livros.")
                st.rerun()
            except Exception as exc:
                st.error("Integração não liberada: " + str(exc))


def render_novel_workspace(st: Any, *, data_dir: Path | str) -> None:
    st.header("📖 Novel e livros")
    st.caption("Estúdio de escrita com revisões persistentes, mais biblioteca, tradução, audiobook e exportação validados.")
    render_novel_authoring_panel(st, data_dir)
    from novelfinder.ui.books_source_panel import render_books_source_panel
    render_books_source_panel(st, data_dir=data_dir)
    books = library.list_books(data_dir)
    with st.expander("Importar livro salvo", expanded=not books):
        st.caption("Importe um JSON de livro com capítulos completos no próprio arquivo. Os arquivos já salvos e seus checkpoints são preservados.")
        uploaded = st.file_uploader("Arquivo do livro", type=["json"], key="nf_novel_import_file")
        language = st.selectbox("Idioma original quando não estiver no arquivo", ["zh-CN", "en-US", "pt-BR"],
                                key="nf_novel_import_language")
        if st.button("Importar para a biblioteca", disabled=uploaded is None, key="nf_novel_import"):
            try:
                if int(getattr(uploaded, "size", 0)) > library.MAX_MANIFEST_BYTES:
                    raise ValueError("O arquivo deve ter até 16 MiB.")
                outcome = library.import_book(data_dir, uploaded.getvalue(), source_language=language)
                st.session_state["nf_novel_selection"] = outcome["reference"]
                st.session_state["nf_novel_import_notice"] = (
                    "Livro importado." if outcome["created"] else "Este livro já estava salvo; nenhum arquivo foi substituído.")
                st.rerun()
            except Exception as exc:
                st.error("Importação não concluída: " + str(exc))
        with st.expander("Formato aceito"):
            st.code(json.dumps({
                "title": "Título do livro", "source_language": "pt-BR",
                "license_authorized": False,
                "chapters": [{"chapter_number": 1, "text": "Texto integral do capítulo."}],
            }, ensure_ascii=False, indent=2), language="json")
            st.caption("license_authorized registra a autorização de origem exigida pelo serviço de livros. O exemplo não representa autorização nem cria um projeto.")

    notice = st.session_state.pop("nf_novel_import_notice", "")
    if notice:
        st.success(notice)
    if not books:
        st.info("Nenhum livro com manifesto foi encontrado nas pastas de livros desta instalação. Importar um livro abre a leitura e a exportação aqui.")
        st.caption("A autoria assistida e a coleta de índices estão disponíveis acima. Os capítulos coletados entram na biblioteca após a conferência do intervalo solicitado.")
        return
    references = [row["reference"] for row in books]
    labels = {row["reference"]: row["title"] + " · " + row["reference"].split("/")[-1] for row in books}
    if st.session_state.get("nf_novel_selection") not in references:
        st.session_state.pop("nf_novel_selection", None)
    reference = st.selectbox("Livro salvo", references, format_func=lambda key: labels[key], key="nf_novel_selection")
    try:
        snapshot = library.read_book(data_dir, reference)
    except Exception as exc:
        st.error("O livro não pôde ser aberto: " + str(exc))
        return
    manifest = snapshot["manifest"]
    chapters = manifest["chapters"]
    prefix = "nf_novel_" + hashlib.sha256(reference.encode()).hexdigest()[:12]
    st.write({"Título": snapshot["title"], "Idioma original": snapshot["source_language"],
              "Capítulos": snapshot["chapter_count"]})
    collection = manifest.get("source_collection")
    if isinstance(collection, dict) and collection.get("coverage") == "requested_chapters_only":
        selected = collection.get("required_chapters")
        if isinstance(selected, list) and selected and all(type(n) is int for n in selected):
            st.caption(f"Escopo desta edição: capítulos {selected[0]} a {selected[-1]}. A coleta confirma esse intervalo; não certifica a extensão completa da obra.")
    numbers = [chapter["chapter_number"] for chapter in chapters]
    chosen = st.selectbox("Capítulo", numbers, key=prefix + "_chapter")
    chapter = next(row for row in chapters if row["chapter_number"] == chosen)
    st.text_area("Texto original", value=chapter["text"], height=320, disabled=True, key=prefix + f"_source_{chosen}")
    if st.checkbox("Ler a tradução portuguesa salva deste capítulo", key=prefix + "_show_translation"):
        try:
            from novelfinder.services.books_translation_validation import load_validated_chapter
            library._bounded_inputs(Path(snapshot["directory"]), manifest)
            saved, proof = load_validated_chapter(snapshot["directory"], chapter)
            translated = "\n\n".join(str(row["translated_text"]) for row in saved["segments"])
            st.text_area("Tradução portuguesa validada", value=translated, height=320, disabled=True,
                         key=prefix + f"_translation_{chosen}_" + proof["text_sha256"][:12])
        except Exception as exc:
            st.info("A tradução deste capítulo ainda não passou na validação atual: " + str(exc))

    with st.expander("Validação dos capítulos salvos"):
        st.caption("A validação consulta os arquivos atuais e não executa tradução, voz ou publicação.")
        if st.button("Validar capítulos salvos", key=prefix + "_validate"):
            try:
                st.session_state[prefix + "_validation"] = library.validate_saved_book(data_dir, reference)
            except Exception as exc:
                st.error("Validação não concluída: " + str(exc))
        report = st.session_state.get(prefix + "_validation")
        if isinstance(report, dict) and report.get("manifest_sha256") == snapshot["manifest_sha256"]:
            checked = datetime.fromtimestamp(float(report["audited_at"]), timezone.utc).strftime("%d/%m/%Y %H:%M:%S UTC")
            st.caption("Última verificação: " + checked + ". A exportação verifica os arquivos novamente.")
            st.write({"Capítulos validados em português": report["completed_chapters"],
                      "Total": report["total_chapters"], "Pendentes": len(report["pending_chapters"])})
            if report.get("manifest_errors"):
                st.error("Problemas no manifesto: " + "; ".join(report["manifest_errors"]))
            rows = [{"Capítulo": row["chapter_number"], "Validado": row["valid"],
                     "Pendências": ", ".join(row["issues"])} for row in report["chapters"][:200]]
            st.dataframe(rows, hide_index=True, width="stretch")
            if len(report["chapters"]) > 200:
                st.caption("Exibindo os primeiros 200 capítulos do relatório.")
        else:
            st.caption("Ainda não há verificação desta versão do manifesto nesta sessão.")

    with st.expander("Tradução e acompanhamento", expanded=False):
        from novelfinder.services.books_translation_status import render_books_translation_panel
        render_books_translation_panel(snapshot["directory"], manifest)

    validation = st.session_state.get(prefix + "_validation")
    audio_ready, audio_reason = _audiobook_readiness(manifest, validation, snapshot["manifest_sha256"])
    with st.expander("Audiobook do livro", expanded=False):
        st.caption("A geração mantém o cursor por capítulo e segmento. O serviço verifica novamente as traduções, a licença e a voz autorizada antes de sintetizar.")
        st.info(audio_reason)
        if st.button("Gerar ou retomar audiobook", disabled=not audio_ready, key=prefix + "_audiobook"):
            try:
                from novelfinder.services.books_audio_renderer import render_book
                outcome = render_book(snapshot["directory"])
                status = str(outcome.get("status") or "desconhecido")
                if status == "completed":
                    st.success("Audiobook concluído e validado.")
                elif status in {"waiting_translation", "blocked"}:
                    st.warning("Audiobook não liberado: " + str(outcome.get("reason") or status))
                else:
                    st.write("Estado do audiobook: " + status)
                st.write({"Capítulos concluídos": outcome.get("completed_chapters", 0),
                          "Capítulo atual": outcome.get("current_chapter"),
                          "Segmento atual": outcome.get("current_segment")})
            except Exception as exc:
                st.error("Audiobook não gerado; os gates continuam ativos: " + str(exc))

    with st.expander("Exportar uma edição", expanded=True):
        edition = st.selectbox("Conteúdo", ["Texto original", "Tradução portuguesa completa", "Tradução portuguesa parcial"],
                               key=prefix + "_edition")
        formats = library.available_export_formats()
        if "pdf" not in formats:
            st.caption("PDF indisponível nesta instalação. TXT, DOCX e EPUB estão disponíveis.")
        if st.session_state.get(prefix + "_format") not in formats:
            st.session_state.pop(prefix + "_format", None)
        kind = st.selectbox("Formato", formats, format_func=str.upper, key=prefix + "_format")
        if st.button("Gerar arquivo desta edição", key=prefix + "_export"):
            try:
                item = library.export_book(data_dir, reference, kind, original=edition == "Texto original",
                                           partial=edition == "Tradução portuguesa parcial")
                st.session_state[prefix + "_exported"] = item
                st.success("Edição já conferida; o arquivo existente foi reutilizado." if item.get("reused")
                           else "Nova edição salva; os arquivos anteriores foram preservados.")
            except Exception as exc:
                st.error("A edição não foi liberada: " + str(exc))
        item = st.session_state.get(prefix + "_exported")
        if isinstance(item, dict):
            try:
                raw = library.exported_bytes(data_dir, item)
                mime = {"txt": "text/plain", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        "pdf": "application/pdf", "epub": "application/epub+zip"}[Path(item["filename"]).suffix.lstrip(".")]
                st.download_button("Baixar edição gerada", raw, file_name=item["filename"], mime=mime,
                                   key=prefix + "_download_" + item["sha256"][:12])
            except Exception as exc:
                st.info("A edição anterior não está disponível para download: " + str(exc))
    st.caption("A biblioteca reúne edições importadas e capítulos coletados por índice. A origem, a autorização, as traduções e a voz são conferidas em cada etapa.")
