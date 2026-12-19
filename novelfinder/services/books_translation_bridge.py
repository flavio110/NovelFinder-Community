"""Resumable Books adapter for the canonical local translation runtime."""
from pathlib import Path
from hashlib import sha256
from dataclasses import asdict, replace
import re
import time
from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services.books_manifest_resume_a1 import load_json_object
from novelfinder.services.books_completeness_gate import validate_book_manifest
from novelfinder.services.consistency_fabric import named_file_lock
from novelfinder.services.books_translation_validation import (
    CJK, audit_translations, reconcile_state, source_issues, validate_translation, text_digest)


def _books_translation_client():
    """Build the same policy-gated client novelfinder/ui/unified_workspace.py
    uses for the main translation flow: local Ollama only when a live
    healthcheck says it's reachable, external providers only when the user's
    persisted 'allow external services' setting AND the sovereign policy both
    allow it. Never raises: a construction failure, or no usable backend,
    just means the caller falls back to the previous local-only (m2m100/Argos)
    behavior. Called once per book, not per chapter -- see translate_book()."""
    try:
        from novelfinder.config import SETTINGS
        from novelfinder.services.ollama_ai import ollama_status
        from novelfinder.services.research_ai import ResearchAIClient, DEFAULT_OLLAMA_MODEL, DEFAULT_OLLAMA_URL
        from novelfinder.services.api_credentials import load_api_credentials, load_api_settings
        from novelfinder.services.sovereign_ai import load_sovereign_policy
        credentials = load_api_credentials()
        settings = load_api_settings()
        sovereign_policy = load_sovereign_policy()
        local_ai_ready = bool(ollama_status(
            base_url=SETTINGS.ollama_base_url, model=SETTINGS.ollama_model, timeout=0.8,
        ).get('available'))
        external_enabled = bool(SETTINGS.adaptive_allow_external)
        openrouter_key = (str(credentials.get('OPENROUTER_API_KEY') or '')
            if external_enabled and sovereign_policy.external_provider_allowed('openrouter') else '')
        gemini_key = (str(credentials.get('GEMINI_API_KEY') or '')
            if external_enabled and sovereign_policy.external_provider_allowed('gemini') else '')
        try:
            from novelfinder.services.omniroute_bridge import omniroute_status
            omniroute_ready = bool(omniroute_status(timeout=1.5).get('ready'))
        except Exception:
            omniroute_ready = False
        if not local_ai_ready and not omniroute_ready and not openrouter_key and not gemini_key:
            return None
        return ResearchAIClient(
            openrouter_api_key=openrouter_key,
            openrouter_model=str(settings.get('OPENROUTER_MODEL') or 'openrouter/free'),
            timeout=60,
            gemini_api_key=gemini_key,
            gemini_model=str(settings.get('GEMINI_MODEL') or 'auto'),
            use_gemini_fallback=bool(gemini_key),
            ollama_enabled=local_ai_ready,
            ollama_base_url=DEFAULT_OLLAMA_URL,
            ollama_model=DEFAULT_OLLAMA_MODEL,
            prefer_local=True,
        )
    except Exception:
        return None


def _books_candidate_fingerprint(source, candidate, target_language):
    normalized = re.sub(r'\s+', ' ', str(candidate or '')).strip()
    return sha256(
        (str(source or '') + '\0' + normalized + '\0' + str(target_language or '')).encode('utf-8')
    ).hexdigest()


def _books_rejection_bucket(diagnostics, segment, target_language):
    history = diagnostics.setdefault('books_repair_rejection_history', {})
    if not isinstance(history, dict):
        history = {}
        diagnostics['books_repair_rejection_history'] = history
    identifier = str(int(segment.id))
    source = str(segment.text or '')
    source_hash = sha256(source.encode('utf-8')).hexdigest()
    entry = history.get(identifier)
    if (
        not isinstance(entry, dict)
        or entry.get('source_sha256') != source_hash
        or entry.get('target_language') != target_language
    ):
        entry = {
            'source_sha256': source_hash,
            'target_language': str(target_language),
            'rejected_candidates': [],
        }
        history[identifier] = entry
    candidates = entry.get('rejected_candidates')
    if not isinstance(candidates, list):
        entry['rejected_candidates'] = []
    return entry


