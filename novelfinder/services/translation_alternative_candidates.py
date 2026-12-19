"""Alternative candidates and the optional Claude repair step for judge-rejected rows.

Two sources of better candidates reach the *same* acceptance path as every other
repair provider (the caller's ``consume``: deterministic gates, the same semantic
judge and cache, rejected-hash history):

* ``imported_alternative``: text that a JSON import / external author supplied for
  a row that already had a draft. Until now such text was dropped on the floor;
  it is now only *offered*. The old draft is never replaced without the judge's
  acceptance, and a silent judge neither accepts nor burns the candidate hash.
* ``claude_judge_guided``: when (and only when) the app allows external services,
  rows still rejected after the local steps go in batches, with neighbours and the
  judge's own reason, to the OmniRoute/Claude endpoint the translator already uses.
  In local-only mode the step is off and says so in the diagnostics.

Nothing here accepts, relaxes or bypasses anything: every function only produces
candidates and hands them to ``consume_fn``. Model, network and persistence calls
arrive as callables or are injectable, so the module is testable with fakes and
does not import ``translation``.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

ALTERNATIVE_PROVIDER = 'imported_alternative'
CLAUDE_PROVIDER = 'claude_judge_guided'
ALTERNATIVE_CHUNK = 32
CLAUDE_BATCH = 40
MAX_CONSECUTIVE_EMPTY_BATCHES = 2
NEIGHBOUR_ROWS = 2
_LANGUAGE_NAMES = {'pt': 'portugues brasileiro', 'en': 'American English'}


# ----------------------------------------------------------------- alternatives
def external_candidate_paths(output_dir: Any, legacy_paths: Iterable[Any] | None, exclude: Iterable[Any] = ()) -> list[Path]:
    """Candidate files dropped in ``<output_dir>/imports/`` that semantic mode may read.

    Semantic-v2 resumes only its own artifacts because legacy fragment ids can collide with utterance ids.
    A row of a candidate file is only used when its id AND its source text match the current segment
    (import_legacy_translation_json), and it only ever becomes a candidate for the gates and the judge, so
    files in the project's own ``imports/`` folder are safe to read. Nothing outside that folder is added.
    """
    try:
        imports_dir = Path(str(output_dir)).joinpath('imports').resolve()
    except (OSError, TypeError, ValueError):
        return []

    def key(value: Any) -> str:
        return str(Path(str(value)).resolve()).casefold()

    seen: set[str] = set()
    for item in exclude or ():
        try:
            seen.add(key(item))
        except (OSError, ValueError):
            continue
    found: list[Path] = []
    for raw in legacy_paths or ():
        if raw in (None, ''):
            continue
        try:
            path = Path(str(raw))
            resolved = path.resolve()
            if resolved.parent != imports_dir or resolved.suffix.lower() != '.json':
                continue
            if resolved.name.casefold().endswith('.checkpoint.json'):
                continue
            ident = key(path)
        except (OSError, ValueError):
            continue
        if ident in seen:
            continue
        seen.add(ident)
        found.append(path)
    return found


def register_alternative(store: dict[int, list[str]], identifier: int, text: Any, draft: Any) -> bool:
    """Remember ``text`` as an alternative for row ``identifier`` when it differs from the draft."""
    value = str(text or '').strip()
    if not value or value == str(draft or '').strip():
        return False
    bucket = store.setdefault(int(identifier), [])
    if value in bucket:
        return False
    bucket.append(value)
    return True


def run_alternative_candidates(
    *,
    pending: list[Any],
    alternatives: dict[int, list[str]],
    consume_fn: Callable[[str, dict[int, str]], set[int]],
    report: dict[str, Any],
    diagnostics: dict[str, Any],
    gate_fn: Callable[[Any, str], bool] | None = None,
    after_chunk: Callable[[], None] | None = None,
    progress: Callable[[str, float], None] | None = None,
    chunk_size: int = ALTERNATIVE_CHUNK,
) -> dict[str, int]:
    """Offer each still-rejected row's alternatives (one per row per pass) to ``consume_fn``."""
    stats = {
        'offered': 0,
        'accepted': 0,
        'rejected': 0,
        'skipped_gate': 0,
        'skipped_not_rejected': 0,
        'skipped_after_acceptance': 0,
        'gate_errors': 0,
    }
    pending_ids = {int(item.id) for item in pending}
    stats['skipped_not_rejected'] = sum(1 for identifier in alternatives if int(identifier) not in pending_ids)
    expected_candidates = sum(
        len(alternatives.get(identifier) or ()) for identifier in pending_ids
    )
    index = 0
    while True:
        targets = [
            item for item in list(pending)
            if index < len(alternatives.get(int(item.id)) or [])
        ]
        if not targets:
            break
        for start in range(0, len(targets), max(1, int(chunk_size))):
            live = {int(item.id) for item in pending}
            chunk = [item for item in targets[start:start + max(1, int(chunk_size))] if int(item.id) in live]
            candidates = {int(item.id): alternatives[int(item.id)][index] for item in chunk}
            if not candidates:
                continue
            if progress is not None:
                progress(
                    f'Candidatos alternativos: {stats["offered"]}/{expected_candidates} '
                    'processados em bloco.',
                    0.89,
                )
            gate_failed = 0
            if gate_fn is not None:
                for item in chunk:
                    try:
                        if not gate_fn(item, candidates[int(item.id)]):
                            gate_failed += 1
                    except Exception as exc:
                        # 19/12: a gate that raises has NOT approved the row; it is a
                        # gate skip (not a silent rejection) and the first error is kept.
                        gate_failed += 1
                        stats['gate_errors'] += 1
                        stats.setdefault('gate_error_first', f'{type(exc).__name__}: {str(exc)[:200]}')
            before = _accepted_ids(report)
            consume_fn(ALTERNATIVE_PROVIDER, candidates)
            accepted_now = len(_accepted_ids(report) - before)
            stats['offered'] += len(candidates)
            stats['accepted'] += accepted_now
            stats['skipped_gate'] += gate_failed
            stats['rejected'] += max(0, len(candidates) - accepted_now - gate_failed)
            if accepted_now and after_chunk is not None:
                after_chunk()
            if progress is not None:
                progress(
                    f'Candidatos alternativos: {stats["offered"]}/{expected_candidates} '
                    f'processados; {stats["accepted"]} aceitos, {stats["rejected"]} reprovados.',
                    0.89,
                )
        index += 1
    stats['skipped_after_acceptance'] = max(0, expected_candidates - stats['offered'])
    diagnostics['alternative_candidates_offered'] = stats['offered']
    diagnostics['alternative_candidates_accepted'] = stats['accepted']
    diagnostics['alternative_candidates_rejected'] = stats['rejected']
    diagnostics['alternative_candidates_skipped_gate'] = stats['skipped_gate']
    diagnostics['alternative_candidates_skipped_not_rejected'] = stats['skipped_not_rejected']
    diagnostics['alternative_candidates_skipped_after_acceptance'] = stats['skipped_after_acceptance']
    diagnostics['alternative_candidates_gate_errors'] = stats.get('gate_errors', 0)
    if stats.get('gate_error_first'):
        diagnostics['alternative_candidates_gate_error_first'] = stats['gate_error_first']
    report['alternative_candidates'] = stats
    return stats


