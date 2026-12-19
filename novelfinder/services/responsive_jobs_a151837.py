"""Cooperative UI continuation; service work never receives a Streamlit callback."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import threading
import time

from novelfinder.services import durable_job_client as _durable_jobs

# One service call at a time across sessions in this interpreter.
_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix='NovelFinderMedia')
_KEY = '_nf_responsive_action_a151837'
# Why the last labeled job stopped. Its own error handler runs right before
# the page is rerun, so whatever it drew is gone; this notice survives until
# it is dismissed or the next job starts.
_ERROR_KEY = '_nf_responsive_last_error_a151837'

@dataclass
class Request:
    function: object
    args: tuple
    kwargs: dict
    full_cycle_run_id: str = ""
    resume_job_id: str = ""

class DurableFuture:
    def __init__(self, job_id: str) -> None:
        self.job_id = str(job_id)

    def snapshot(self):
        return _durable_jobs.status(self.job_id)

    def done(self):
        return str(self.snapshot().get("state") or "") in {"complete", "failed", "cancelled", "paused"}

    def running(self):
        return str(self.snapshot().get("state") or "") == "running"

    def result(self):
        return _durable_jobs.result(self.job_id)

def _should_use_durable(request: Request) -> bool:
    name = str(getattr(request.function, "__name__", "") or "")
    return name in {
        "run_pipeline_diagnosed", "run_pipeline",
        "create_dubbed_video_diagnosed", "create_dubbed_video_compat",
        "save_translation_artifacts_diagnosed", "save_translation_artifacts_compat",
    }

def _submit_durable(request: Request) -> DurableFuture:
    name = str(getattr(request.function, "__name__", "") or "")
    if name in {"run_pipeline_diagnosed", "run_pipeline"}:
        job_id = _durable_jobs.submit_pipeline(dict(request.kwargs))
    elif name in {"save_translation_artifacts_diagnosed", "save_translation_artifacts_compat"}:
        job_id = _durable_jobs.submit_translation(dict(request.kwargs))
    else:
        run_id = str(getattr(request, "full_cycle_run_id", "") or "")
        resume_job_id = str(getattr(request, "resume_job_id", "") or "")
        if resume_job_id:
            # Explicit resume of the same paused job; never a resubmission.
            extra = {"full_cycle_run_id": run_id} if run_id else {}
            job_id = _durable_jobs.resume_dubbing(
                resume_job_id, dict(request.kwargs),
                resume_saved_configuration=True, **extra,
            )
        else:
            extra = {"full_cycle_run_id": run_id} if run_id else {}
            job_id = _durable_jobs.submit_dubbing(dict(request.kwargs), **extra)
    return DurableFuture(job_id)

@dataclass
class Work:
    request: Request
    future: object = None
    latest: tuple = ('Na fila segura — aguardando o worker atual...', 0.0)
    revision: int = 0
    delivered: int = -1
    lock: object = field(default_factory=threading.Lock)
    started: float = field(default_factory=time.monotonic)
    running_started: float | None = None
    last_report: float = field(default_factory=time.monotonic)

    def report(self, message, value):
        with self.lock:
            self.latest = (str(message), max(0., min(1., float(value))))
            self.revision += 1
            self.last_report = time.monotonic()

    def execute(self):
        with self.lock:
            self.running_started = time.monotonic()
        self.report('Processamento iniciado; aguardando o primeiro checkpoint...', 0.0)
        kwargs = dict(self.request.kwargs)
        if 'progress' in kwargs:
            kwargs['progress'] = self.report
        return self.request.function(*self.request.args, **kwargs)

class Action:
    def __init__(self, continuation, stop_page=True, error_label=None):
        self.continuation = continuation
        self.stop_page = bool(stop_page)
        self.error_label = error_label
        self.last_error = None
        self.work = None
        self.finished = False
        # Streamlit can overlap an app rerun with a fragment refresh.  A Python
        # generator is not re-entrant, so only one UI caller may advance this
        # continuation at a time.  The background service still runs outside
        # this lock in the shared executor.
        self._advance_lock = threading.Lock()

    def advance(self):
        """UI thread only. Never waits for an unfinished future."""
        with self._advance_lock:
            if self.finished: return True
            if self.work is not None and not self.work.future.done(): return False
            try:
                if self.work is None:
                    request = next(self.continuation)
                else:
                    try:
                        value = self.work.future.result()
                    except BaseException as exc:
                        self.last_error = exc
                        request = self.continuation.throw(exc)
                    else:
                        self.last_error = None
                        request = self.continuation.send(value)
            except ValueError as exc:
                # A rerun can retain a session action while an older script
                # thread is unwinding.  The action lock covers normal overlap,
                # but this defensive gate turns Python's generator sentinel
                # into a non-blocking retry instead of crashing the app and
                # discarding the resumable action.
                if str(exc) == 'generator already executing':
                    return False
                raise
            except StopIteration:
                self.finished = True
                self.work = None
                return True
            if not isinstance(request, Request): raise TypeError('EXPECTED_BACKGROUND_REQUEST')
            self.work = Work(request)
            if _should_use_durable(request):
                self.work.future = _submit_durable(request)
                snap = self.work.future.snapshot()
                durable_state = str(snap.get('state') or '')
                if durable_state == 'queued':
                    self.work.report('Na fila do servidor.', float(snap.get('progress') or 0.0))
                else:
                    self.work.report(str(snap.get('message') or 'Servidor persistente executando a tarefa.'), float(snap.get('progress') or 0.0))
            else:
                self.work.future = _EXECUTOR.submit(self.work.execute)
            return False

    def deliver_progress(self):
        """Callback is delivered by the UI, never from the service worker."""
        if self.work is None: return
        work = self.work
        with work.lock:
            revision, latest = work.revision, work.latest
        if revision != work.delivered:
            work.delivered = revision
            callback = work.request.kwargs.get('progress')
            if callback is not None: callback(*latest)

def _render(action):
    import streamlit as st
    @st.fragment(run_every=3.0)
    def monitor():
        work = action.work
        if work is None:
            st.rerun(scope='app')
            return
        durable_state = ''
        stale_translation_fraction = False
        if isinstance(work.future, DurableFuture):
            snap = work.future.snapshot()
            durable_state = str(snap.get('state') or 'unknown')
            if durable_state in {'complete', 'failed', 'cancelled'}:
                st.rerun(scope='app')
                return
            durable_value = max(0.0, min(1.0, float(snap.get('progress') or 0.0)))
            durable_message = str(snap.get('message') or durable_state)
            stale_translation_fraction = (
                durable_value >= 1.0 and durable_state in {"running", "queued", "waiting_resource", "paused"}
                and (snap.get("kind") == "translation" or str(work.future.job_id).startswith("translation-"))
            )
            if durable_state == 'queued':
                durable_message = 'Na fila do servidor. O progresso salvo será preservado.'
            with work.lock:
                if work.latest != (durable_message, durable_value):
                    work.latest = (durable_message, durable_value)
                    work.revision += 1
                    work.last_report = time.monotonic()
        elif work.future.done():
            st.rerun(scope='app')
            return
        with work.lock:
            message, value = work.latest
            revision = work.revision
            last_report = work.last_report
            running_started = work.running_started
        now = time.monotonic()
        running = durable_state == 'running' if durable_state else work.future.running()
        if not running:
            if not durable_state:
                message = 'Na fila do servidor.'
        elif revision == 0:
            message = 'Worker ativo; aguardando o primeiro checkpoint...'
        elif now - last_report >= 15.0:
            message = (
                f'{message} · worker ativo; última atualização há '
                f'{int(now - last_report)}s'
            )
        st.info(message)
        if not stale_translation_fraction:
            st.progress(value)
        elapsed_from = running_started if running_started is not None else work.started
        if durable_state and not running:
            label = {'waiting_resource': 'Aguardando recursos', 'paused': 'Tarefa pausada',
                     'queued': 'Na fila do servidor'}.get(durable_state, 'Aguardando o servidor')
            st.caption(f'{label}. A tela se atualiza automaticamente.')
        else:
            worker_state = 'ativo' if running else 'na fila'
            st.caption(f'Processamento em segundo plano. Worker {worker_state} há '
                       f'{int(max(0.0, now - elapsed_from))}s. A tela se atualiza automaticamente.')
        try:
            action.deliver_progress()
        except Exception:
            # Rendering a previous placeholder cannot abort a running service.
            pass
    monitor()

def _show_last_error():
    import streamlit as st
    notice = st.session_state.get(_ERROR_KEY)
    if not notice: return
    st.warning(notice)
    if st.button('Dispensar aviso', key='_nf_job_error_dismiss_a151837'):
        st.session_state.pop(_ERROR_KEY, None)
        st.rerun()

def resume():
    import streamlit as st
    action = st.session_state.get(_KEY)
    if action is None:
        _show_last_error()
        return
    try:
        complete = action.advance()
    except BaseException:
        st.session_state.pop(_KEY, None)
        raise
    if complete:
        st.session_state.pop(_KEY, None)
        if action.error_label and action.last_error is not None:
            error = action.last_error
            st.session_state[_ERROR_KEY] = f'{action.error_label} não foi concluída — {type(error).__name__}: {error}'[:1500]
        st.rerun()
        return
    _render(action)
    if action.stop_page:
        st.stop()

def start(continuation, stop_page=True, error_label=None):
    import streamlit as st
    if _KEY not in st.session_state:
        st.session_state.pop(_ERROR_KEY, None)
        st.session_state[_KEY] = Action(
            continuation,
            stop_page=stop_page,
            error_label=error_label,
        )
    else:
        continuation.close()
    resume()
