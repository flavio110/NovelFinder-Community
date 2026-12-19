"""Translate an ASR fragment together with its contiguous neighbour (2026-11-21).

ASR often cuts one sentence into two cues with no gap between them
("那年你在我妈" | "生日宴上丢下我"). The first piece is too short for any faithful
Portuguese translation to fit the reading-speed limit of its own cue, so the
row stays blocked forever although the sentence as a whole fits easily.

This stage translates the pair as one unit and splits the result at a word
boundary between the two cues. Nothing is relaxed:

* each part is validated, on its own cue and duration, by the caller's
  ``gate_fn`` (the same deterministic gates as every other repair provider);
* a pair is accepted only when both parts pass; otherwise nothing changes;
* the neighbour's current text is replaced only together with the blocked row.

Pure helpers: the model and the gates arrive as callables, so the stage is
testable with fakes and does not import ``translation``.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

PROVIDER = 'fragment_pair_ollama'
MAX_GAP_SECONDS = 0.25
MAX_PAIRS_PER_RUN = 80
MAX_SPLITS_TRIED = 8
MAX_SINGLE_RETRIES_PER_RUN = 8
_CLAUSE_END = re.compile(r'[,;:.!?…]$')


def _length(text: str) -> int:
    return len(re.sub(r'\s+', '', str(text or '')))


def _duration(item: Any) -> float:
    try:
        return max(0.25, float(item.end) - float(item.start))
    except (TypeError, ValueError):
        return 0.25


def contiguous_partners(item: Any, ordered: list[Any], index_by_id: dict[int, int]) -> list[tuple[Any, Any]]:
    """(first, second) pairs with the previous/next cue when they touch or overlap."""
    position = index_by_id.get(int(item.id))
    if position is None:
        return []
    pairs: list[tuple[Any, Any]] = []
    for other_position, first_is_item in ((position - 1, False), (position + 1, True)):
        if not 0 <= other_position < len(ordered):
            continue
        other = ordered[other_position]
        if str(getattr(other, 'acceptance_status', '') or '') == 'excluded':
            continue
        first, second = (item, other) if first_is_item else (other, item)
        try:
            gap = float(second.start) - float(first.end)
        except (TypeError, ValueError):
            continue
        if gap <= MAX_GAP_SECONDS:
            pairs.append((first, second))
    return pairs


def candidate_splits(text: str, first_duration: float, second_duration: float) -> list[tuple[str, str]]:
    """Word-boundary splits, best first: lowest peak reading speed, clause ends preferred."""
    words = str(text or '').split()
    scored: list[tuple[float, bool, tuple[str, str]]] = []
    for cut in range(1, len(words)):
        first, second = ' '.join(words[:cut]), ' '.join(words[cut:])
        peak = max(_length(first) / first_duration, _length(second) / second_duration)
        scored.append((peak, bool(_CLAUSE_END.search(words[cut - 1])), (first, second)))
    if not scored:
        return []
    best = min(row[0] for row in scored)

    def rank(row: tuple[float, bool, tuple[str, str]]) -> tuple[int, float]:
        near_best = row[0] <= best * 1.15
        return (0 if near_best and row[1] else 1 if near_best else 2, row[0])

    return [row[2] for row in sorted(scored, key=rank)[:MAX_SPLITS_TRIED]]


def run_fragment_pairs(
    *,
    pending: list[Any],
    segments: Iterable[Any],
    drafts: dict[int, str],
    accepted: dict[int, str],
    report: dict[str, Any],
    diagnostics: dict[str, Any],
    make_unit: Callable[[Any, Any], Any],
    translate_fn: Callable[[Any, Any, Any], str],
    translate_batch_fn: Callable[[list[tuple[Any, Any, Any]]], dict[tuple[int, int], str]] | None = None,
    batch_size: int = 4,
    gate_fn: Callable[[Any, str, dict[int, str]], tuple[bool, list[str]]],
    progress: Callable[[str, float], None] | None = None,
    after_pair_accepted: Callable[[], None] | None = None,
    max_pairs: int = MAX_PAIRS_PER_RUN,
) -> dict[str, Any]:
    """Try each pending row with a contiguous neighbour; accept a pair only if both parts pass."""
    ordered = sorted(list(segments), key=lambda row: (float(getattr(row, 'start', 0) or 0), int(row.id)))
    index_by_id = {int(row.id): position for position, row in enumerate(ordered)}
    stats: dict[str, Any] = {
        'status': 'not_needed', 'pairs_tried': 0, 'pairs_accepted': 0,
        'rows_accepted': [], 'no_model_output': 0, 'no_valid_split': 0,
        'batch_count': 0, 'pairs_per_batch': [],
        'single_pair_retries': 0, 'single_pair_recovered': 0,
        'single_pair_failures': 0, 'single_pair_retry_cap_reached': False,
    }
    targets = [item for item in list(pending) if contiguous_partners(item, ordered, index_by_id)]
    if targets:
        stats['status'] = 'ran'
    tried_pairs: set[tuple[int, int]] = set()
    pair_attempts: list[dict[str, Any]] = []

    def record_candidate(first: Any, second: Any, translated_value: str) -> bool:
        translated = str(translated_value or '').strip()
        if not translated:
            stats['no_model_output'] += 1
            return False
        solved = False
        for first_text, second_text in candidate_splits(translated, _duration(first), _duration(second)):
            current = dict(drafts)
            current.update(accepted)
            current[int(first.id)] = first_text
            current[int(second.id)] = second_text
            first_ok, _first_issues = gate_fn(first, first_text, current)
            if not first_ok:
                continue
            second_ok, _second_issues = gate_fn(second, second_text, current)
            if not second_ok:
                continue
            for row, text in ((first, first_text), (second, second_text)):
                accepted[int(row.id)] = text
                report.setdefault('accepted_provider_by_id', {})[str(int(row.id))] = PROVIDER
                if row in pending:
                    pending.remove(row)
                stats['rows_accepted'].append(int(row.id))
            stats['pairs_accepted'] += 1
            solved = True
            break
        if not solved:
            stats['no_valid_split'] += 1
            return False
        if after_pair_accepted is not None:
            try:
                after_pair_accepted()
            except Exception as exc:
                diagnostics['fragment_pair_checkpoint_error'] = f'{type(exc).__name__}: {exc}'[:300]
        return True

    if translate_batch_fn is not None:
        limit = max(0, int(max_pairs))
        width = max(1, int(batch_size))
        while pending and stats['pairs_tried'] < limit:
            selected: list[tuple[tuple[int, int], Any, Any, Any]] = []
            reserved_ids: set[int] = set()
            for item in list(pending):
                if int(item.id) in reserved_ids:
                    continue
                for first, second in contiguous_partners(item, ordered, index_by_id):
                    key = (int(first.id), int(second.id))
                    if key in tried_pairs:
                        continue
                    pair_ids = {int(first.id), int(second.id)}
                    if pair_ids & reserved_ids:
                        continue
                    tried_pairs.add(key)
                    selected.append((key, first, second, make_unit(first, second)))
                    reserved_ids.update(pair_ids)
                    break
                if len(selected) >= width or stats['pairs_tried'] + len(selected) >= limit:
                    break
            if not selected:
                if stats['pairs_tried'] >= limit:
                    stats['status'] = 'pair_cap_reached'
                break
            stats['batch_count'] += 1
            stats['pairs_tried'] += len(selected)
            stats['pairs_per_batch'].append(len(selected))
            if progress is not None:
                progress(
                    f'Juntando fragmentos: lote {stats["batch_count"]}, '
                    f'{len(selected)} pares enviados; {stats["pairs_tried"]}/{limit} tentados...',
                    0.94,
                )
            try:
                batch_results = translate_batch_fn([
                    (unit, first, second) for _key, first, second, unit in selected
                ]) or {}
                if not isinstance(batch_results, dict):
                    batch_results = {}
            except Exception as exc:
                diagnostics['fragment_pair_translate_error'] = f'{type(exc).__name__}: {exc}'[:300]
                batch_results = {}
            for key, first, second, _unit in selected:
                attempt: dict[str, Any] = {
                    'ids': [int(first.id), int(second.id)],
                    'batch_outcome': '',
                    'single_outcome': 'not_attempted',
                }
                before_empty = stats['no_model_output']
                if record_candidate(first, second, str(batch_results.get(key, '') or '').strip()):
                    attempt['batch_outcome'] = 'accepted'
                    pair_attempts.append(attempt)
                    continue
                attempt['batch_outcome'] = (
                    'empty_output' if stats['no_model_output'] > before_empty
                    else 'deterministic_gate_rejected'
                )
                if stats['single_pair_retries'] >= MAX_SINGLE_RETRIES_PER_RUN:
                    stats['single_pair_retry_cap_reached'] = True
                    attempt['single_outcome'] = 'skipped_retry_cap'
                    pair_attempts.append(attempt)
                    continue
                # Batch parsing can hide one good repair among several weak
                # outputs. Retry only that bounded pair, with the same model
                # validator and the same two-cue deterministic gates.
                stats['single_pair_retries'] += 1
                if progress is not None:
                    progress(
                        f'Juntando fragmentos: nova tentativa individual para '
                        f'{int(first.id)} + {int(second.id)}...',
                        0.94,
                    )
                try:
                    single_text = str(
                        translate_fn(make_unit(first, second), first, second) or ''
                    ).strip()
                except Exception as exc:
                    diagnostics['fragment_pair_single_retry_error'] = (
                        f'{type(exc).__name__}: {exc}'[:300]
                    )
                    single_text = ''
                before_empty = stats['no_model_output']
                if record_candidate(first, second, single_text):
                    stats['single_pair_recovered'] += 1
                    attempt['single_outcome'] = 'accepted'
                else:
                    stats['single_pair_failures'] += 1
                    attempt['single_outcome'] = (
                        'empty_output' if stats['no_model_output'] > before_empty
                        else 'deterministic_gate_rejected'
                    )
                pair_attempts.append(attempt)
            continue
        if stats['pairs_tried'] >= limit and any(
            (int(first.id), int(second.id)) not in tried_pairs
            for item in list(pending)
            for first, second in contiguous_partners(item, ordered, index_by_id)
        ):
            stats['status'] = 'pair_cap_reached'
    else:
        for item in targets:
            if item not in pending:
                continue  # solved as the partner of an earlier pair
            for first, second in contiguous_partners(item, ordered, index_by_id):
                key = (int(first.id), int(second.id))
                if key in tried_pairs:
                    continue
                if stats['pairs_tried'] >= max(0, int(max_pairs)):
                    stats['status'] = 'pair_cap_reached'
                    break
                tried_pairs.add(key)
                stats['pairs_tried'] += 1
                if progress is not None:
                    progress(
                        f'Juntando fragmentos de fala: {stats["pairs_tried"]} pares tentados...', 0.94,
                    )
                attempt: dict[str, Any] = {
                    'ids': [int(first.id), int(second.id)],
                    'batch_outcome': 'not_used',
                    'single_outcome': '',
                }
                try:
                    translated = str(translate_fn(make_unit(first, second), first, second) or '').strip()
                except Exception as exc:
                    diagnostics['fragment_pair_translate_error'] = f'{type(exc).__name__}: {exc}'[:300]
                    translated = ''
                before_empty = stats['no_model_output']
                if record_candidate(first, second, translated):
                    attempt['single_outcome'] = 'accepted'
                else:
                    attempt['single_outcome'] = (
                        'empty_output' if stats['no_model_output'] > before_empty
                        else 'deterministic_gate_rejected'
                    )
                pair_attempts.append(attempt)
            if stats['status'] == 'pair_cap_reached':
                break
    stats['rows_accepted'] = sorted(set(stats['rows_accepted']))[:500]
    by_provider = report.setdefault('accepted_by_provider', {})
    by_provider[PROVIDER] = int(by_provider.get(PROVIDER) or 0) + len(stats['rows_accepted'])
    report['fragment_pair_repair'] = stats
    diagnostics['fragment_pair_rows_accepted'] = len(stats['rows_accepted'])
    diagnostics['fragment_pair_repair'] = {
        'status': stats['status'],
        'pairs_tried': stats['pairs_tried'],
        'pairs_accepted': stats['pairs_accepted'],
        'rows_accepted': list(stats['rows_accepted']),
        'no_model_output': stats['no_model_output'],
        'no_valid_split': stats['no_valid_split'],
        'single_pair_retries': stats['single_pair_retries'],
        'single_pair_recovered': stats['single_pair_recovered'],
        'single_pair_failures': stats['single_pair_failures'],
        'single_pair_retry_cap_reached': stats['single_pair_retry_cap_reached'],
        'attempts': pair_attempts[:MAX_PAIRS_PER_RUN],
    }
    return stats


__all__ = [
    'MAX_GAP_SECONDS', 'PROVIDER', 'candidate_splits', 'contiguous_partners', 'run_fragment_pairs',
]