def _record_books_rejection(entry, source, candidate, target_language, reason, provider='', review=None):
    candidate = str(candidate or '').strip()
    if not candidate:
        return
    digest = _books_candidate_fingerprint(source, candidate, target_language)
    rows = entry.setdefault('rejected_candidates', [])
    existing = next(
        (row for row in rows if isinstance(row, dict) and row.get('candidate_sha256') == digest),
        None,
    )
    providers = []
    if existing:
        previous_providers = existing.get('providers')
        if isinstance(previous_providers, list):
            providers.extend(
                str(value)[:120]
                for value in previous_providers
                if str(value or '').strip()
            )
        providers.append(str(existing.get('provider') or '')[:120])
    providers.append(str(provider or '')[:120])
    providers = list(dict.fromkeys(value for value in providers if value))[-8:]
    record = {
        'candidate_sha256': digest,
        'candidate': candidate[:240],
        'reason': str(reason or 'previous_candidate_rejected')[:300],
        'provider': str(provider or '')[:120],
        'providers': providers,
        'seen_count': int(existing.get('seen_count') or 0) + 1 if existing else 1,
    }
    review_value = review if isinstance(review, dict) else (
        existing.get('review') if isinstance(existing, dict) else None
    )
    if isinstance(review_value, dict):
        record['review'] = dict(review_value)
    if existing:
        rows.remove(existing)
    rows.append(record)
    entry['rejected_candidates'] = rows


