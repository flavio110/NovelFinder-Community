"""Register completed pipeline artifacts in project history without a browser.

Only a complete on-disk pipeline result can become a history entry.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any


def persist_durable_pipeline_history(
    artifacts: dict[str, Any], *, settings: Any = None, version: str = ""
) -> str:
    from novelfinder.services.project_history import ProjectHistoryStore

    if not isinstance(artifacts, dict):
        raise ValueError("PIPELINE_HISTORY_ARTIFACTS_INVALID")
    video = artifacts.get("video")
    if not isinstance(video, dict) or not str(video.get("video_id") or "").strip():
        raise ValueError("PIPELINE_HISTORY_VIDEO_ID_REQUIRED")
    for key, value in (
        ("source_video", video.get("video_path")),
        ("result", artifacts.get("result_json_path")),
        ("transcript", artifacts.get("transcript_path")),
    ):
        path_text = str(value or "").strip()
        if not path_text:
            raise ValueError("PIPELINE_HISTORY_MISSING_" + key)
        path = Path(path_text)
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError("PIPELINE_HISTORY_INVALID_" + key)
    if settings is None:
        from novelfinder.config import SETTINGS
        settings = SETTINGS
    if not version:
        from novelfinder.release import VERSION
        version = VERSION

    store = ProjectHistoryStore(
        database_path=settings.database_path,
        data_dir=settings.data_dir,
        reports_dir=settings.reports_dir,
        current_version=version,
    )
    try:
        store.remember(artifacts, reason="durable_pipeline_complete")
    finally:
        store._conn.close()
    return str(video["video_id"])
