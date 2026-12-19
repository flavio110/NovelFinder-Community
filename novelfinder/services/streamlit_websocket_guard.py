"""Suppress the harmless Tornado 'WebSocketClosedError' noise Streamlit logs
when a browser tab disconnects mid-render (known upstream behaviour, not a
real error)."""
from __future__ import annotations

import logging

_installed = False


class _DropWebSocketClosedFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        return "WebSocketClosedError" not in message and "Stream is closed" not in message


def install_streamlit_websocket_close_guard() -> None:
    """Idempotent: safe to call once at app startup."""
    global _installed
    if _installed:
        return
    for logger_name in ("tornado.application", "tornado.general"):
        logging.getLogger(logger_name).addFilter(_DropWebSocketClosedFilter())
    _installed = True
