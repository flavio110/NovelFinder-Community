"""Lazy download data and wake-latch helpers for the Streamlit UI.

Streamlit >= 1.64 executes a callable passed as ``download_button`` data
only when the user clicks, on a separate thread.  Passing ``path.read_bytes()``
instead reads the whole file (WAV/ZIP/report) into memory on every rerun,
even when nobody downloads anything.  ``lazy_file_download`` defers the read
to the click; rendering only stats the file through the caller checks that
already exist in app.py.

The wake latch decides whether a polling fragment may trigger a full-app
rerun.  The previous latch (5 s) was shorter than the fragment period
(10 s), so a ready wake file reran the whole app every 10 seconds forever.
Now the same wake signature reruns at most once per cooldown; a changed
signature (new run, new file content) reruns immediately.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

WAKE_RERUN_COOLDOWN_SECONDS = 300.0


def lazy_file_download(path: str | Path) -> Callable[[], bytes]:
    """Return a zero-arg callable that reads ``path`` only when invoked."""
    target = Path(path)

    def _read() -> bytes:
        return target.read_bytes()

    _read.__name__ = f"lazy_download_{target.name}"
    return _read


def wake_signature(payload: dict[str, Any], *, mtime_ns: int = 0, size: int = 0) -> str:
    """Stable signature of a wake payload plus its file identity."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"{digest}|{int(mtime_ns)}|{int(size)}"


def wake_rerun_decision(
    previous: Any,
    *,
    identity: str,
    signature: str,
    now: float,
    cooldown_seconds: float = WAKE_RERUN_COOLDOWN_SECONDS,
) -> tuple[bool, dict[str, Any]]:
    """Decide if a wake fragment may rerun the full app.

    Returns ``(should_rerun, latch_state_to_store)``.  A new identity or a
    changed signature reruns immediately; the same signature reruns only
    after ``cooldown_seconds`` so a wake the app could not consume yet is
    retried occasionally instead of every fragment tick.
    """
    state = previous if isinstance(previous, dict) else {}
    same = (
        str(state.get("identity") or "") == str(identity)
        and str(state.get("signature") or "") == str(signature)
    )
    last = float(state.get("attempted_at") or 0.0)
    if same and now - last < max(0.0, float(cooldown_seconds)):
        return False, state
    return True, {
        "identity": str(identity),
        "signature": str(signature),
        "attempted_at": float(now),
    }
