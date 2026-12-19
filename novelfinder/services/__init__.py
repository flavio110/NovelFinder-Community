"""novelfinder.services package root.

invoke_runtime_capability is app.py's single call-through into
unified_capability_runtime_a133's capability registry (research, vision_ocr,
audio_asr, media, ...): it resolves the named capability's real function and
calls it with the given arguments, returning its result untouched. Unlike
that module's own safe_call, it never swallows a failure into a "PARTIAL"
dict — a resolution or call failure raises, so callers already wrapping the
call in their own try/except (as app.py's media capability call site does)
see it.
"""
from __future__ import annotations

from typing import Any


def invoke_runtime_capability(name: str, *args: Any, **kwargs: Any) -> Any:
    from novelfinder.services.unified_capability_runtime_a133 import CAPABILITIES, _resolve

    if name not in CAPABILITIES:
        raise KeyError(f"Capacidade desconhecida: {name!r}. Disponíveis: {sorted(CAPABILITIES)}")
    target = _resolve(CAPABILITIES[name])
    return target(*args, **kwargs)