def repair_rejected_segments(segments, source_language, diagnostics, *, entity_bindings=()):
    """Retry rejected book segments locally, then require the shared semantic judge."""
    from novelfinder.services import invoke_runtime_capability
    from novelfinder.services.subtitle_quality import has_blocking_quality_issue
    from novelfinder.services.translation_semantic_review import machine_translation_segment_accepted
    from novelfinder.services.translation import (
        _translation_candidate_accepts_all_gates,
        _review_translation_candidates, build_tts_text, translation_provider_from_status,
    )
    repaired = []
    for segment in segments:
        value = str(segment.translated_text or '')
        requires_review = (
            str(getattr(segment, 'acceptance_status', '') or '').casefold() in {'rejected', 'pending'}
            or str(getattr(segment, 'translation_status', '') or '').casefold() in {'needs_review', 'rejected'}
            or has_blocking_quality_issue(getattr(segment, 'quality_issues', []) or [])
            or not machine_translation_segment_accepted(segment.to_dict(), 'pt-BR')
        )
        if requires_review:
            segment.acceptance_status = 'rejected'
        if value.strip() and not CJK.search(value) and value.strip() != segment.text.strip() and not requires_review:
            continue
        history_entry = _books_rejection_bucket(diagnostics, segment, 'pt-BR')
        if requires_review and value.strip():
            _record_books_rejection(
                history_entry, segment.text, value, 'pt-BR',
                getattr(segment, 'semantic_judge_reason', '')
                or '; '.join(getattr(segment, 'quality_issues', []) or [])
                or 'previous_candidate_rejected',
                provider=(
                    translation_provider_from_status(
                        getattr(segment, 'translation_status', '')
                    )
                    or 'previous_translation'
                ),
                review=getattr(segment, 'semantic_judge_evidence', None),
            )
        for beam in (3, 5):
            provider_key = f'translation_beam_{beam}'
            previous_provider_rejection = any(
                isinstance(row, dict) and (
                    row.get('provider') == provider_key
                    or provider_key in row.get('providers', [])
                )
                for row in history_entry['rejected_candidates']
            )
            if previous_provider_rejection:
                skipped = diagnostics.setdefault('books_repair_provider_attempts_skipped', {})
                key = str(segment.id)
                skipped[key] = int(skipped.get(key) or 0) + 1
                continue
            try:
                candidate = str(invoke_runtime_capability(
                    'translation', [segment.text], source_language=source_language,
                    target_language='pt-BR', beam_size=beam,
                )[0] or '').strip()
                candidate_hash = _books_candidate_fingerprint(segment.text, candidate, 'pt-BR')
                known = next(
                    (
                        row for row in history_entry['rejected_candidates']
                        if isinstance(row, dict) and row.get('candidate_sha256') == candidate_hash
                    ),
                    None,
                )
                if known is not None:
                    duplicate_counts = diagnostics.setdefault('books_repair_duplicate_candidates', {})
                    key = str(segment.id)
                    duplicate_counts[key] = int(duplicate_counts.get(key) or 0) + 1
                    known_reason = str(known.get('reason') or 'previous_candidate_rejected')
                    quality_rows = diagnostics.setdefault('books_repair_rejected_quality', {}).setdefault(key, [])
                    if known_reason not in quality_rows and not getattr(segment, 'semantic_judge_reason', ''):
                        quality_rows.append(known_reason)
                    _record_books_rejection(
                        history_entry, segment.text, candidate, 'pt-BR', known_reason,
                        provider=f'translation_beam_{beam}',
                    )
                    continue
                candidate_view = replace(
                    segment, translated_text=candidate, quality_issues=[], target_language='pt-BR',
                )
                current_drafts = {
                    int(row.id): str(row.translated_text or '') for row in segments
                }
                passed, candidate_issues = _translation_candidate_accepts_all_gates(
                    segment, candidate, target_language='pt-BR',
                    entity_bindings=list(entity_bindings or ()),
                    current_drafts=current_drafts, segments=segments,
                )
                if not passed:
                    reason = '; '.join(candidate_issues[:5]) or 'deterministic_quality_rejection'
                    diagnostics.setdefault('books_repair_rejected_quality', {}).setdefault(
                        str(segment.id), []
                    ).append(reason)
                    _record_books_rejection(
                        history_entry, segment.text, candidate, 'pt-BR', reason,
                        provider=f'translation_beam_{beam}',
                    )
                    continue
                fingerprint = sha256(
                    (str(source_language) + '\0pt-BR\0' + str(segment.text or '')).encode('utf-8')
                ).hexdigest()
                verdicts = _review_translation_candidates(
                    segments=[candidate_view], candidates={int(segment.id): candidate},
                    target_language='pt-BR', entity_bindings=list(entity_bindings or ()),
                    context_by_id={}, cache_path=None, fingerprint=fingerprint,
                    diagnostics=diagnostics, stage_label='Validacao semantica do reparo de livro',
                    previous_rejections_by_id={
                        int(segment.id): list(history_entry.get('rejected_candidates') or [])
                    },
                )
                if (diagnostics.get('semantic_judge') or {}).get('resource_paused'):
                    diagnostics['translation_resource_paused'] = True
                    diagnostics['safe_for_full_dubbing'] = False
                    return segments
                verdict = verdicts.get(int(segment.id)) or {}
                if verdict.get('decision') != 'accepted':
                    reason = str(verdict.get('reason') or 'semantic_judge_rejected')[:300]
                    diagnostics.setdefault('books_repair_rejected_semantic', {}).setdefault(
                        str(segment.id), []
                    ).append(reason)
                    _record_books_rejection(
                        history_entry, segment.text, candidate, 'pt-BR', reason,
                        provider=f'translation_beam_{beam}', review=verdict,
                    )
                    continue
                segment.translated_text = candidate
                segment.tts_text = build_tts_text(candidate, 'pt-BR')
                segment.translation_status = (
                    f'translated_local_books_repair_beam_{beam}_warning'
                    if candidate_issues
                    else f'translated_local_books_repair_beam_{beam}'
                )
                segment.acceptance_status = 'accepted'
                segment.semantic_judge_status = candidate_view.semantic_judge_status
                segment.semantic_judge_reason = candidate_view.semantic_judge_reason
                segment.semantic_judge_evidence = candidate_view.semantic_judge_evidence
                segment.semantic_judge_model = candidate_view.semantic_judge_model
                segment.semantic_judge_candidate_sha256 = candidate_view.semantic_judge_candidate_sha256
                segment.target_language = 'pt-BR'
                segment.quality_issues = candidate_issues
                repaired.append(segment.id)
                break
            except Exception as exc:
                diagnostics.setdefault('books_repair_errors', []).append(str(exc)[:300])
    diagnostics['books_repaired_segment_ids'] = repaired
    accepted_count = sum(1 for segment in segments if str(getattr(segment, 'acceptance_status', '')).casefold() == 'accepted')
    rejected_count = max(0, len(segments) - accepted_count)
    diagnostics.update(
        accepted_count=accepted_count,
        rejected_count=rejected_count,
        translation_decision='accepted' if rejected_count == 0 else 'rejected',
    )
    return segments


def _book_entity_context(manifest, chapter):
    """Collect only explicit entity metadata already attached to the book."""
    characters = [manifest['author']] if manifest.get('author') else []
    locations = []

    def extend(bucket, values):
        if values is None:
            return
        if isinstance(values, (str, dict)):
            bucket.append(values)
        else:
            bucket.extend(values)

    owners = [manifest, chapter, manifest.get('research_result') or {}]
    for owner in owners:
        if not isinstance(owner, dict):
            continue
        entities = owner.get('entities') or {}
        if isinstance(entities, dict):
            extend(characters, entities.get('characters'))
            extend(locations, entities.get('locations'))
        extend(characters, owner.get('characters'))
        extend(locations, owner.get('locations'))

    def unique(values):
        result = []
        seen = set()
        for value in values:
            key = repr(value)
            if key not in seen:
                seen.add(key)
                result.append(value)
        return result

    characters = unique(characters)
    locations = unique(locations)
    return {'entities': {'characters': characters, 'locations': locations}} if characters or locations else None


