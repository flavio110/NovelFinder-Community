"""Bounded, process-local async jobs for human-triggered study suggestions.

The task manager never persists suggested text or approves any study segment.
"""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from threading import Lock
from time import monotonic
from pathlib import Path
from .study_review_suggestion import suggest_study_portuguese

_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="novelfinder-study-review")
_LOCK = Lock()
_TASKS: dict[str, tuple[Future, float]] = {}
MAX_AGE = 600.0


def _key(source_sha256: str, row_index: int) -> str:
    if len(source_sha256) != 64 or not all(x in "0123456789abcdef" for x in source_sha256):
        raise ValueError("INVALID_STUDY_SUGGESTION_HASH")
    if type(row_index) is not int or not 0 <= row_index < 5000:
        raise ValueError("INVALID_STUDY_SUGGESTION_ROW")
    return f"{source_sha256}:{row_index}"


def _prune(now: float):
    for key, (job, created) in list(_TASKS.items()):
        if job.done() and now - created > MAX_AGE:
            _TASKS.pop(key, None)


def launch_study_suggestion(root, *, source_path, source_sha256, row_index, translator=None):
    """Never enqueue again while the same exact example is in flight."""
    key = _key(source_sha256, row_index)
    # Verify candidate path/hash at launch instead of relying solely on worker.
    from .language_study_human_review import _source
    _, digest, rows = _source(root, source_path)
    if digest != source_sha256 or not 0 <= row_index < len(rows):
        raise ValueError("STUDY_SUGGESTION_SOURCE_CHANGED")
    now = monotonic()
    with _LOCK:
        _prune(now)
        item = _TASKS.get(key)
        if item is not None:
            if item[0].done():
                try:
                    item[0].result()
                except Exception:
                    _TASKS.pop(key, None)
                else:
                    return {"state": "ready", "key": key}
            else:
                return {"state": "running", "key": key}
        if sum(not future.done() for future, _ in _TASKS.values()) >= 1:
            return {"state": "busy", "key": key}
        future = _POOL.submit(
            suggest_study_portuguese, Path(root),
            source_path=source_path, source_sha256=source_sha256,
            row_index=row_index, translator=translator,
        )
        _TASKS[key] = (future, now)
    return {"state": "running", "key": key}


def study_suggestion_status(*, source_sha256, row_index, root=None, source_path=None):
    key = _key(source_sha256, row_index)
    with _LOCK:
        _prune(monotonic())
        item = _TASKS.get(key)
    if item is None:
        return {"state": "absent"}
    future, _ = item
    if not future.done():
        return {"state": "running"}
    try:
        suggestion = future.result()
    except Exception as exc:
        return {"state": "failed", "reason": type(exc).__name__}
    if suggestion.get("source_sha256") != source_sha256 or suggestion.get("row_index") != row_index:
        return {"state": "failed", "reason": "STUDY_SUGGESTION_RESULT_MISMATCH"}
    if root is not None and source_path is not None:
        try:
            from .language_study_human_review import _source
            _path, digest, rows = _source(root, source_path)
            if digest != source_sha256 or not 0 <= row_index < len(rows):
                raise ValueError("STUDY_SUGGESTION_STALE")
        except (OSError, ValueError, TypeError):
            return {"state": "failed", "reason": "STUDY_SUGGESTION_SOURCE_CHANGED"}
    return {"state": "ready", "result": suggestion}
