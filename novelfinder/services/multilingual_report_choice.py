"""Pick the multilingual report the UI should show.

The Streamlit session keeps a copy of the multilingual report from the last
in-page run. A job finished on the durable server (or by another session)
rewrites the report on disk, but the old session copy used to win forever, so
the publication panel kept showing "erro de execução" / "Interrompido" for
languages that were already complete on disk (NF-DUB-STALL, 2026-11-19).

The newer report wins by its own ``updated_at``; on a tie or when a timestamp
is missing on the session side, the durable disk copy wins.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Optional

_REPORT_NAME = "multilingual_report.json"
_CACHE_LIMIT = 8
_cache: dict[str, tuple[int, int, dict[str, Any]]] = {}


def _parse_updated_at(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    for parser in (
        lambda raw: datetime.fromisoformat(raw),
        lambda raw: datetime.strptime(raw, "%Y-%m-%dT%H:%M:%S%z"),
    ):
        try:
            parsed = parser(text)
        except (TypeError, ValueError):
            continue
        if parsed.tzinfo is None:
            parsed = parsed.astimezone()
        return parsed
    return None


def load_disk_report_cached(directory: Path) -> dict[str, Any]:
    """The persisted report, re-read only when the file changes."""
    from novelfinder.services.automatic_multilingual import load_automatic_multilingual_report

    directory = Path(directory)
    path = directory / _REPORT_NAME
    try:
        stat = path.stat()
    except OSError:
        _cache.pop(str(path), None)
        return load_automatic_multilingual_report(directory) or {}
    key = str(path)
    cached = _cache.get(key)
    if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
        return cached[2]
    report = load_automatic_multilingual_report(directory) or {}
    if key in _cache:
        _cache.pop(key)
    elif len(_cache) >= _CACHE_LIMIT:
        # Reports are small, but project paths are unbounded over a long
        # session; keep only the most recently used ones.
        _cache.pop(next(iter(_cache)), None)
    _cache[key] = (stat.st_mtime_ns, stat.st_size, report)
    return report


def freshest_multilingual_report(session_copy: Any, directory: Path) -> dict[str, Any]:
    """The newer of the session copy and the durable report on disk."""
    disk = load_disk_report_cached(directory)
    if not isinstance(session_copy, dict) or not session_copy:
        return disk
    if not isinstance(disk, dict) or not disk:
        return session_copy
    disk_at = _parse_updated_at(disk.get("updated_at"))
    if disk_at is None:
        return session_copy
    session_at = _parse_updated_at(session_copy.get("updated_at"))
    if session_at is None or disk_at >= session_at:
        return disk
    return session_copy
