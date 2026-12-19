"""Hash-bound AI-assisted editorial feedback for Novel chapter candidates.

The review is advisory only: it never accepts, edits, or publishes a manuscript.
"""
from __future__ import annotations

import json
import re
from typing import Any
import uuid

from novelfinder.services import novel_authoring as authoring

_DIMENSIONS = {
    "canon_outline": "Aderencia ao canon e ao esboco",
    "causality": "Coerencia causal",
    "character": "Consistencia e agencia dos personagens",
    "pacing_scene": "Ritmo e especificidade das cenas",
    "prose": "Naturalidade, clareza e originalidade da prosa",
}
_MAX_REVIEW_CONTEXT_BYTES = 48_000
_MAX_EDITORIAL_REVIEWS = 100
_UNSUPPORTED_NUMERIC_FACT = re.compile(
    r"(?<!\w)(?:"
    r"\d{1,2}\s*(?:h|:)\s*\d{2}"
    r"|\d{1,2}\s+de\s+(?:janeiro|fevereiro|março|marco|abril|maio|junho|julho|"
    r"agosto|setembro|outubro|novembro|dezembro)"
    r"|\d+(?:[.,]\d+)?\s*(?:segundos?|minutos?|horas?|dias?|semanas?|mes(?:es)?|m[eê]s|"
    r"anos?|metros?|cent[ií]metros?|quil[oô]metros?))"
    r"(?!\w)",
    re.IGNORECASE,
)
_SCHEMA = {
    "type": "object",
    "required": ["scores", "evidence", "priority_actions", "summary"],
    "properties": {
        "scores": {
            "type": "object",
            "required": list(_DIMENSIONS),
            "additionalProperties": False,
            "properties": {
                name: {"type": "integer", "minimum": 1, "maximum": 10}
                for name in _DIMENSIONS
            },
        },
        "evidence": {
            "type": "array", "minItems": len(_DIMENSIONS), "maxItems": len(_DIMENSIONS),
            "items": {
                "type": "object", "required": ["dimension", "quote_index", "assessment"],
                "properties": {
                    "dimension": {"type": "string", "enum": list(_DIMENSIONS)},
                    "quote_index": {"type": "integer", "minimum": 0},
                    "assessment": {"type": "string", "maxLength": 400},
                },
            },
        },
        "priority_actions": {
            "type": "array", "maxItems": 3, "items": {"type": "string", "maxLength": 200},
        },
        "summary": {"type": "string", "maxLength": 700},
    },
}


