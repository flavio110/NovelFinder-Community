"""Canonical source identity for app.py's URL-change guard.

Delegates to the pipeline's own id scheme so the guard and the analysis
folder always agree: the 11-char id for YouTube, a path hash for local
files, and — for other platforms — the id recorded by a previous analysis
of that exact URL ("" before the first analysis, which skips the guard).
"""
from __future__ import annotations


def source_canonical_id_hint(source: str) -> str:
    from novelfinder.pipeline.runner import _resolve_known_video_id

    return _resolve_known_video_id(str(source or ""))
