"""Durable, cooperative pause at service boundaries, without cancelling workers.

The current service finishes and persists its normal checkpoints. Its Future
and continuation are retained until explicit resume. Reopening the project
honours the same marker before recovery or automatic stage dispatch.
"""
from __future__ import annotations

import functools
import os
from pathlib import Path
import tempfile
import time


def pause_requested(project_dir: Path) -> bool:
    return (Path(project_dir) / '.project_paused').exists()


def request_pause(project_dir: Path) -> None:
    root = Path(project_dir)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=root,
                                     prefix='.project_pause_', delete=False) as handle:
        handle.write(str(time.time()))
        temporary = Path(handle.name)
    try:
        os.replace(temporary, root / '.project_paused')
    finally:
        temporary.unlink(missing_ok=True)


def resume_project(project_dir: Path) -> None:
    # Never touch a checkpoint, database, artifact or dubbing cache.
    (Path(project_dir) / '.project_paused').unlink(missing_ok=True)


def action_project(action):
    root = getattr(action, '_project_pause_root', None)
    if root is not None:
        return Path(root)
    work = getattr(action, 'work', None)
    kwargs = work.request.kwargs if work is not None else {}
    transcript = kwargs.get('transcript_path')
    if transcript:
        return Path(transcript).parent
    output = kwargs.get('output_dir')
    if output and Path(output).name == 'multimedia_v090':
        return Path(output).parent
    return None


def _guard_action(action_class):
    original = action_class.advance
    if getattr(original, '_project_pause_guard', False):
        return

    @functools.wraps(original)
    def advance(self):
        root = action_project(self)
        if root is not None and pause_requested(root):
            # Do not deliver the result to the generator: it can immediately
            # start another service or advance the automatic pipeline.
            return False
        work = getattr(self, 'work', None)
        if work is not None and work.future.done():
            _upgrade_retained_store(self)
        return original(self)

    advance._project_pause_guard = True
    action_class.advance = advance


def _upgrade_retained_store(action):
    # Upgrade only after the service has returned: an old in-flight transaction
    # must not switch connections halfway through. The retained generator's
    # globals can still contain the pre-update FullCycleStore class.
    frame = getattr(action.continuation, 'gi_frame', None)
    if frame is None:
        return
    store = frame.f_globals.get('cycle_store')
    if store is None or type(store).__name__ != 'FullCycleStore':
        return
    if isinstance(getattr(type(store), '_conn', None), property):
        return
    from novelfinder.services.full_cycle import FullCycleStore
    type(store)._conn = FullCycleStore._conn


def _sync_durable_progress(work):
    """Poll the real durable job while preserving the same Future and UI action.

    The pause renderer replaces responsive_jobs._render, so it must perform
    the durable polling that the replaced renderer would have done.
    """
    snapshot_fn = getattr(work.future, 'snapshot', None)
    if not callable(snapshot_fn):
        return {}
    try:
        snap = snapshot_fn()
        if not isinstance(snap, dict) or not snap.get('state'):
            return {}
        state = str(snap['state'])
        if state == 'queued':
            message = 'Na fila segura - aguardando o worker pesado atual terminar; nenhum checkpoint será apagado.'
            value = 0.0
        else:
            message = str(snap.get('message') or 'Servidor persistente executando a tarefa.')
            value = max(0.0, min(1.0, float(snap.get('progress') or 0.0)))
        stamp = float(snap.get('updated_at') or 0.0)
        with work.lock:
            if work.latest != (message, value):
                work.latest = (message, value)
                work.revision += 1
                work.last_report = time.monotonic()
            if stamp > float(getattr(work, '_last_durable_update_at', 0.0)):
                work._last_durable_update_at = stamp
                work.last_report = time.monotonic()
        return snap
    except Exception:
        # A temporary SQLite read failure must not cancel the running service.
        return {}