def _quote_options(chapter_text: str) -> list[str]:
    """Build exact, bounded excerpts for the model to cite by index."""
    text = str(chapter_text or "")
    options: list[str] = []
    for segment in re.findall(r"[^.!?…。！？]+(?:[.!?…。！？]+|$)", text):
        quote = segment.strip()
        if 8 <= len(quote) <= 400 and quote not in options:
            options.append(quote)
    if len(options) < len(_DIMENSIONS):
        width = min(220, max(8, len(text) // len(_DIMENSIONS)))
        max_start = max(0, len(text) - width)
        for position in range(len(_DIMENSIONS)):
            start = round(max_start * position / max(1, len(_DIMENSIONS) - 1))
            while start < len(text) and text[start].isspace():
                start += 1
            end = min(len(text), start + width)
            if end < len(text) and not text[end].isspace():
                boundary = text.rfind(" ", start + 1, end)
                if boundary > start:
                    end = boundary
            quote = text[start:end].strip()
            if 8 <= len(quote) <= 400 and quote not in options:
                options.append(quote)
    return options[:20]


_LEXICAL_CRITIQUE = re.compile(
    r"\b(?:lexic|ortograf|gram[aá]tic|concord[aâ]n|reg[eê]nci|flex[aã]o|"
    r"forma\s+verbal|grafia|verbo|palavra|termo|voc[aá]bulo|"
    r"acentua[cç][aã]o|conjuga[cç][aã]o|pronome|preposi[cç][aã]o)\w*\b",
    re.IGNORECASE,
)
_QUOTED_FRAGMENT = re.compile(
    r"“([^”]{1,100})”|‘([^’]{1,100})’|«([^»]{1,100})»|"
    r'"([^"\n]{1,100})"|\'([^\'\n]{1,100})\''
)


def _normalized_fragment(value: str) -> str:
    return " ".join(str(value or "").casefold().split())


def _validate_lexical_anchor(assessment: str, quote: str, chapter_text: str) -> None:
    """Require any criticized source form to appear in its selected literal quote."""
    if not _LEXICAL_CRITIQUE.search(assessment):
        return
    fragments = [
        next(group for group in match.groups() if group is not None).strip()
        for match in _QUOTED_FRAGMENT.finditer(assessment)
    ]
    normalized_chapter = _normalized_fragment(chapter_text)
    source_fragments = [
        fragment for fragment in fragments
        if fragment and _normalized_fragment(fragment) in normalized_chapter
    ]
    normalized_quote = _normalized_fragment(quote)
    if not source_fragments or any(
        _normalized_fragment(fragment) not in normalized_quote for fragment in source_fragments
    ):
        raise ValueError(
            "A critica lexical nao esta ancorada na citacao escolhida; a avaliacao nao e confiavel."
        )


def _validate_review(result: Any, chapter_text: str) -> dict[str, Any]:
    if not isinstance(result, dict):
        raise ValueError("A avaliacao editorial nao retornou um objeto.")
    scores = result.get("scores")
    if not isinstance(scores, dict) or set(scores) != set(_DIMENSIONS):
        raise ValueError("A avaliacao precisa pontuar todas as dimensoes editoriais.")
    if any(type(scores[key]) is not int or not 1 <= scores[key] <= 10 for key in _DIMENSIONS):
        raise ValueError("As notas editoriais devem ser inteiros entre 1 e 10.")
    evidence = result.get("evidence")
    if not isinstance(evidence, list) or len(evidence) != len(_DIMENSIONS):
        raise ValueError("A avaliacao precisa incluir evidencias para as dimensoes.")
    seen: set[str] = set()
    normalized_evidence = []
    for item in evidence:
        if not isinstance(item, dict) or item.get("dimension") not in _DIMENSIONS:
            raise ValueError("A avaliacao contem uma dimensao de evidencia invalida.")
        quote = str(item.get("quote") or "")
        assessment = str(item.get("assessment") or "").strip()
        if not 8 <= len(quote) <= 400 or quote not in chapter_text:
            raise ValueError("Uma citacao da avaliacao nao corresponde literalmente ao capitulo.")
        if not assessment or len(assessment) > 400:
            raise ValueError("Uma explicacao editorial esta vazia ou excede o limite.")
        _validate_lexical_anchor(assessment, quote, chapter_text)
        seen.add(item["dimension"])
        normalized_evidence.append({
            "dimension": item["dimension"], "quote": quote, "assessment": assessment,
        })
    if seen != set(_DIMENSIONS):
        raise ValueError("A avaliacao precisa citar o capitulo em cada dimensao.")
    actions = result.get("priority_actions")
    if not isinstance(actions, list) or len(actions) > 3:
        raise ValueError("A lista de revisoes prioritarias e invalida.")
    actions = [str(item or "").strip() for item in actions]
    if any(not item or len(item) > 200 for item in actions):
        raise ValueError("Uma revisao sugerida esta vazia ou excede o limite.")
    summary = str(result.get("summary") or "").strip()
    if not summary or len(summary) > 700:
        raise ValueError("O resumo editorial esta vazio ou excede o limite.")
    return {
        "scores": {key: scores[key] for key in _DIMENSIONS},
        "evidence": normalized_evidence,
        "priority_actions": actions,
        "summary": summary,
    }


def _unsupported_numeric_facts(value: str, source: str) -> list[str]:
    """Find precise date/time/duration claims absent from the supplied source."""
    normalized_source = " ".join(str(source or "").casefold().split())
    return [
        match.group(0) for match in _UNSUPPORTED_NUMERIC_FACT.finditer(str(value or ""))
        if " ".join(match.group(0).casefold().split()) not in normalized_source
    ]


def review_candidate(data_dir: str, project_id: str, candidate_id: str) -> dict[str, Any]:
    """Assess a pending chapter candidate and persist feedback tied to its exact hash."""
    project = authoring.read_project(data_dir, project_id)
    authoring._ensure_unintegrated(project)
    candidate = authoring.read_candidate(data_dir, project_id, candidate_id)
    if candidate.get("kind") != "chapter":
        raise ValueError("A avaliacao editorial automatica esta disponivel para candidatos de capitulo.")
    if candidate.get("status") != "pending_review":
        raise ValueError("Somente um candidato pendente pode receber avaliacao.")
    _, current_manifest = authoring._load(data_dir, project_id)
    summary = next((row for row in current_manifest.get("candidates", [])
                    if isinstance(row, dict) and row.get("candidate_id") == candidate_id), None)
    if (summary is None or summary.get("status") != "pending_review"
            or summary.get("candidate_sha256") != candidate.get("candidate_sha256")):
        raise ValueError("O candidato mudou antes da avaliacao; nenhuma chamada foi iniciada.")
    reviews = summary.get("editorial_reviews") or []
    if not isinstance(reviews, list):
        raise ValueError("Historico de avaliacoes editoriais invalido; nenhuma avaliacao foi gravada.")
    if len(reviews) >= _MAX_EDITORIAL_REVIEWS:
        raise ValueError("Limite de 100 avaliacoes editoriais neste candidato; nenhuma nova avaliacao foi gravada.")
    chapter_text = str((candidate.get("output") or {}).get("text") or "")
    if not chapter_text:
        raise ValueError("O candidato nao contem texto para avaliar.")
    quote_options = _quote_options(chapter_text)
    if len(quote_options) < len(_DIMENSIONS):
        raise ValueError("O capitulo nao contem trechos suficientes para uma avaliacao editorial verificavel.")
    context = {
        "language": project.get("source_language"),
        "genre": project.get("genre"),
        "audience": project.get("audience"),
        "canon_and_outline": candidate.get("generation_context") or "",
        "chapter_title": (candidate.get("output") or {}).get("title") or "",
        "chapter_text": chapter_text,
        "quote_options": quote_options,
    }
    user = json.dumps(context, ensure_ascii=False, separators=(",", ":"))
    if len(user.encode("utf-8")) > _MAX_REVIEW_CONTEXT_BYTES:
        raise ValueError("O capitulo e o contexto excedem 48 KB; reduza o contexto antes da avaliacao.")

    system = (
        "Voce e um editor de ficcao fazendo uma leitura critica consultiva. Avalie somente o texto e o "
        "canon/esboco fornecidos. Nao trate como canon fatos que so aparecem no capitulo: compare cada "
        "evento e regra com o canon/esboco, e marque acontecimentos novos sem apoio, omissoes e contradicoes. "
        "Para aderencia ao esboco, 9-10 exigem todos os acontecimentos na ordem e nenhuma adicao material "
        "sem apoio; omissao, contradicao ou fato inventado reduzem a nota. Para prosa, 9-10 exigem linguagem "
        "natural, clara e sem erros verificaveis. Use 7-8 para texto bom que ainda precisa de ajustes concretos; "
        "Cada assessment deve justificar a nota da dimensao. Para notas ate 7, nomeie uma falha concreta demonstrada pela citacao; "
        "sem falha verificavel, reavalie a nota. Nao use 9-10 pela mera ausencia de erro: sustente excepcionalidade observavel. "
        "Mantenha score, assessment e priority_actions coerentes entre si; se discordarem, corrija a avaliacao antes de responder. "
        "reserve 9-10 para qualidade excepcional sustentada por evidencia. Para cada dimensao, escolha o "
        "quote_index de um trecho literal da lista quote_options; os indices comecam em zero. Nao escreva nem "
        "parafraseie citacoes. Diferencie falha verificavel de preferencia estilistica. Se apontar erro de palavra, grafia, flexao, concordancia ou forma verbal, cite a forma exata do capitulo dentro da evidencia daquela dimensao; so critique a forma se ela aparecer na citacao escolhida, e remova a critica quando nao houver essa ancora. Antes de apontar omissao, "
        "Leia o capitulo inteiro antes de indicar uma omissao: quote_options sao trechos para citar, nao a unica fonte de busca. Procure no texto completo a acao ou sinonimo; se ela aparecer em qualquer parte, nao recomende inclui-la novamente. "
        "confronte cada item com o esboco literal; nao exija eventos que o esboco nao pediu. Nao chame de fato "
        "inventado algo explicitamente descrito no esboco ou no canon. Evite inferir contradicoes a partir de "
        "metaforas que podem coexistir. Cada acao prioritaria deve apontar uma falha concreta demonstrada pelo "
        "trecho citado; nao liste observacoes redundantes. Nunca invente ou proponha datas, horarios, duracoes, "
        "quantidades, nomes, relacoes ou acontecimentos ausentes do texto e do canon. Cada afirmacao factual "
        "em uma acao deve estar apoiada por evidencia literal do capitulo e ser conferida contra o canon; se "
        "nao houver suporte, remova a acao. Nao preencha lacunas com fatos fabricados. "
        "Devolva exatamente cinco evidencias, uma por dimensao, com assessment de no maximo 200 caracteres. "
        "Devolva no maximo tres priority_actions, cada uma com ate 160 caracteres, e summary com ate 300 caracteres. "
        "Mantenha o JSON curto: sem introducao, sem markdown e sem campos extras. "
        "Nao reescreva o capitulo, nao aprove nem publique o manuscrito e nao "
        "afirme que esta pronto para publicacao."
    )
    client = authoring._writing_client()
    try:
        result = client.chat_json(
            system=system, user=user, schema=_SCHEMA,
            schema_name="novel_chapter_editorial_review_v2",
            max_tokens=1800, temperature=0.15,
        )
    except (ValueError, RuntimeError) as exc:
        error = str(exc).casefold()
        recoverable_json_error = (
            "json recuperavel" in error or "json recuperável" in error
            or "ollama_invalid_json:" in error or "openrouter_invalid_json:" in error
        )
        if not recoverable_json_error:
            raise
        retry_system = (
            system
            + "\n\nA tentativa anterior nao produziu JSON valido. Gere novamente agora: "
            "responda somente com um objeto JSON completo, curto e fechado, seguindo o schema. "
            "Use exatamente cinco evidencias, no maximo tres acoes e um resumo curto; nao acrescente texto externo."
        )
        result = client.chat_json(
            system=retry_system, user=user, schema=_SCHEMA,
            schema_name="novel_chapter_editorial_review_v2",
            max_tokens=1800, temperature=0.0,
        )
    metadata = result.get("_openrouter") if isinstance(result.get("_openrouter"), dict) else {}
    raw_evidence = result.get("evidence") if isinstance(result, dict) else None
    if not isinstance(raw_evidence, list):
        raise ValueError("A avaliacao precisa escolher trechos literais da lista de evidencia.")
    evidence = []
    for item in raw_evidence:
        if not isinstance(item, dict):
            evidence.append(item)
            continue
        quote_index = item.get("quote_index")
        if type(quote_index) is not int or not 0 <= quote_index < len(quote_options):
            raise ValueError("Uma referencia a trecho possui indice fora da lista literal do capitulo.")
        evidence.append({
            "dimension": item.get("dimension"),
            "quote": quote_options[quote_index],
            "assessment": item.get("assessment"),
        })
    normalized_result = dict(result)
    normalized_result["evidence"] = evidence
    validated = _validate_review(normalized_result, chapter_text)
    reference_source = chapter_text + "\n" + str(candidate.get("generation_context") or "")
    removed_numeric_facts: set[str] = set()
    supported_actions = []
    for action in validated["priority_actions"]:
        unsupported = _unsupported_numeric_facts(action, reference_source)
        if unsupported:
            removed_numeric_facts.update(" ".join(item.casefold().split()) for item in unsupported)
        else:
            supported_actions.append(action)
    validated["priority_actions"] = supported_actions
    unsupported_summary = _unsupported_numeric_facts(validated["summary"], reference_source)
    if unsupported_summary:
        removed_numeric_facts.update(" ".join(item.casefold().split()) for item in unsupported_summary)
        validated["summary"] = (
            "A revisao automatica incluiu dados numericos sem apoio no capitulo ou no esboco; "
            "esses detalhes foram removidos. Confira as evidencias literais e revise o candidato."
        )
    scores = dict(validated["scores"])
    coverage_warning_indices: set[int] = set()
    order_warning_indices: set[int] = set()
    prose_warning_codes: set[str] = set()
    paragraph_warning: dict[str, int] | None = None
    unplanned_names: list[str] = []
    unplanned_numeric_details: list[str] = []
    raw_quality_issues = candidate.get("quality_issues")
    if isinstance(raw_quality_issues, list):
        for issue in raw_quality_issues:
            if not isinstance(issue, str):
                continue
            if issue.startswith("possible_unplanned_names:"):
                unplanned_names.extend(
                    name.strip() for name in issue.partition(":")[2].split(",") if name.strip()
                )
            elif issue.startswith("possible_unplanned_numeric_details:"):
                unplanned_numeric_details.extend(
                    item.strip() for item in issue.partition(":")[2].split(",") if item.strip()
                )
            elif issue.startswith("possible_chapter_prose:"):
                prose_code = issue.partition(":")[2].strip()
                if prose_code in {"possible_repeated_sentences", "possible_editorial_meta_commentary"}:
                    prose_warning_codes.add(prose_code)
    raw_warnings = candidate.get("quality_warnings")
    if isinstance(raw_warnings, list):
        for warning in raw_warnings:
            if not isinstance(warning, dict):
                continue
            code = warning.get("code")
            if code == "possible_outline_beat_omitted":
                try:
                    coverage = float(warning.get("coverage"))
                except (TypeError, ValueError, OverflowError):
                    continue
                if not 0.0 <= coverage < authoring.OUTLINE_BEAT_WARNING_THRESHOLD:
                    continue
                beat_index = warning.get("beat_index")
                if type(beat_index) is int and beat_index >= 1:
                    coverage_warning_indices.add(beat_index)
            elif code == "possible_outline_beats_not_separated":
                expected = warning.get("expected_paragraphs")
                observed = warning.get("observed_paragraphs")
                if type(expected) is int and type(observed) is int and expected > observed:
                    paragraph_warning = {"expected_paragraphs": expected, "observed_paragraphs": observed}
            elif code == "possible_outline_beats_out_of_order":
                indices = warning.get("beat_indices")
                if (isinstance(indices, list) and len(indices) == 2
                        and all(type(index) is int and index >= 1 for index in indices)
                        and indices[1] == indices[0] + 1):
                    order_warning_indices.update(indices)
            elif code in {"possible_repeated_sentences", "possible_editorial_meta_commentary"}:
                prose_warning_codes.add(str(code))
    score_adjustments: list[dict[str, Any]] = []
    original_outline_score = scores.get("canon_outline", 0)
    if original_outline_score > 8:
        if unplanned_numeric_details:
            score_adjustments.append({
                "dimension": "canon_outline",
                "original_score": original_outline_score,
                "adjusted_score": 8,
                "reason_code": "possible_unplanned_numeric_details",
                "values": sorted(set(unplanned_numeric_details))[:12],
            })
        if unplanned_names:
            score_adjustments.append({
                "dimension": "canon_outline",
                "original_score": original_outline_score,
                "adjusted_score": 8,
                "reason_code": "possible_unplanned_names",
                "names": sorted(set(unplanned_names))[:20],
            })
        if coverage_warning_indices:
            score_adjustments.append({
                "dimension": "canon_outline",
                "original_score": original_outline_score,
                "adjusted_score": 8,
                "reason_code": "possible_outline_beat_omitted",
                "beat_indices": sorted(coverage_warning_indices),
            })
        if order_warning_indices:
            score_adjustments.append({
                "dimension": "canon_outline",
                "original_score": original_outline_score,
                "adjusted_score": 8,
                "reason_code": "possible_outline_beats_out_of_order",
                "beat_indices": sorted(order_warning_indices),
            })
        if score_adjustments:
            scores["canon_outline"] = 8
    if paragraph_warning and scores.get("pacing_scene", 0) > 8:
        score_adjustments.append({
            "dimension": "pacing_scene",
            "original_score": scores["pacing_scene"],
            "adjusted_score": 8,
            "reason_code": "possible_outline_beats_not_separated",
            **paragraph_warning,
        })
        scores["pacing_scene"] = 8
    priority_actions = list(validated["priority_actions"])
    summary_text = validated["summary"]
    if score_adjustments:
        if any(item.get("reason_code") == "possible_unplanned_numeric_details" for item in score_adjustments):
            priority_actions = [
                "Revise os valores numericos sem apoio no esboco antes de decidir sobre o candidato.",
                *priority_actions,
            ][:8]
            summary_text = (
                "Uma checagem determinística encontrou números no capítulo sem apoio no cânone ou no esboço; "
                "revise esses valores antes de decidir. " + summary_text
            )
        elif any(item.get("reason_code") == "possible_unplanned_names" for item in score_adjustments):
            priority_actions = [
                "Revise os nomes fora do contexto sinalizados antes de decidir sobre o candidato.",
                *priority_actions,
            ][:8]
            summary_text = (
                "Uma checagem determinística sinalizou nome fora do contexto canônico; "
                "revise o texto antes de decidir. " + summary_text
            )
        elif any(item.get("reason_code") == "possible_outline_beats_not_separated" for item in score_adjustments):
            priority_actions = [
                "Separe os acontecimentos do esboço em parágrafos distintos antes de decidir sobre o candidato.",
                *priority_actions,
            ][:8]
            summary_text = (
                "Uma checagem determinística sinalizou que acontecimentos do esboço foram condensados em "
                "poucos parágrafos; consulte os avisos e revise o texto antes de decidir. " + summary_text
            )
        else:
            priority_actions = [
                "Revise os acontecimentos do esboço sinalizados antes de decidir sobre o candidato.",
                *priority_actions,
            ][:8]
            summary_text = (
                "Uma checagem determinística sinalizou possível omissão ou inversão na sequência do esboço; "
                "consulte os avisos e revise o texto antes de decidir. " + summary_text
            )
    if prose_warning_codes:
        if scores.get("prose", 0) > 8:
            original_prose_score = scores["prose"]
            scores["prose"] = 8
            score_adjustments.extend({
                "dimension": "prose",
                "original_score": original_prose_score,
                "adjusted_score": 8,
                "reason_code": code,
            } for code in sorted(prose_warning_codes))
        prose_actions = []
        if "possible_repeated_sentences" in prose_warning_codes:
            prose_actions.append(
                "Remova ou justifique as frases repetidas literalmente antes de decidir sobre o candidato."
            )
        if "possible_editorial_meta_commentary" in prose_warning_codes:
            prose_actions.append(
                "Reescreva comentários sobre o cânone ou o esboço como prosa ficcional direta."
            )
        priority_actions = [*prose_actions, *priority_actions][:8]
        summary_text = (
            "Uma checagem determinística sinalizou possível repetição ou comentário metanarrativo; "
            "revise a prosa antes de decidir. " + summary_text
        )
    assessment = {
        "schema": 1,
        "project_id": project_id,
        "candidate_id": candidate_id,
        "candidate_revision": int(candidate.get("candidate_revision") or 1),
        "candidate_sha256": str(candidate.get("candidate_sha256") or ""),
        "scores": scores,
        "average": round(sum(scores.values()) / len(scores), 2),
        "score_adjustments": score_adjustments,
        "unsupported_numeric_facts_removed": len(removed_numeric_facts),
        "evidence": validated["evidence"],
        "priority_actions": priority_actions,
        "summary": summary_text,
        "reviewer_provider": str(metadata.get("provider") or "")[:120],
        "reviewer_model": str(metadata.get("model") or "")[:120],
        "independent_editorial_certification": False,
        "created_at": authoring._now(),
    }
    project_path = authoring._project_path(data_dir, project_id)
    with authoring._lock(project_path):
        project_path, manifest = authoring._load(data_dir, project_id)
        authoring._ensure_unintegrated(manifest)
        rows = list(manifest.get("candidates") or [])
        row = next((item for item in rows if isinstance(item, dict)
                    and item.get("candidate_id") == candidate_id), None)
        if row is None or row.get("status") != "pending_review":
            raise ValueError("O candidato mudou de estado durante a avaliacao.")
        if row.get("candidate_sha256") != assessment["candidate_sha256"]:
            raise ValueError("O candidato mudou durante a avaliacao; gere uma nova leitura editorial.")
        stored_history = row.get("editorial_reviews") or []
        if not isinstance(stored_history, list):
            raise ValueError("Historico de avaliacoes editoriais invalido; nenhuma avaliacao foi gravada.")
        if len(stored_history) >= _MAX_EDITORIAL_REVIEWS:
            raise ValueError("Limite de 100 avaliacoes editoriais neste candidato; nenhuma nova avaliacao foi gravada.")
        review_id = uuid.uuid4().hex
        review_path = f"history/editorial_review_{candidate_id}_r{assessment['candidate_revision']}_{review_id}.json"
        review_dir = authoring._managed_directory(project_path, "history", create=True)
        filename = review_path.split("/", 1)[1]
        destination = review_dir / filename
        if destination.is_symlink() or destination.exists():
            raise ValueError("O arquivo de avaliacao ja existe ou nao e seguro; o historico foi preservado.")
        assessment["review_id"] = review_id
        assessment["relative_path"] = review_path
        assessment["review_sha256"] = authoring._fingerprint(assessment)
        authoring.atomic_write_json(destination, assessment)
        history = list(row.get("editorial_reviews") or [])
        history.append({
            "review_id": review_id,
            "candidate_revision": assessment["candidate_revision"],
            "candidate_sha256": assessment["candidate_sha256"],
            "relative_path": review_path,
            "review_sha256": assessment["review_sha256"],
            "average": assessment["average"],
            "created_at": assessment["created_at"],
        })
        row["editorial_reviews"] = history
        manifest["candidates"] = rows
        manifest["revision"] = int(manifest.get("revision") or 1) + 1
        manifest["updated_at"] = authoring._now()
        authoring.atomic_write_json(project_path / "manifest.json", manifest)
    return assessment


def read_review(data_dir: str, project_id: str, candidate_id: str, review_id: str) -> dict[str, Any]:
    """Read an immutable review and verify the stored digest."""
    if not authoring._PROJECT_ID.fullmatch(str(candidate_id or "")) or not authoring._PROJECT_ID.fullmatch(str(review_id or "")):
        raise ValueError("Identificador de avaliacao invalido.")
    project = authoring._project_path(data_dir, project_id)
    _, manifest = authoring._load(data_dir, project_id)
    row = next((item for item in manifest.get("candidates", [])
                if isinstance(item, dict) and item.get("candidate_id") == candidate_id), None)
    review_row = next((item for item in (row or {}).get("editorial_reviews", [])
                       if isinstance(item, dict) and item.get("review_id") == review_id), None)
    if review_row is None:
        raise ValueError("Avaliacao editorial nao encontrada.")
    path = authoring._safe_file(project, str(review_row.get("relative_path") or ""))
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Arquivo de avaliacao editorial invalido.") from exc
    if not isinstance(payload, dict):
        raise ValueError("Arquivo de avaliacao editorial invalido.")
    expected = str(payload.get("review_sha256") or "")
    unsigned = {key: value for key, value in payload.items() if key != "review_sha256"}
    if expected != review_row.get("review_sha256") or authoring._fingerprint(unsigned) != expected:
        raise ValueError("A avaliacao editorial foi alterada; hash nao confere.")
    current_candidate = authoring.read_candidate(data_dir, project_id, candidate_id)
    if current_candidate.get("candidate_sha256") == payload.get("candidate_sha256"):
        chapter_text = str((current_candidate.get("output") or {}).get("text") or "")
    else:
        stored_evidence = payload.get("evidence")
        if not isinstance(stored_evidence, list):
            raise ValueError("A avaliacao editorial armazenada nao possui evidencias verificaveis.")
        chapter_text = "\\n".join(
            str(item.get("quote") or "")
            for item in stored_evidence if isinstance(item, dict)
        )
    stored_validation = dict(payload)
    stored_validation["priority_actions"] = []
    stored_validation["summary"] = "Validacao estrutural das evidencias."
    try:
        _validate_review(stored_validation, chapter_text)
    except ValueError as exc:
        raise ValueError(
            "A avaliacao editorial armazenada nao passou pela verificacao de evidencias: "
            + str(exc)
        ) from exc
    return payload


def latest_review(data_dir: str, project_id: str, candidate_id: str) -> dict[str, Any] | None:
    """Return only a review for the candidate's currently visible revision."""
    candidate = authoring.read_candidate(data_dir, project_id, candidate_id)
    row = next((item for item in authoring.list_candidates(data_dir, project_id)
                if item.get("candidate_id") == candidate_id), None)
    reviews = (row or {}).get("editorial_reviews") or []
    current = [item for item in reviews if isinstance(item, dict)
               and item.get("candidate_sha256") == candidate.get("candidate_sha256")]
    if not current:
        return None
    latest = current[-1]
    return read_review(data_dir, project_id, candidate_id, str(latest["review_id"]))
