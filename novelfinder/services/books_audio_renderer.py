"""Render translated Books segments using the canonical voice agent and scheduler."""
from pathlib import Path
from hashlib import sha256
import json
import platform
import time
import wave

_NF_ROOT: Path = Path(__file__).resolve().parents[2]
from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services.books_manifest_resume_a1 import load_json_object
from novelfinder.services.consistency_fabric import named_file_lock
from novelfinder.services.books_translation_validation import audit_translations, load_validated_chapter


def legacy_audio_matches(chapter_path, output, translated, canonical):
    """Prove a legacy WAV equals cached segments bound to this exact voice/text."""
    units = [s.get('tts_text') or s.get('translated_text', '') for s in translated['segments']]
    for route in canonical.get('routes', []):
        profile = route.get('profile', {})
        parts = [Path(output)/(sha256((canonical['reference_sha256'] + str(profile) + '+0%' + text).encode()).hexdigest()+'.wav') for text in units]
        if not parts or not all(p.is_file() for p in parts):
            continue
        try:
            with wave.open(str(chapter_path), 'rb') as combined:
                fmt = (combined.getnchannels(), combined.getsampwidth(), combined.getframerate())
                frames = 0
                matched = True
                for p in parts:
                    with wave.open(str(p), 'rb') as part:
                        if (part.getnchannels(), part.getsampwidth(), part.getframerate()) != fmt or not part.getnframes():
                            matched = False; break
                        count = part.getnframes()
                        data = part.readframes(count)
                        if len(data) != count*fmt[0]*fmt[1] or combined.readframes(count) != data:
                            matched = False; break
                        frames += count
                if matched and frames == combined.getnframes() and not combined.readframes(1):
                    return True
        except (OSError, EOFError, wave.Error):
            continue
    return False


def translation_gate(book):
    """Run before resolving/starting a voice; retain the last segment cursor."""
    book = Path(book)
    audit = audit_translations(book)
    if audit['safe_for_full_dubbing']:
        return None
    path = book/'audiobook_request.json'
    state = load_json_object(path)
    previous = load_json_object(book/'audiobook_request.json.before_source_review')
    if int(previous.get('completed_chapters', 0)) > int(state.get('completed_chapters', 0)):
        state.setdefault('legacy_checkpoint', previous)
        for key in ('completed_chapters', 'current_chapter', 'current_segment', 'total_segments'):
            if key in previous:
                state[key] = previous[key]
    state.update(status='waiting_translation', safe_for_full_dubbing=False,
                 validated_translation_chapters=audit['completed_chapters'],
                 preserved_audio_files=len(list((book/'audiobook_pt-BR').glob('chapter_*.wav'))),
                 reason='Aguardando todos os textos persistidos e validados em português; cursor anterior preservado.',
                 updated_at=time.time())
    atomic_write_json(path, state)
    return state



