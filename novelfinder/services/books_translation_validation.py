"""Content authority for persisted Books translations and downstream consumers.

Language consensus is deliberately conservative. A provider status or a Latin
transliteration is never evidence that a chapter was translated into Portuguese.
"""
from hashlib import sha256
from pathlib import Path
import re
import time
import unicodedata

from novelfinder.services.books_manifest_resume_a1 import load_json_object
from novelfinder.services.books_completeness_gate import validate_book_manifest
from novelfinder.services.safe_io import atomic_write_json

VERSION = 'books-persisted-pt-2-machine-acceptance'
PT = set('a o as os um uma de do da dos das e é em no na nos nas para por com que se não ele ela eles elas seu sua seus suas mais mas como foi eram era tinha tem muito ainda agora quando onde então porque também você vocês eu meu minha ao aos pelo pela depois antes sobre entre isso este esta esse essa estava estão são ser ter até sem já'.split())
PT_SPECIFIC = PT - set('a o as os de do e em no se ele era ao que como').intersection(PT)
EN = set('the and is are was were with from this that these those they their he she his her who which would could should have has had you your it of to for not but'.split())
CJK = re.compile('[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f]')
NAV = re.compile(r'上一章\s*[|｜]|下一章\s*(?:聯絡|目录|目錄)|溫馨提示\s*[:：]|温馨提示\s*[:：]|字體選擇|字体选择|閱讀進度|阅读进度|pr[oó]ximo cap[ií]tulo\s*[|｜]|cap[ií]tulo anterior\s*[|｜]|(?:tamanho|sele[çc][ãa]o) da fonte\s*[:：]|progresso (?:da|de) leitura\s*[:：]|restaurar padr[oõ]es', re.I)


def normalized(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text or '')))


def text_digest(text):
    return sha256(str(text).encode('utf-8')).hexdigest()


def portuguese_evidence(text):
    text = '' if text is None else text
    words = re.findall(r'[^\W\d_]+', str(text).casefold(), re.UNICODE)
    hits = sum(w in PT for w in words)
    specific = sum(w in PT_SPECIFIC for w in words)
    english = sum(w in EN for w in words)
    cjk = len(CJK.findall(str(text)))
    letters = sum(c.isalpha() for c in str(text))
    return {'words': len(words), 'pt_hits': hits, 'pt_specific_hits': specific,
            'english_hits': english, 'cjk_characters': cjk,
            'predominantly_portuguese': bool(len(words) >= 8 and hits >= max(3, len(words)*.10)
                and specific >= 2 and hits > english*1.5
                and cjk <= 2 and cjk/max(letters, 1) <= .001)}


def source_issues(chapter):
    text = str(chapter.get('text') or '')
    issues = []
    if not text.strip():
        issues.append('source_empty')
    if NAV.search(text):
        issues.append('source_navigation')
    parts = re.search(r'[（(]\s*\d+\s*/\s*(\d+)\s*[）)]', text[:500])
    if parts and int(parts[1]) > 1 and not chapter.get('parts_validated'):
        issues.append('source_multipart_unverified')
    if chapter.get('truncated') or chapter.get('blocked'):
        issues.append('source_incomplete')
    if chapter.get('text_sha256') and chapter['text_sha256'] != text_digest(text):
        issues.append('source_hash_mismatch')
    return issues