def repair_chapter_source(directory, manifest, chapter, fetcher):
    """Recover explicit missing parts through the existing bounded extractor.

    The initial fetch and every additional part go through the same
    fail-closed transport: a non-200 status, a cross-origin redirect or an
    unsafe declared link raises with the complete ordered telemetry and
    leaves both the manifest file and the in-memory manifest untouched.
    """
    from novelfinder.services.books_chapter_fetch_a1 import fetch_chapter
    from novelfinder.services.books_reading_content import collect_reading_pages
    url, html, status, telemetry = fetch_chapter(url=chapter['url'], fetcher=fetcher, max_attempts=2)
    if status != 200:
        error = ValueError('SOURCE_HTTP_' + str(status))
        error.books_fetch_telemetry = telemetry
        raise error
    try:
        reading = collect_reading_pages(url, html, fetcher)
    except BaseException as exc:
        prior = getattr(exc, 'books_fetch_telemetry', None) or []
        exc.books_fetch_telemetry = telemetry + list(prior)
        raise
    candidate = dict(chapter, **reading)
    candidate.update(text_sha256=text_digest(reading['text']), truncated=False, blocked=False,
                     fetch_telemetry=telemetry + list(reading.get('fetch_telemetry') or []),
                     source_repaired_at=time.time())
    if source_issues(candidate):
        error = ValueError('SOURCE_REPAIR_NOT_VALIDATED')
        error.books_fetch_telemetry = candidate['fetch_telemetry']
        raise error
    updated = dict(manifest)
    updated['chapters'] = [candidate if c['chapter_number'] == chapter['chapter_number'] else c
                           for c in manifest['chapters']]
    if not validate_book_manifest(updated)['ready_for_translation']:
        error = ValueError('REPAIRED_MANIFEST_REJECTED')
        error.books_fetch_telemetry = candidate['fetch_telemetry']
        raise error
    atomic_write_json(Path(directory)/'manifest.json', updated)
    persisted = load_json_object(Path(directory)/'manifest.json')
    actual = next(c for c in persisted['chapters'] if c['chapter_number'] == chapter['chapter_number'])
    if actual['text_sha256'] != candidate['text_sha256']:
        raise IOError('SOURCE_PERSISTENCE_MISMATCH')
    manifest.clear(); manifest.update(persisted)
    return actual

