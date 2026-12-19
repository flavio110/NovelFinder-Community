from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any


def _value(value: Any) -> str:
    if value is None or value == "":
        return "Não confirmado"
    if isinstance(value, list):
        return (
            ", ".join(html.escape(str(item)) for item in value)
            or "Não confirmado"
        )
    if isinstance(value, dict):
        return html.escape(
            json.dumps(value, ensure_ascii=False)
        )
    return html.escape(str(value))


def _list_section(title: str, items: list[Any]) -> str:
    if not items:
        body = "<p>Não confirmado.</p>"
    else:
        body = "<ul>" + "".join(
            f"<li>{_value(item)}</li>" for item in items
        ) + "</ul>"
    return f"<section><h2>{html.escape(title)}</h2>{body}</section>"


def _sources_table(verification: dict[str, Any]) -> str:
    top = verification.get("top_candidate") or {}
    sources = top.get("sources") or []
    if not top.get("verified") and not top.get("confirmed"):
        return "<p>O melhor candidato não passou pelo filtro mínimo; suas fontes não são tratadas como prova.</p>"
    if not sources:
        return "<p>Nenhuma fonte externa validada.</p>"

    rows = ""
    for source in sources:
        url = html.escape(str(source.get("url") or ""))
        label = html.escape(
            str(source.get("page_title") or source.get("platform") or url)
        )
        official = "Sim" if source.get("official") else "Não"
        rows += (
            "<tr>"
            f"<td>{label}</td>"
            f"<td>{html.escape(str(source.get('platform') or ''))}</td>"
            f"<td>{official}</td>"
            f'<td><a href="{url}">abrir</a></td>'
            "</tr>"
        )

    return (
        "<table><thead><tr>"
        "<th>Fonte</th><th>Plataforma</th><th>Oficial</th><th>Link</th>"
        f"</tr></thead><tbody>{rows}</tbody></table>"
    )


def _chapter_table(verification: dict[str, Any]) -> str:
    chapters = verification.get("chapter_matches") or []
    if not chapters:
        return "<p>Nenhum capítulo confirmado.</p>"

    rows = ""
    for item in chapters:
        url = html.escape(str(item.get("url") or ""))
        number = item.get("chapter_number")
        rows += (
            "<tr>"
            f"<td>{_value(number)}</td>"
            f"<td>{_value(item.get('page_title'))}</td>"
            f"<td>{_value(item.get('score'))}%</td>"
            f"<td>{_value(item.get('matched_terms'))}</td>"
            f'<td><a href="{url}">abrir</a></td>'
            "</tr>"
        )
    return (
        "<table><thead><tr>"
        "<th>Capítulo</th><th>Página</th><th>Força</th>"
        "<th>Termos coincidentes</th><th>Link</th>"
        f"</tr></thead><tbody>{rows}</tbody></table>"
    )



def _reading_sources_table(where: dict[str, Any]) -> str:
    sources = where.get("reading_sources") or []
    if not sources:
        return "<p>Nenhuma fonte de leitura encontrada.</p>"
    labels = {
        "official_reading": "Leitura oficial",
        "reading": "Leitura",
        "adaptation": "Adaptação",
        "reference": "Referência",
        "generic": "Página genérica",
        "official": "Oficial",
        "index": "Índice/obra",
        "mirror": "Espelho",
        "chapter": "Capítulo",
        "unknown": "Outra fonte",
    }
    rows = ""
    for item in sources:
        url = html.escape(str(item.get("url") or ""))
        title = html.escape(str(item.get("title") or item.get("domain") or url))
        source_type = labels.get(
            str(item.get("source_kind") or item.get("type")),
            "Outra fonte",
        )
        available = item.get("available")
        if available is True and item.get("content_verified") is True:
            status = "Conteúdo verificado"
        elif available is True:
            status = "Acessível, conteúdo não confirmado"
        elif available is None:
            status = "Ainda não aberta"
        else:
            status = "Indisponível"
        rows += ("<tr>" f"<td>{title}</td>" f"<td>{html.escape(source_type)}</td>" f"<td>{html.escape(status)}</td>" f"<td>{_value(item.get('chapter_number'))}</td>" f'<td><a href="{url}">abrir</a></td>' "</tr>")
    return ("<table><thead><tr><th>Fonte</th><th>Tipo</th><th>Status</th><th>Capítulo</th><th>Link</th>" f"</tr></thead><tbody>{rows}</tbody></table>")

def generate_html_report(
    *,
    result: dict[str, Any],
    video_title: str,
    source_url: str,
    output_path: Path,
) -> None:
    identification = result.get("identification") or {}
    correspondence = result.get("correspondence") or {}
    chapter_analysis = result.get("chapter_analysis") or {}
    entities = result.get("entities") or {}
    where = result.get("where_to_read") or {}
    candidates = result.get("top_candidates") or []
    verification = result.get("_verification") or {}
    title_guard = verification.get("title_guard") or {}

    candidate_rows = ""
    for item in candidates:
        candidate_rows += f"""
        <tr>
          <td>{_value(item.get('name'))}</td>
          <td>{_value(item.get('compatibility'))}%</td>
          <td>{_value(item.get('matching_points'))}</td>
          <td>{_value(item.get('differences'))}</td>
        </tr>
        """
    if not candidate_rows:
        candidate_rows = (
            '<tr><td colspan="4">Nenhum candidato validado.</td></tr>'
        )

    state_class = (
        "confirmed"
        if result.get("identified")
        else "probable"
        if result.get("confidence", 0) >= 58
        else "unknown"
    )

    document = f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Relatório NovelFinder</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;max-width:1120px;margin:36px auto;padding:0 22px;color:#18212b;line-height:1.55;background:#f5f7f9}}
