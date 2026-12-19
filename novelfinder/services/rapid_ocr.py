"""Optional RapidOCR engine, loaded lazily and released after idle time.

The engine is shared across frames and languages that use the default
model.  One idle timer serves every reuse: each completed recognition only
extends the deadline, and the timer callback releases the engine only when
no recognition is active and the deadline has really passed.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

_ENGINES: dict[str, object] = {}
_LOCK = threading.Lock()
_ACTIVE = 0
_TIMER = None
_IDLE_DEADLINE = None
_IDLE_GENERATION = 0
_IDLE_SECONDS = 300.0


def _new_engine(language: str):
    from rapidocr_onnxruntime import RapidOCR

    if language in {"ch", "en"}:
        return RapidOCR()
    return RapidOCR(lang=language)


def _engine_key(language: str) -> str:
    # ``ch`` and ``en`` both build the default model; sharing one engine
    # avoids loading the same weights twice under two names.
    return "default" if language in {"ch", "en"} else str(language)


def _cancel_locked() -> None:
    """Cancel the pending idle release.  Caller must hold ``_LOCK``."""
    global _TIMER, _IDLE_DEADLINE, _IDLE_GENERATION
    _IDLE_GENERATION += 1
    if _TIMER is not None:
        try:
            _TIMER.cancel()
        except Exception:
            pass
        _TIMER = None
    _IDLE_DEADLINE = None


def _arm_locked() -> None:
    """Arm or extend the single idle timer.  Caller must hold ``_LOCK``."""
    global _TIMER, _IDLE_DEADLINE, _IDLE_GENERATION
    _IDLE_DEADLINE = time.monotonic() + _IDLE_SECONDS
    if _TIMER is not None:
        return
    generation = _IDLE_GENERATION

    def _expire() -> None:
        global _TIMER, _IDLE_DEADLINE
        with _LOCK:
            if generation != _IDLE_GENERATION:
                return
            _TIMER = None
            if _ACTIVE > 0:
                # A recognition is running; its completion re-arms.
                return
            remaining = (_IDLE_DEADLINE or 0.0) - time.monotonic()
            if remaining > 0:
                # Fired early because reuse extended the deadline.
                try:
                    timer = threading.Timer(remaining, _expire)
                    timer.daemon = True
                    _TIMER = timer
                    timer.start()
                except Exception:
                    _TIMER = None
                return
            _ENGINES.clear()
            _IDLE_DEADLINE = None

    try:
        timer = threading.Timer(_IDLE_SECONDS, _expire)
        timer.daemon = True
        _TIMER = timer
        timer.start()
    except Exception:
        # A timer failure must not lose a completed recognition.
        _TIMER = None


def _engine(language: str):
    key = _engine_key(language)
    with _LOCK:
        engine = _ENGINES.get(key)
        if engine is None:
            engine = _new_engine(language)
            _ENGINES[key] = engine
        return engine


def rapid_available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def recognize_with_rapid(image, language: str = "ch") -> list[str]:
    """Recognize one frame given as a path or an in-memory image array.

    Returns the recognized text lines in engine order.
    """
    global _ACTIVE
    engine = _engine(language)
    with _LOCK:
        _ACTIVE += 1
    try:
        result = engine(str(image) if isinstance(image, (str, Path)) else image)
    finally:
        with _LOCK:
            _ACTIVE -= 1
            if _ACTIVE == 0 and _ENGINES:
                _arm_locked()
    txts = getattr(result, "txts", None)
    if txts is not None:
        return [str(text).strip() for text in txts if str(text).strip()]
    rows = result[0] if isinstance(result, tuple) and result else result
    texts: list[str] = []
    for item in rows or []:
        if item and len(item) >= 2 and str(item[1]).strip():
            texts.append(str(item[1]).strip())
    return texts
