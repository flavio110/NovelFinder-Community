"""Lightweight Books progress panel; a busy executor is not a failed job."""
from pathlib import Path
from hashlib import sha256
import streamlit as st
from novelfinder.services.books_manifest_resume_a1 import load_json_object
from novelfinder.services.consistency_fabric import named_file_lock, AtomicStateBusy


def translation_busy(directory):
    key = 'books_translation_' + sha256(str(Path(directory).resolve()).encode()).hexdigest()
    try:
        with named_file_lock(key, timeout=0):
            return False
    except AtomicStateBusy:
        return True


@st.fragment(run_every=3.0)
def render_books_translation_panel(directory, manifest):
    book = Path(directory)
    state = load_json_object(book/'translation_request.json')
    audio = load_json_object(book/'audiobook_request.json')
    busy = translation_busy(book)
    st.subheader('Acompanhamento da tradução e dublagem')
    status = 'em andamento' if busy else {
        'translated': 'concluída e validada', 'queued': 'aguardando retomada',
        'partial': 'parcial; há capítulos pendentes', 'running': 'executor não está ativo; retomada disponível',
    }.get(state.get('status'), state.get('status', 'aguardando início'))
    st.write(f"Tradução: **{status}** — destino pt-BR")
    st.write(f"Capítulos traduzidos e validados: {state.get('completed_chapters', 0)} / {state.get('total_chapters', len(manifest.get('chapters', [])))}")
    if state.get('current_chapter'):
        label = "Capítulo em processamento" if busy else "Último capítulo percorrido"
        st.write(f"{label}: {state['current_chapter']}")
    pending = len(state.get('pending_chapters') or [])
    if busy:
        st.write(state.get('message') or 'Traduzindo...')
    elif pending:
        st.warning(f'A passagem pelo livro terminou, mas {pending} capítulos ainda não passaram na validação. As traduções aprovadas estão preservadas.')
    else:
        st.write(state.get('reason') or 'Resultados e checkpoints preservados.')
    audio_status = 'aguardando traduções validadas' if audio.get('status') in {'waiting_translation', 'wait_translation'} else audio.get('status', 'aguardando início')
    st.write(f'Audiobook: **{audio_status}**')
    if busy:
        st.info('A tradução já está em execução. O progresso é atualizado automaticamente; não é necessário iniciar outra tradução.')
    language = st.selectbox('Idioma original', ['zh-CN', 'en-US', 'pt-BR'],
                           key='books_source_language_validated_v2', disabled=busy)
    if st.button('Tradução em andamento' if busy else 'Traduzir para dublagem',
                 type='primary', disabled=busy, key='books_translate_validated_v2'):
        import importlib
        from novelfinder.services import books_translation_bridge
        translate = importlib.reload(books_translation_bridge).translate_book
        try:
            progress = st.empty()
            result = translate(book, language, progress=lambda message, fraction: progress.text(str(message)))
            if result.get('safe_for_full_dubbing'):
                st.success('Tradução concluída e validada para dublagem.')
            else:
                st.warning('Tradução parcial; resultados preservados. ' + str(result.get('reason') or 'Há capítulos pendentes.'))
        except AtomicStateBusy:
            st.info('Outro executor iniciou a tradução. Os resultados foram preservados; acompanhe o progresso acima.')
        except Exception as exc:
            st.error(f'Tradução interrompida; checkpoints preservados. Motivo: {exc}')