header,section{{border:1px solid #d7dde3;border-radius:14px;padding:18px;margin:14px 0;background:#fff}}
header{{border-top:5px solid #263b50}}
.badge{{display:inline-block;padding:7px 12px;border-radius:999px;background:#e9eef3;font-weight:700}}
.confirmed{{border-left:6px solid #27864b}} .probable{{border-left:6px solid #b98212}} .unknown{{border-left:6px solid #8b3844}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}}
.card{{border:1px solid #d7dde3;border-radius:12px;padding:16px;background:#fff}}
table{{width:100%;border-collapse:collapse;font-size:.94rem}} th,td{{border:1px solid #d7dde3;padding:9px;text-align:left;vertical-align:top}}
th{{background:#eef2f5}} small{{color:#5f6b76}} a{{color:#0b5bb5}}
code{{white-space:pre-wrap}}
@media print{{body{{margin:0;max-width:none;background:#fff}}}}
</style>
</head>
<body>
<header class="{state_class}">
<h1>NovelFinder v0.9.0.1 — Relatório verificável</h1>
<p>
<span class="badge">Confiança: {_value(result.get('confidence', 0))}%</span>
<span class="badge">Estado: {'Confirmada' if result.get('identified') else 'Não confirmada'}</span>
</p>
<small>O título, a descrição e a thumbnail do vídeo não foram usados como prova.</small>
</header>

<section>
<h2>Identificação</h2>
<div class="grid">
<div class="card"><strong>Nome original</strong><br>{_value(identification.get('original_name'))}</div>
<div class="card"><strong>Nome chinês</strong><br>{_value(identification.get('chinese_name'))}</div>
<div class="card"><strong>Nome em inglês</strong><br>{_value(identification.get('english_name'))}</div>
<div class="card"><strong>Nome em português</strong><br>{_value(identification.get('portuguese_name'))}</div>
<div class="card"><strong>Autor</strong><br>{_value(identification.get('author'))}</div>
<div class="card"><strong>Plataforma oficial</strong><br>{_value(identification.get('official_platform'))}</div>
<div class="card"><strong>Status / capítulos</strong><br>{_value(identification.get('status'))} — {_value(identification.get('chapter_count'))}</div>
<div class="card"><strong>Proteção de título</strong><br>{_value(title_guard.get('action'))}</div>
</div>
</section>

<section>
<h2>Provas externas da obra</h2>
{_sources_table(verification)}
</section>

<section>
<h2>Correspondência com capítulos</h2>
<p><strong>Estimativa:</strong> {_value(correspondence.get('approximate_chapter'))}</p>
<p><strong>Arco:</strong> {_value(correspondence.get('arc'))}</p>
<p><strong>Evento:</strong> {_value(correspondence.get('event'))}</p>
<p><strong>Capítulo inicial estimado:</strong> {_value(chapter_analysis.get('estimated_start_chapter'))}</p>
<p><strong>Até o capítulo estimado:</strong> {_value(chapter_analysis.get('estimated_end_chapter'))}</p>
<p><strong>Confiança do alinhamento:</strong> {_value(chapter_analysis.get('confidence'))}%</p>
<p><strong>Método:</strong> {_value(chapter_analysis.get('method'))}</p>
<p><small>{_value(chapter_analysis.get('disclaimer'))}</small></p>
{_chapter_table(verification)}
</section>

{_list_section('Evidências internas do vídeo', result.get('observed_evidence') or [])}
{_list_section('Evidências específicas confirmadas por fontes', result.get('source_supported_facts') or [])}
{_list_section('Contexto histórico geral — não usado para identificar', result.get('contextual_facts') or [])}
{_list_section('Inferências', result.get('inferences') or [])}
{_list_section('Conflitos e lacunas', result.get('conflicts_or_gaps') or [])}

<section>
<h2>Ranking determinístico de candidatos</h2>
<table>
<thead><tr><th>Obra</th><th>Pontuação</th><th>Coincidências</th><th>Limitações</th></tr></thead>
<tbody>{candidate_rows}</tbody>
</table>
</section>

<section>
<h2>Entidades</h2>
<p><strong>Personagens:</strong> {_value(entities.get('characters'))}</p>
<p><strong>Relações:</strong> {_value(entities.get('relationships'))}</p>
<p><strong>Locais:</strong> {_value(entities.get('locations'))}</p>
<p><strong>Organizações:</strong> {_value(entities.get('organizations'))}</p>
<p><strong>Técnicas, poderes e itens:</strong> {_value(entities.get('techniques_powers_items'))}</p>
<p><strong>Sistemas:</strong> {_value(entities.get('systems'))}</p>
<p><strong>Linha do tempo:</strong> {_value(entities.get('chronology'))}</p>
</section>

<section>
<h2>Onde encontrar e ler a obra</h2>
<p><strong>Fontes oficiais confirmadas:</strong> {_value(where.get('official'))}</p>
<p><strong>Contagem:</strong> {_value(where.get('counts'))}</p>
<p><small>A ausência de fonte oficial não invalida a identificação da obra.</small></p>
{_reading_sources_table(where)}
</section>

<section>
<h2>Resumo técnico</h2>
<p>{_value(result.get('technical_summary'))}</p>
</section>

<footer>
<hr>
<small>Vídeo de referência: {html.escape(video_title)} — {html.escape(source_url)}</small>
</footer>
</body>
</html>"""

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(document, encoding="utf-8")