def validate_translation(chapter, saved):
    """Validate actual content, source coverage, and independently the spoken text."""
    from novelfinder.services.subtitle_quality import has_blocking_quality_issue
    from novelfinder.services.translation_semantic_review import machine_translation_segment_accepted

    issues = source_issues(chapter)
    source = str(chapter.get('text') or '')
    if not saved:
        return {'valid': False, 'issues': issues + ['missing_or_unreadable_output'], 'version': VERSION}
    if saved.get('chapter_number') != chapter.get('chapter_number'):
        issues.append('chapter_number_mismatch')
    if saved.get('source_sha256') != text_digest(source):
        issues.append('source_changed')
    target_language = str(saved.get('target_language') or '').strip()
    if target_language.casefold() != 'pt-br':
        issues.append('target_language_mismatch')
    saved_decision = str(saved.get('translation_decision') or '').strip().casefold()
    segments = saved.get('segments')
    if not isinstance(segments, list) or not segments or any(not isinstance(s, dict) for s in segments):
        return {'valid': False, 'issues': issues + ['segments_missing'], 'version': VERSION}
    originals = ''.join(str(s.get('text') or '') for s in segments)
    if normalized(originals) != normalized(source):
        issues.append('source_coverage_mismatch')
    ids = [s.get('id') for s in segments]
    if any(i is None for i in ids) or len(set(map(str, ids))) != len(ids):
        issues.append('segment_ids_invalid')
    written, spoken = [], []
    semantic_diagnostics = []
    if saved_decision != 'accepted':
        # Older artifacts may have copied the judge's opinion into this coarse
        # status. Recompute below from current deterministic checks instead.
        semantic_diagnostics.append({
            'id': None,
            'reason': 'saved_translation_decision_revalidated',
            'saved_decision': saved_decision or 'missing',
        })
    for s in segments:
        output = str(s.get('translated_text') or '').strip()
        speech = str(s.get('tts_text') or output).strip()
        translation_status = str(s.get('translation_status') or '').strip().casefold()
        quality_issues = s.get('quality_issues') or []
        written.append(output); spoken.append(speech)
        if not output:
            issues.append('empty_translation')
        elif normalized(output) == normalized(s.get('text')) and len(normalized(output)) > 20:
            issues.append('unchanged_source_segment')
        if CJK.search(output) or CJK.search(speech):
            # No unreviewed Chinese token is sent to the Portuguese narrator.
            issues.append('residual_chinese')
        if NAV.search(output) or NAV.search(speech):
            issues.append('navigation_output')
        if re.search(r'<(?:script|nav|html)\b|https?://|```|\[INST\]', output, re.I):
            issues.append('markup_or_prompt_junk')
        # The semantic judge is advisory under the current project policy.
        # Missing or outdated judge evidence must remain visible, not silently
        # become a deterministic blocker or a substitute for machine acceptance.
        judge_status = str(s.get('semantic_judge_status') or '').strip().casefold()
        candidate_digest = sha256((
            str(s.get('text') or '') + '\0' + output + '\0' + target_language
        ).encode('utf-8')).hexdigest()
        judge_digest = str(s.get('semantic_judge_candidate_sha256') or '').strip()
        if not judge_status:
            semantic_diagnostics.append({'id': s.get('id'), 'reason': 'judge_verdict_unavailable'})
        elif judge_digest != candidate_digest:
            semantic_diagnostics.append({'id': s.get('id'), 'reason': 'judge_candidate_hash_mismatch'})
        else:
            # A matching candidate hash alone is not a complete judge receipt.
            from novelfinder.services.translation_auto_judge import SEMANTIC_JUDGE_POLICY_VERSION
            judge_evidence = s.get('semantic_judge_evidence')
            if not isinstance(judge_evidence, dict):
                semantic_diagnostics.append({'id': s.get('id'), 'reason': 'judge_evidence_unavailable'})
            elif judge_evidence.get('semantic_policy_version') != SEMANTIC_JUDGE_POLICY_VERSION:
                semantic_diagnostics.append({'id': s.get('id'), 'reason': 'judge_policy_version_mismatch'})
            elif not isinstance(judge_evidence.get('source_facts'), list) or not isinstance(judge_evidence.get('candidate_facts'), list):
                semantic_diagnostics.append({'id': s.get('id'), 'reason': 'judge_facts_incomplete'})
            elif judge_status != 'accepted':
                semantic_diagnostics.append({'id': s.get('id'), 'reason': 'judge_verdict_not_accepted'})
        acceptance_status = str(s.get('acceptance_status') or '').strip().casefold()
        machine_ok = machine_translation_segment_accepted(s, target_language)
        if not machine_ok:
            issues.append('deterministic_segment_quality_rejected')
            if translation_status in {
                'needs_review', 'blocked', 'failed', 'pending', 'rejected'
            }:
                # Keep the historical label when a saved review status and a
                # current deterministic failure coincide; the status alone
                # (machine_ok above) is only a diagnostic.
                issues.append('translation_needs_review')
        elif acceptance_status != 'accepted' or translation_status in {
            'needs_review', 'blocked', 'failed', 'pending', 'rejected'
        }:
            semantic_diagnostics.append({
                'id': s.get('id'),
                'reason': 'saved_segment_status_revalidated',
                'acceptance_status': acceptance_status or 'missing',
                'translation_status': translation_status or 'missing',
            })
        if not isinstance(quality_issues, (list, tuple)):
            # Invalid evidence remains fail-closed and keeps the historical
            # blocker label consumed by the UI and diagnostics.
            issues.extend((
                'translation_quality_evidence_invalid',
                'blocking_translation_quality_issue',
            ))
        else:
            deterministic_issues = [
                issue for issue in quality_issues
                if not str(issue or '').strip().casefold().startswith((
                    'translation_semantic_judge_', 'semantic_judge_'
                ))
            ]
            if has_blocking_quality_issue(deterministic_issues):
                issues.append('blocking_translation_quality_issue')
    text = '\n\n'.join(written)
    speech = '\n\n'.join(spoken)
    if normalized(text) == normalized(source):
        issues.append('unchanged_original')
    evidence = portuguese_evidence(text)
    if not evidence['predominantly_portuguese']:
        issues.append('not_predominantly_portuguese')
    if not portuguese_evidence(speech)['predominantly_portuguese']:
        issues.append('tts_not_portuguese')
    if len(normalized(text)) < max(20, len(normalized(source)) * .30):
        issues.append('translation_too_short')
    return {'valid': not issues, 'issues': sorted(set(issues)), 'version': VERSION,
            'semantic_diagnostics': semantic_diagnostics,
            'language': evidence, 'text_sha256': text_digest(text),
            'tts_sha256': text_digest(speech), 'source_sha256': text_digest(source)}