def _accepted_ids(report: dict[str, Any]) -> set[str]:
    by_id = report.get('accepted_provider_by_id') or {}
    return {key for key, provider in by_id.items() if provider in (ALTERNATIVE_PROVIDER, CLAUDE_PROVIDER)}


# ------------------------------------------------------------------ Claude step
def claude_repair_max() -> int:
    """Rows per run (NOVELFINDER_CLAUDE_REPAIR_MAX). Paid step: off unless a positive cap is set explicitly."""
    raw = os.getenv('NOVELFINDER_CLAUDE_REPAIR_MAX')
    if raw is None or not str(raw).strip():
        return 0
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0


def build_claude_payload(
    batch: list[Any], *, segments: list[Any], drafts: dict[int, str], reasons: dict[int, str],
    best: dict[int, str],
) -> list[dict[str, Any]]:
    """One row per item: source, rejected translation, the judge's reason and neighbouring lines."""
    position = {int(item.id): index for index, item in enumerate(segments)}
    rows: list[dict[str, Any]] = []
    for item in batch:
        identifier = int(item.id)
        at = position.get(identifier)
        before: list[dict[str, str]] = []
        after: list[dict[str, str]] = []
        if at is not None:
            for other in segments[max(0, at - NEIGHBOUR_ROWS):at]:
                before.append({'source': str(other.text or ''), 'translation': str(best.get(int(other.id)) or '')})
            for other in segments[at + 1:at + 1 + NEIGHBOUR_ROWS]:
                after.append({'source': str(other.text or ''), 'translation': str(best.get(int(other.id)) or '')})
        rows.append({
            'id': identifier,
            'source': str(item.text or ''),
            'rejected_translation': str(drafts.get(identifier) or ''),
            'judge_reason': str(reasons.get(identifier) or ''),
            'previous_lines': before,
            'next_lines': after,
        })
    return rows


