from __future__ import annotations

from typing import Any, MutableMapping


def youtube_metadata_widget_keys(video_id: str) -> tuple[str, ...]:
    return (
        f"youtube_title_pt_editorial_v5_{video_id}",
        f"youtube_title_en_editorial_v5_{video_id}",
        f"youtube_title_zh_editorial_v5_{video_id}",
        f"youtube_description_pt_editorial_v3_{video_id}",
        f"youtube_description_en_editorial_v3_{video_id}",
        f"youtube_description_zh_editorial_v3_{video_id}",
        f"youtube_tags_editorial_v3_{video_id}",
    )


def _youtube_metadata_widget_values(metadata: Any) -> tuple[str, ...]:
    localizations = getattr(metadata, "localizations", {}) or {}
    english = localizations.get("en-US") or localizations.get("en") or {}
    chinese = localizations.get("zh-Hans") or {}
    return (
        str(getattr(metadata, "title", "") or ""),
        str(english.get("title") or ""),
        str(chinese.get("title") or ""),
        str(getattr(metadata, "description", "") or ""),
        str(english.get("description") or ""),
        str(chinese.get("description") or ""),
        ", ".join(str(tag) for tag in (getattr(metadata, "tags", []) or [])),
    )


def ensure_youtube_metadata_editor_state(
    session_state: MutableMapping[str, Any], video_id: str, metadata: Any
) -> None:
    """Initialize missing editor values without replacing the user's edits."""
    for key, value in zip(
        youtube_metadata_widget_keys(video_id),
        _youtube_metadata_widget_values(metadata),
    ):
        session_state.setdefault(key, value)


def sync_youtube_metadata_editor_state(
    session_state: MutableMapping[str, Any], video_id: str, metadata: Any
) -> None:
    """Replace stale editor values before Streamlit creates the widgets."""
    for key, value in zip(
        youtube_metadata_widget_keys(video_id),
        _youtube_metadata_widget_values(metadata),
    ):
        session_state[key] = value