def load_validated_chapter(directory, chapter):
    path = Path(directory) / 'translation_pt-BR' / f"chapter_{chapter['chapter_number']}.json"
    saved = load_json_object(path)
    verdict = validate_translation(chapter, saved)
    if not verdict['valid']:
        raise ValueError(f"CHAPTER_{chapter['chapter_number']}_NOT_VALIDATED: " + ','.join(verdict['issues']))
    return saved, verdict


def audit_translations(directory, manifest=None):
    directory = Path(directory)
    manifest = manifest or load_json_object(directory/'manifest.json')
    rows = []
    for chapter in sorted(manifest.get('chapters', []), key=lambda c: c['chapter_number']):
        path = directory/'translation_pt-BR'/f"chapter_{chapter['chapter_number']}.json"
        saved = load_json_object(path)
        rows.append({'chapter_number': chapter['chapter_number'], 'path': str(path),
                     'output_sha256': sha256(path.read_bytes()).hexdigest() if path.is_file() else None,
                     **validate_translation(chapter, saved)})
    gate = validate_book_manifest(manifest)
    valid = [r['chapter_number'] for r in rows if r['valid']]
    pending = [r['chapter_number'] for r in rows if not r['valid']]
    return {'version': VERSION, 'audited_at': time.time(), 'total_chapters': len(rows),
            'completed_chapters': len(valid), 'translated_chapters': valid, 'pending_chapters': pending,
            'safe_for_full_dubbing': bool(rows and not pending and gate['ready_for_translation']),
            'manifest_errors': gate['errors'], 'chapters': rows}


def reconcile_state(directory, audit, **fields):
    path = Path(directory)/'translation_request.json'
    state = load_json_object(path)
    if 'validation_version' not in state:
        state['legacy_reported_completed_chapters'] = state.get('completed_chapters', 0)
    state.update({k: audit[k] for k in ('total_chapters', 'completed_chapters', 'translated_chapters',
                                       'pending_chapters', 'safe_for_full_dubbing')})
    state.update(status='translated' if audit['safe_for_full_dubbing'] else 'queued',
                 target_language='pt-BR', paid=False, validation_version=VERSION,
                 validated_at=audit['audited_at'], updated_at=time.time())
    state.update(fields)
    # Terminal success can only be derived from the disk audit.
    state['safe_for_full_dubbing'] = bool(audit['safe_for_full_dubbing'])
    if not audit['safe_for_full_dubbing'] and state['status'] == 'translated':
        state['status'] = 'queued'
    atomic_write_json(path, state)
    return state