def claude_guided_translate(
    batch: list[Any], payload: list[dict[str, Any]], *, source_language: str, target_language: str,
    diagnostics: dict[str, Any], glossary: Iterable[str] = (), post_fn: Callable[..., Any] | None = None,
) -> dict[int, str]:
    """Ask the OmniRoute/Claude endpoint the translator already uses for corrected lines.

    Same endpoint, model and timeout variables as ``_translate_omniroute_claude_segments``.
    Any failure returns ``{}`` (the rows stay rejected and retryable)."""
    target = str(target_language or '').casefold()
    language = _LANGUAGE_NAMES.get('en' if target.startswith('en') else 'pt')
    if not batch or not str(source_language).casefold().startswith('zh') or not (target.startswith('pt') or target.startswith('en')):
        return {}
    if post_fn is None and os.environ.get('PYTEST_CURRENT_TEST'):
        # A test run must never reach a live local OmniRoute (the loopback is open and the call is billed):
        # tests of this step inject post_fn or replace this function.
        diagnostics['claude_repair_blocked_under_test'] = True
        return {}
    endpoint = str(os.getenv('NOVELFINDER_OMNIROUTE_CHAT_URL') or 'http://127.0.0.1:20128/v1/chat/completions').strip()
    model = str(os.getenv('NOVELFINDER_OMNIROUTE_TRANSLATION_MODEL') or 'claude/claude-sonnet-4-6').strip()
    system = (
        f'Retraduza do chines para {language} cada linha rejeitada por um revisor semantico, corrigindo exatamente o '
        'problema apontado em judge_reason. Fidelidade total: preserve nomes, numeros, unidades, negacoes, ordem e '
        'genero; nao resuma, invente, explique, una nem divida linhas. Use previous_lines/next_lines so como contexto. '
        'Glossario: ' + '; '.join(str(value) for value in list(glossary)[:40]) + '. '
        'Responda SOMENTE JSON {"segments":[{"id":1,"text":"..."}]}, um item por id recebido.'
    )
    body = {
        'model': model,
        'messages': [
            {'role': 'system', 'content': system},
            {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)},
        ],
        'temperature': 0.0,
        'max_tokens': max(600, min(4000, 200 + sum(len(str(row.get('source') or '')) for row in payload) * 8)),
        'stream': False,
    }
    try:
        if post_fn is None:
            import requests
            post_fn = requests.post
        response = post_fn(endpoint, json=body, timeout=float(os.getenv('NOVELFINDER_OMNIROUTE_TRANSLATION_TIMEOUT', '60')))
        if response.status_code >= 400:
            raise RuntimeError(f'HTTP {response.status_code}')
        choices = response.json().get('choices') or []
        content = str(((choices[0].get('message') or {}).get('content') if choices else '') or '')
        content = re.sub(r'^```(?:json)?\s*|\s*```$', '', content.strip(), flags=re.I | re.S).strip()
        parsed = json.loads(content)
        values = parsed.get('segments') if isinstance(parsed, dict) else None
        wanted = {int(item.id) for item in batch}
        output: dict[int, str] = {}
        for value in values or []:
            if not isinstance(value, dict):
                continue
            raw_identifier = value.get('id')
            if raw_identifier is None:
                continue
            try:
                identifier = int(raw_identifier)
            except (TypeError, ValueError):
                continue
            text = str(value.get('text') or value.get('translation') or '').strip()
            if identifier in wanted and text:
                output[identifier] = text
        diagnostics['claude_repair_batches'] = int(diagnostics.get('claude_repair_batches') or 0) + 1
        return output
    except Exception as exc:
        diagnostics['claude_repair_errors'] = int(diagnostics.get('claude_repair_errors') or 0) + 1
        diagnostics['claude_repair_last_error'] = f'{type(exc).__name__}: {exc}'[:300]
        return {}


