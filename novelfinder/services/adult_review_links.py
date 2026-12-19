"""'Referências para conferir antes de decidir' (app.py's review-queue panel):
surface only the URLs a review item already carries (a source page, a sample
audio URL, a permission reference) as clickable, labeled links — never a
search or a guess. An item with no URL of its own yields an empty list, which
the UI already treats as "no direct source" and warns the user about, rather
than this module inventing something to click.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

_URL_FIELD_LABELS = {
    "source_url": "Página de origem",
    "audio_url": "Amostra de áudio",
    "video_url": "Vídeo",
    "permission_reference": "Referência da autorização",
    "reference": "Referência",
    "url": "Link",
    "page_url": "Página",
    "license_url": "Licença",
}


def _looks_like_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = urlparse(value.strip())
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _candidate_fields(item: dict[str, Any]) -> list[tuple[str, str]]:
    """(field_name, url) pairs from the item's own top level and its nested
    payload dict, if any — never from summary/title/reason free text."""
    found: list[tuple[str, str]] = []
    for key, value in item.items():
        if _looks_like_url(value):
            found.append((key, value.strip()))
    payload = item.get("payload")
    if isinstance(payload, dict):
        for key, value in payload.items():
            if _looks_like_url(value):
                found.append((key, value.strip()))
    return found


def links_for_review_item(item: dict[str, Any], *, maximum: int = 8) -> list[dict[str, str]]:
    if not isinstance(item, dict):
        return []
    seen: set[str] = set()
    links: list[dict[str, str]] = []
    for field, url in _candidate_fields(item):
        if url in seen:
            continue
        seen.add(url)
        label = _URL_FIELD_LABELS.get(field, urlparse(url).netloc or "Abrir referência")
        links.append({"label": label, "url": url})
        if len(links) >= max(1, int(maximum)):
            break
    return links
