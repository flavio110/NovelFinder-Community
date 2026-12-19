"""Keep completed full-page messages ahead of automatic fragment handoffs.

Streamlit 1.64 can replace a STOPPED ScriptRunner before its queued SHUTDOWN
event is delivered. AppSession then discards that runner's earlier UI events.
This app-scoped compatibility guard holds only automatic fragment requests in
that narrow window. Explicit navigation and work scheduling keep their usual
paths; no Streamlit installation files or persisted session data are modified.
"""
from __future__ import annotations

from functools import wraps
import hashlib
import logging
from threading import RLock
from typing import Any

VERSION = 'completed-run-before-auto-fragment-v1'
_LOCK = RLock()
_PENDING_ATTR = '_nf_completed_run_fragment_handoff'
_LOGGER = logging.getLogger(__name__)


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()[:16] if value else ''


def navigation_session_fingerprint() -> str:
    """Technical correlation only; never emit a raw Streamlit session ID."""
    from streamlit.runtime.scriptrunner import get_script_run_ctx
    context = get_script_run_ctx(suppress_warning=True)
    return _fingerprint(str(getattr(context, 'session_id', '') or ''))


def install_fragment_handoff_guard() -> bool:
    """Install once on the verified Streamlit minor version; return adoption."""
    import streamlit
    from streamlit.proto.ClientState_pb2 import ClientState
    from streamlit.runtime.app_session import AppSession, AppSessionState
    from streamlit.runtime.scriptrunner.script_runner import ScriptRunnerEvent
    from streamlit.runtime.scriptrunner_utils.script_requests import ScriptRequestType

    if str(streamlit.__version__).split('.')[:2] != ['1', '64']:
        return False
    with _LOCK:
        if getattr(AppSession.request_rerun, '_nf_handoff_version', None) == VERSION:
            return True
        original_request = AppSession.request_rerun
        original_event = AppSession._handle_scriptrunner_event_on_event_loop

        @wraps(original_request)
        def request_rerun(self: Any, client_state: Any) -> None:
            fragment_id = str(getattr(client_state, 'fragment_id', '') or '')
            is_auto = bool(getattr(client_state, 'is_auto_rerun', False))
            if not (fragment_id and is_auto):
                # A real user request supersedes the held automatic snapshots.
                self.__dict__.pop(_PENDING_ATTR, None)
                return original_request(self, client_state)
            if self._state == AppSessionState.SHUTDOWN_REQUESTED:
                self.__dict__.pop(_PENDING_ATTR, None)
                return original_request(self, client_state)

            runner = self._scriptrunner
            requests = getattr(runner, '_requests', None)
            stopped = getattr(requests, '_state', None) is ScriptRequestType.STOP
            if runner is None or not stopped:
                return original_request(self, client_state)
            if not self._fragment_storage.contains(fragment_id):
                return original_request(self, client_state)

            pending = self.__dict__.get(_PENDING_ATTR)
            if pending is None or pending['runner'] is not runner:
                pending = {'runner': runner, 'fragment_ids': [], 'latest': None}
                self.__dict__[_PENDING_ATTR] = pending
            if fragment_id not in pending['fragment_ids']:
                pending['fragment_ids'].append(fragment_id)
            # One latest widget snapshot, even if several timers overlap. It
            # prevents an older timer snapshot from reverting a newer selection.
            latest = ClientState()
            latest.CopyFrom(client_state)
            pending['latest'] = latest
            _LOGGER.info('NAV_FRAGMENT_HANDOFF deferred session=%s fragments=%d',
                         _fingerprint(str(getattr(self, 'id', '') or '')),
                         len(pending['fragment_ids']))
            return None

        @wraps(original_event)
        def handle_event(self: Any, sender: Any, event: Any, *args: Any,
                         **kwargs: Any) -> None:
            # Process the original lifecycle event first. All the full-page
            # deltas and FINISHED_SUCCESSFULLY preceding SHUTDOWN now survive.
            original_event(self, sender, event, *args, **kwargs)
            if event is not ScriptRunnerEvent.SHUTDOWN:
                return
            pending = self.__dict__.get(_PENDING_ATTR)
            if not pending or pending['runner'] is not sender:
                return
            self.__dict__.pop(_PENDING_ATTR, None)
            if self._state == AppSessionState.SHUTDOWN_REQUESTED:
                return
            # A user action may already have replaced this runner. Its new
            # full-page render owns navigation; do not revive old timer state.
            if self._scriptrunner is not None:
                return
            _LOGGER.info('NAV_FRAGMENT_HANDOFF released session=%s fragments=%d',
                         _fingerprint(str(getattr(self, 'id', '') or '')),
                         len(pending['fragment_ids']))
            for fragment_id in pending['fragment_ids']:
                message = ClientState()
                message.CopyFrom(pending['latest'])
                message.fragment_id = fragment_id
                request_rerun(self, message)

        request_rerun._nf_handoff_version = VERSION
        AppSession.request_rerun = request_rerun
        AppSession._handle_scriptrunner_event_on_event_loop = handle_event
        return True