def run_claude_repair(
    *,
    pending: list[Any],
    eligible_ids: set[int],
    allow_external_services: bool,
    source_language: str,
    target_language: str,
    claude_fn: Callable[[list[Any]], dict[int, str]],
    consume_fn: Callable[[str, dict[int, str]], set[int]],
    report: dict[str, Any],
    diagnostics: dict[str, Any],
    max_rows: int | None = None,
    batch_size: int = CLAUDE_BATCH,
    after_chunk: Callable[[], None] | None = None,
    progress: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """Send rows still rejected after the local steps to Claude, candidates back through ``consume_fn``."""
    stats: dict[str, Any] = {
        'status': 'not_needed', 'attempted': 0, 'accepted': 0, 'rejected': 0,
        'unavailable': 0, 'skipped_budget': 0,
    }
    targets = [item for item in pending if int(item.id) in eligible_ids]
    zh_to_supported = (
        str(source_language).casefold().startswith('zh')
        and str(target_language).casefold()[:2] in {'pt', 'en'}
    )
    if not targets:
        pass
    elif not allow_external_services:
        stats['status'] = 'skipped_local_only'
        diagnostics['claude_repair_skipped_local_only'] = len(targets)
    elif not zh_to_supported:
        stats['status'] = 'unsupported_language_pair'
    elif max_rows is not None and max_rows <= 0:
        stats['status'] = 'disabled'
    else:
        stats['status'] = 'ran'
        if max_rows is not None:
            stats['skipped_budget'] = max(0, len(targets) - max_rows)
            targets = targets[:max_rows]
        empty = 0
        done = 0
        step = max(1, int(batch_size))
        for start in range(0, len(targets), step):
            live = {int(item.id) for item in pending}
            batch = [item for item in targets[start:start + step] if int(item.id) in live]
            if not batch:
                continue
            if progress is not None:
                progress(f'Reparo Claude: {done}/{len(targets)} trechos...', 0.95)
            try:
                produced = claude_fn(batch) or {}
            except Exception as exc:
                diagnostics['claude_repair_last_error'] = f'{type(exc).__name__}: {exc}'[:300]
                produced = {}
            candidates = {
                int(item.id): str(produced.get(int(item.id)) or '').strip()
                for item in batch if str(produced.get(int(item.id)) or '').strip()
            }
            done += len(batch)
            stats['unavailable'] += len(batch) - len(candidates)
            if not candidates:
                empty += 1
                if empty >= MAX_CONSECUTIVE_EMPTY_BATCHES:
                    stats['unavailable'] += len(targets) - done
                    stats['status'] = 'endpoint_unavailable'
                    break
                continue
            empty = 0
            before = _accepted_ids(report)
            consume_fn(CLAUDE_PROVIDER, candidates)
            accepted_now = len(_accepted_ids(report) - before)
            stats['attempted'] += len(candidates)
            stats['accepted'] += accepted_now
            stats['rejected'] += len(candidates) - accepted_now
            if accepted_now and after_chunk is not None:
                after_chunk()
    diagnostics['claude_repair_attempted'] = stats['attempted']
    diagnostics['claude_repair_accepted'] = stats['accepted']
    diagnostics['claude_repair_rejected'] = stats['rejected']
    diagnostics['claude_repair_unavailable'] = stats['unavailable']
    report['claude_repair'] = stats
    return stats