def _assemble_chapter_wav(paths, tmp):
    """Stream chapter parts into ``tmp`` in bounded chunks.

    The caller owns the atomic replace of ``tmp`` over the final chapter, so
    a failure here never touches a previously validated chapter.  A part
    whose data chunk is shorter than its header declares is rejected
    instead of silently producing a truncated chapter.
    """
    paths = [Path(p) for p in paths]
    if not paths:
        raise ValueError("BOOKS_AUDIO_NO_SEGMENTS")
    tmp = Path(tmp)
    params = None
    try:
        with wave.open(str(tmp), "wb") as combined:
            for path in paths:
                with wave.open(str(path), "rb") as part:
                    fmt = (part.getnchannels(), part.getsampwidth(), part.getframerate())
                    if params is None:
                        params = fmt
                        combined.setnchannels(fmt[0])
                        combined.setsampwidth(fmt[1])
                        combined.setframerate(fmt[2])
                    if fmt != params:
                        raise ValueError("Formatos de áudio incompatíveis")
                    frame_size = fmt[0] * fmt[1]
                    chunk_frames = max(1, 262144 // frame_size)
                    declared = part.getnframes()
                    copied = 0
                    while copied < declared:
                        chunk = part.readframes(min(chunk_frames, declared - copied))
                        if not chunk:
                            break
                        if len(chunk) % frame_size:
                            raise ValueError("BOOKS_AUDIO_TRUNCATED_SEGMENT")
                        combined.writeframes(chunk)
                        copied += len(chunk) // frame_size
                    if copied != declared:
                        raise ValueError("BOOKS_AUDIO_TRUNCATED_SEGMENT")
    except BaseException:
        # Never leave a partial assembly that could be mistaken for a
        # finished chapter; the previous final file is untouched.
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return tmp



def _voice_revision_sha256(canonical):
    material = json.dumps(canonical or {}, ensure_ascii=False, sort_keys=True, default=str)
    return sha256(material.encode("utf-8")).hexdigest()


def _file_sha256(path):
    path = Path(path)
    return sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def render_book(directory):
    blocked = translation_gate(directory)
    if blocked is not None:
        return blocked
    from novelfinder.services.adaptive_voice_agent import SyntheticVoiceAuthority, BackendRegistry, BackendCapability, AdaptiveVoiceAgent, wav_valid, digest
    from novelfinder.services.job_scheduler import ResourceScheduler, TurboConfig
    from novelfinder.services.dubbing import _backend
    from novelfinder.services.sapi_voice import resolve_sapi_voice_name
    book = Path(directory).resolve()
    if load_json_object(book / 'translation_request.json').get('status') == 'blocked_source_review':
        raise ValueError('Áudio bloqueado até a revisão da fonte e das traduções')
    root = _NF_ROOT
    manifest = load_json_object(book / 'manifest.json')
    if not manifest.get('license_authorized'):
        raise ValueError('Autorização ausente')
    output = book / 'audiobook_pt-BR'
    state_path = book / 'audiobook_request.json'
    state = load_json_object(state_path)
    state.setdefault('legacy_checkpoint', dict(state))

    def save(**fields):
        state.update(fields, updated_at=time.time())
        atomic_write_json(state_path, state)

    authority = SyntheticVoiceAuthority(book / 'character_voice_registry.json', root / 'data/voice_bank/authorized')
    canonical = authority.resolve('Narrador')
    if not canonical or not canonical.get('routes') or not canonical.get('reference_sha256'):
        # Never leave a previous "completed" state standing when the
        # narrator can no longer be resolved on resume.
        save(status='blocked', reason='Narrador não qualificado')
        raise ValueError('Narrador não qualificado')
    voice_revision = _voice_revision_sha256(canonical)
    manifest_sha = _file_sha256(book / 'manifest.json')

    def input_revision():
        translations = {}
        for chapter in manifest.get('chapters') or []:
            number = chapter.get('chapter_number')
            translations[str(number)] = _file_sha256(
                book / 'translation_pt-BR' / f'chapter_{number}.json')
        return {
            'manifest_sha256': manifest_sha,
            'translation_sha256_by_chapter': translations,
            'voice_revision_sha256': voice_revision,
            'reference_sha256': canonical.get('reference_sha256'),
        }

    revision_at_start = input_revision()
    capabilities = []
    for route in canonical['routes']:
        prof = route['profile']
        if prof['backend'] == 'sapi':
            capabilities.append(BackendCapability('sapi', 'cpu', bool(resolve_sapi_voice_name(prof['voice'])), digest(root/'novelfinder/services/dubbing.py'), platform.node(), ('pt-BR',)))
    agent = AdaptiveVoiceAgent(authority, BackendRegistry(capabilities), language='pt-BR')
    scheduler = ResourceScheduler(TurboConfig())
    output.mkdir(exist_ok=True)
    state.update(status='running', total_chapters=len(manifest['chapters']), paid=False,
                 input_revision=revision_at_start, voice_revision_sha256=voice_revision)

    def make_proof(number, verdict, chapter_path):
        return {'tts_sha256': verdict['tts_sha256'],
                'source_sha256': verdict.get('source_sha256'),
                'translation_sha256': _file_sha256(book / 'translation_pt-BR' / f'chapter_{number}.json'),
                'reference_sha256': canonical['reference_sha256'],
                'voice_revision_sha256': voice_revision,
                'audio_sha256': digest(chapter_path)}

    def proof_matches(number, verdict, chapter_path, proof):
        if not proof:
            return False
        if proof.get('tts_sha256') != verdict['tts_sha256']:
            return False
        if proof.get('reference_sha256') != canonical['reference_sha256']:
            return False
        # Legacy proofs predate the extra bindings; accept them only when
        # the fields they do carry match. New proofs must match fully.
        if 'voice_revision_sha256' in proof and proof.get('voice_revision_sha256') != voice_revision:
            return False
        if 'translation_sha256' in proof and proof.get('translation_sha256') != _file_sha256(
                book / 'translation_pt-BR' / f'chapter_{number}.json'):
            return False
        if 'source_sha256' in proof and proof.get('source_sha256') != verdict.get('source_sha256'):
            return False
        return bool(wav_valid(chapter_path) and proof.get('audio_sha256') == digest(chapter_path))

    with named_file_lock('books_audio_' + sha256(str(book).encode()).hexdigest(), timeout=1):
        try:
            # Re-read inputs after acquiring the lock: anything that changed
            # while waiting must not reuse stale audio or stale proofs.
            manifest = load_json_object(book / 'manifest.json')
            manifest_sha = _file_sha256(book / 'manifest.json')
            canonical_now = authority.resolve('Narrador')
            if canonical_now and canonical_now.get('routes') and canonical_now.get('reference_sha256'):
                canonical = canonical_now
                voice_revision = _voice_revision_sha256(canonical)
            revision_at_start = input_revision()
            state.update(total_chapters=len(manifest['chapters']),
                         input_revision=revision_at_start,
                         voice_revision_sha256=voice_revision)
            agent.start()
            completed = set()
            artifacts = {}
            for chapter in sorted(manifest['chapters'], key=lambda c: c['chapter_number']):
                number = chapter['chapter_number']
                try:
                    translated, verdict = load_validated_chapter(book, chapter)
                except ValueError:
                    save(status='waiting_translation', current_chapter=number, reason='Aguardando tradução validada; retome após avançar a tradução.')
                    return state
                audio_path = output/f'chapter_{number}.wav'
                proof = load_json_object(output/f'chapter_{number}.validation.json')
                if not proof and audio_path.is_file() and legacy_audio_matches(audio_path, output, translated, canonical):
                    proof = make_proof(number, verdict, audio_path)
                    proof['legacy_audio_verified'] = True
                    atomic_write_json(output/f'chapter_{number}.validation.json', proof)
                if proof_matches(number, verdict, audio_path, proof):
                    completed.add(number)
                    artifacts[number] = {
                        'chapter_number': number,
                        'path': str(audio_path),
                        'audio_sha256': proof.get('audio_sha256'),
                        'reference_sha256': canonical['reference_sha256'],
                        'voice_revision_sha256': voice_revision,
                    }
                    continue
                units = [{'speaker':'Narrador','text':seg.get('tts_text') or seg.get('translated_text','')} for seg in translated['segments']]
                if not units or any(not u['text'].strip() for u in units):
                    raise ValueError('Texto traduzido vazio')
                paths = []
                def target(unit, profile, rate):
                    key = sha256((canonical['reference_sha256'] + str(profile) + rate + unit['text']).encode()).hexdigest()
                    return output / (key + '.wav')
                def cache(unit, profile, rate):
                    path = target(unit, profile, rate)
                    return path if wav_valid(path) else None
                def synthesize(unit, profile, rate):
                    path = target(unit, profile, rate)
                    tmp = path.with_suffix('.partial.wav')
                    _backend(profile['backend']).synthesize(text=unit['text'],output_path=tmp,voice=profile['voice'],rate=rate,language='pt-BR')
                    if not wav_valid(tmp):
                        raise ValueError('Áudio inválido')
                    tmp.replace(path)
                    return path
                agent.bind_units(units)
                agent.plan_batch(units,rate_for=lambda _: '+0%',cache_lookup=cache)
                for i, unit in enumerate(units, 1):
                    save(status='running', current_chapter=number, current_segment=i, total_segments=len(units))
                    path, _, _ = agent.execute_with_scheduler(unit,scheduler=scheduler,cache_lookup=cache,synthesize=synthesize)
                    paths.append(path)
                tmp = audio_path.with_suffix('.partial.wav')
                _assemble_chapter_wav(paths, tmp)
                tmp.replace(audio_path)
                if not wav_valid(audio_path):
                    raise ValueError('Áudio persistido inválido')
                proof = make_proof(number, verdict, audio_path)
                atomic_write_json(output/f'chapter_{number}.validation.json', proof)
                completed.add(number)
                artifacts[number] = {
                    'chapter_number': number,
                    'path': str(audio_path),
                    'audio_sha256': proof.get('audio_sha256'),
                    'reference_sha256': canonical['reference_sha256'],
                    'voice_revision_sha256': voice_revision,
                }
                save(completed_chapters=len(completed), validated_audio_chapters=sorted(completed))
            # Final revalidation: inputs, voice and chapter bytes must be
            # exactly what this run started from / produced.
            problems = []
            if _file_sha256(book / 'manifest.json') != manifest_sha:
                problems.append('manifest_changed')
            if input_revision() != revision_at_start:
                problems.append('input_revision_changed')
            try:
                canonical_now = authority.resolve('Narrador')
            except Exception:
                canonical_now = None
            if _voice_revision_sha256(canonical_now) != voice_revision:
                problems.append('voice_revision_changed')
            for chapter in sorted(manifest['chapters'], key=lambda c: c['chapter_number']):
                number = chapter['chapter_number']
                audio_path = output/f'chapter_{number}.wav'
                proof = load_json_object(output/f'chapter_{number}.validation.json')
                try:
                    _translated, verdict = load_validated_chapter(book, chapter)
                except Exception:
                    problems.append(f'translation_invalid:{number}')
                    continue
                if not proof_matches(number, verdict, audio_path, proof):
                    problems.append(f'chapter_audio_changed:{number}')
            if problems:
                save(status='blocked', reason='BOOKS_AUDIO_REVISION_CHANGED:' + ','.join(problems),
                     completed_chapters=len(completed),
                     validated_audio_chapters=sorted(completed))
                raise ValueError('BOOKS_AUDIO_REVISION_CHANGED:' + ','.join(problems))
            save(status='completed', completed_chapters=len(completed),
                 validated_audio_chapters=sorted(completed),
                 audio_artifacts=[artifacts[n] for n in sorted(artifacts)],
                 input_revision=revision_at_start,
                 voice_revision_sha256=voice_revision)
            return state
        except ValueError:
            if state.get('status') == 'completed':
                save(status='blocked')
            raise
        except Exception as exc:
            save(status='blocked',reason=str(exc)[:500])
            raise
        finally:
            agent.finish()