def translate_book(directory, source_language, progress=None, *, max_chapters=None,
                   repair_sources=True, fetcher=None, continue_on_invalid=True):
    directory = Path(directory).resolve()
    output = directory/'translation_pt-BR'
    output.mkdir(exist_ok=True)
    state_path = directory/'translation_request.json'
    with named_file_lock('books_translation_' + sha256(str(directory).encode()).hexdigest(), timeout=1):
        manifest = load_json_object(directory/'manifest.json')
        audit = audit_translations(directory, manifest)
        state = reconcile_state(directory, audit, status='running' if audit['pending_chapters'] else 'translated', reason='')
        if not validate_book_manifest(manifest)['ready_for_translation']:
            return reconcile_state(directory, audit, status='blocked_source_review', reason='Manifesto incompleto ou sem autorização')
        if not audit['pending_chapters']:
            return state
        from novelfinder.services.translation import TimedSegment, _entity_grounding_bindings, translate_segments
        if fetcher is None:
            from novelfinder.services.scrapling_research_assist import fetch_html
            fetcher = fetch_html
        translation_client = _books_translation_client()
        try:
            from novelfinder.config import SETTINGS
            from novelfinder.services.sovereign_ai import load_sovereign_policy
            books_external_services_allowed = bool(
                SETTINGS.adaptive_allow_external
                and load_sovereign_policy().external_provider_allowed('mymemory')
            )
        except Exception:
            books_external_services_allowed = False
        attempted = 0
        failures = {}
        try:
            for number in list(audit['pending_chapters']):
                if max_chapters is not None and attempted >= max_chapters:
                    break
                attempted += 1
                chapter = next(c for c in manifest['chapters'] if c['chapter_number'] == number)
                state.update(current_chapter=number, status='running', safe_for_full_dubbing=False)
                atomic_write_json(state_path, state)
                try:
                    if source_issues(chapter):
                        if not repair_sources:
                            raise ValueError('SOURCE_REVIEW_REQUIRED')
                        chapter = repair_chapter_source(directory, manifest, chapter, fetcher)
                    text = chapter['text']
                    actual_language = 'zh-CN' if len(CJK.findall(text)) > 10 else source_language
                    if actual_language == 'pt-BR':
                        raise ValueError('IDENTITY_IS_NOT_A_BOOK_TRANSLATION')
                    fingerprint = text_digest(actual_language + '|pt-BR|' + text)
                    target = output/f'chapter_{number}.json'
                    pieces = [p.strip() for p in re.findall(r'.{1,180}(?:[。！？.!?]|$)|.{1,180}', text, re.S) if p.strip()]
                    segments = [TimedSegment(id=i+1, start=i*10, end=(i+1)*10, text=p) for i,p in enumerate(pieces)]
                    entity_context = _book_entity_context(manifest, chapter)
                    entity_bindings = _entity_grounding_bindings(
                        entity_context, segments, actual_language, 'pt-BR')
                    diagnostics = {}
                    if target.is_file():
                        try:
                            previous_saved = load_json_object(target)
                            previous_diagnostics = previous_saved.get('diagnostics')
                            previous_history = (
                                previous_diagnostics.get('books_repair_rejection_history')
                                if isinstance(previous_diagnostics, dict) else None
                            )
                            if isinstance(previous_history, dict):
                                diagnostics['books_repair_rejection_history'] = previous_history
                        except Exception as exc:
                            diagnostics['books_repair_history_load_error'] = (
                                f'{type(exc).__name__}: {exc}'[:200]
                            )
                    def report(message, fraction):
                        state.update(message=str(message), chapter_progress=float(fraction), updated_at=time.time())
                        atomic_write_json(state_path, state)
                        if progress:
                            progress(message, fraction)
                    translated = translate_segments(client=translation_client, segments=segments,
                        source_language=actual_language, target_language='pt-BR',
                        result=entity_context,
                        translation_engine='auto', review_with_openrouter=False,
                        checkpoint_path=output/f'chapter_{number}.checkpoint.json',
                        checkpoint_db_path=output/f'chapter_{number}.checkpoint.sqlite',
                        memory_path=output/'translation_memory.json', resume=True,
                        legacy_translation_paths=[target],
                        diagnostics=diagnostics, progress=report, local_batch_size=1,
                        allow_external_services=books_external_services_allowed,
                        allow_free_online_translation=True)
                    if not diagnostics.get('translation_resource_paused'):
                        translated = repair_rejected_segments(
                            translated, actual_language, diagnostics, entity_bindings=entity_bindings)
                    if diagnostics.get('translation_resource_paused'):
                        return reconcile_state(
                            directory, audit_translations(directory, manifest), status='waiting_resource',
                            failures=failures, attempted_chapters=attempted, safe_for_full_dubbing=False,
                            reason='Revisão local aguardando recursos. Checkpoint preservado.',
                        )
                    saved = {'fingerprint': fingerprint, 'source_sha256': text_digest(text),
                             'source_language': actual_language, 'target_language': 'pt-BR',
                             'translation_decision': diagnostics.get('translation_decision', 'rejected'),
                             'accepted_count': diagnostics.get('accepted_count', 0),
                             'rejected_count': diagnostics.get('rejected_count', len(translated)),
                             'chapter_number': number, 'segments': [asdict(s) for s in translated],
                             'diagnostics': diagnostics}
                    verdict = validate_translation(chapter, saved)
                    saved.update(validation=verdict, safe_for_full_dubbing=verdict['valid'])
                    atomic_write_json(target, saved)
                    persisted = load_json_object(target)
                    verified = validate_translation(chapter, persisted)
                    if not verified['valid'] or persisted != saved:
                        raise ValueError('PERSISTED_TRANSLATION_REJECTED: ' + ','.join(verified['issues']))
                except Exception as exc:
                    failures[str(number)] = str(exc)[:500]
                    if not continue_on_invalid:
                        break
                audit = audit_translations(directory, manifest)
                state = reconcile_state(directory, audit, status='running', failures=failures)
            audit = audit_translations(directory, manifest)
            return reconcile_state(directory, audit,
                status='translated' if audit['safe_for_full_dubbing'] else 'partial' if failures else 'queued',
                failures=failures, reason='; '.join(failures.values())[:1000], attempted_chapters=attempted)
        except Exception as exc:
            audit = audit_translations(directory, manifest)
            reconcile_state(directory, audit, status='blocked', reason=str(exc)[:500])
            raise