def _download_disk_hint(work, snap, *, analyses_root=None):
    """Display observed download bytes, without fabricating a percentage."""
    if str(snap.get('kind') or '') != 'pipeline' or str(snap.get('state') or '') != 'running':
        return ''
    if 'baix' not in str(snap.get('message') or '').casefold():
        return ''
    try:
        import re
        from urllib.parse import parse_qs, urlparse
        url = str(work.request.kwargs.get('url') or '')
        parsed = urlparse(url)
        host = (parsed.hostname or '').casefold()
        if host in {'youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com'}:
            video_id = (parse_qs(parsed.query).get('v') or [''])[0]
        elif host in {'youtu.be', 'www.youtu.be'}:
            video_id = parsed.path.strip('/').split('/')[0]
        else:
            return ''
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
            return ''
        base = Path(analyses_root) if analyses_root is not None else Path(__file__).resolve().parents[2] / 'data' / 'analyses'
        project = base / video_id
        parts = [path for path in project.glob('source.*.part') if '-Frag' not in path.name and path.is_file()]
        if not parts:
            return ''
        part = max(parts, key=lambda path: path.stat().st_size)
        info = part.stat()
        age = max(0, int(time.time() - info.st_mtime))
        return f'Download em disco: {info.st_size / 1048576:.1f} MiB recebidos; última gravação há {age}s.'
    except (OSError, TypeError, ValueError):
        return ''


def _render(action):
    import streamlit as st

    @st.fragment(run_every=1.0)
    def monitor():
        root = action_project(action)
        work = action.work
        waiting = root is not None and pause_requested(root)
        done = work is None or work.future.done()
        if root is not None:
            if waiting:
                st.info('Projeto pausado. Progresso preservado.' if done else
                        'Pausa solicitada. A etapa atual terminará e salvará seus resultados; a próxima não será iniciada.')
                if st.button('Retomar projeto' if done else 'Cancelar pedido de pausa',
                             key='_nf_project_resume', width='stretch'):
                    try:
                        resume_project(root)
                    except OSError as exc:
                        st.error(f'Não foi possível retomar: {exc}')
                    else:
                        st.rerun(scope='app')
            elif st.button('Pausar projeto após a etapa atual',
                           key='_nf_project_pause', width='stretch'):
                try:
                    request_pause(root)
                except OSError as exc:
                    st.error(f'Não foi possível salvar a pausa: {exc}')
                else:
                    st.rerun(scope='app')
        if done:
            if not waiting:
                st.rerun(scope='app')
            return
        snap = _sync_durable_progress(work)
        with work.lock:
            message, value = work.latest
            last_report = work.last_report
            started = work.running_started
        now = time.monotonic()
        is_running = str(snap.get('state') or '') == 'running' if snap else work.future.running()
        if snap and str(snap.get('state') or '') == 'paused':
            message = str(snap.get('message') or 'Tarefa pausada; checkpoints preservados.')
        elif not is_running:
            message = 'Na fila segura — aguardando o worker atual terminar.'
        elif now - last_report >= 15:
            message += f' · última atualização do servidor há {int(now - last_report)}s'
        st.info(message)
        st.progress(value)
        hint = _download_disk_hint(work, snap)
        if hint:
            st.caption(hint)
        elapsed = now - (started if started is not None else work.started)
        st.caption(f'Processamento em segundo plano há {int(max(0, elapsed))}s. A pausa não interrompe a operação em andamento.')
        try:
            action.deliver_progress()
        except Exception:
            pass
    monitor()


def install(jobs, session_state):
    """Also adapt an existing session Action, preserving its Future/executor.

    Streamlit's file watcher can reload modules while session objects survive.
    Patching the retained action's class avoids replacing its running worker.
    """
    action = session_state.get(jobs._KEY)
    if action is not None:
        old_advance = type(action).advance
        original = getattr(old_advance, '__wrapped__', old_advance)
        executor = original.__globals__.get('_EXECUTOR')
        if executor is not None:
            jobs._EXECUTOR = executor
        if action_project(action) is None:
            runtime = session_state.get('full_cycle_runtime') or {}
            if runtime.get('store_path'):
                action._project_pause_root = Path(runtime['store_path']).parent
        _guard_action(type(action))
    _guard_action(jobs.Action)
    jobs._render = _render


def render_project_gate(project_dir: Path) -> None:
    """Called before automatic recovery, manual actions and stage dispatch."""
    import streamlit as st
    if not pause_requested(project_dir):
        if st.button('Pausar projeto', key='_nf_idle_project_pause', width='stretch',
                     help='Preserva os checkpoints e impede o início das próximas etapas até você retomar.'):
            try:
                request_pause(project_dir)
            except OSError as exc:
                st.error(f'Não foi possível salvar a pausa: {exc}')
            else:
                st.rerun()
        return
    st.info('Este projeto está pausado. As etapas salvas serão reutilizadas ao retomar.')
    if st.button('Retomar projeto dos checkpoints', key='_nf_reopen_project_resume', width='stretch'):
        try:
            resume_project(project_dir)
        except OSError as exc:
            st.error(f'Não foi possível retomar: {exc}')
        else:
            st.rerun()
    st.stop()
