from __future__ import annotations
import re
from typing import Any

VERSION = "1.1.0-editorial-source-only"
_PLACEHOLDER = re.compile(r"^(?:[A-Za-z0-9_-]{11}|video(?: original)?|hist[oó]ria chinesa|chinese story|中文故事)$", re.I)

def usable_title(value: Any) -> bool:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return bool(text and not _PLACEHOLDER.fullmatch(text))

def fit_title(value: str, maximum: int = 100) -> str:
    text = re.sub(r"\s+", " ", value).strip()
    if len(text) <= maximum:
        return text
    shortened = text[:maximum]
    if " " in shortened and not text[maximum].isspace():
        shortened = shortened.rsplit(" ", 1)[0]
    return shortened.rstrip(" -–—:;,.!|，。")

def compose_title(title: str, *extras: str) -> str:
    """Keep optional suffixes whole instead of producing a trailing Film…."""
    output = fit_title(title)
    for extra in extras:
        extra = str(extra or "").strip()
        if extra and len(output) + 3 + len(extra) <= 100:
            output += " | " + extra
    return output

def grounded_title_candidates(timeline: list[dict[str, Any]], *, locale: str, fallback: str = "") -> dict[str, Any]:
    """Dialogue is not a synopsis and cannot safely become a publication title."""
    family = str(locale).replace("_", "-").casefold().split("-")[0]
    if usable_title(fallback):
        title = fit_title(str(fallback).strip())
        source = "source_title"
    else:
        title = {"pt": "História em vídeo", "en": "Story video", "zh": "故事视频"}.get(family, "Story video")
        source = "needs_editorial_title"
    return {"version": VERSION, "title": title, "candidates": [title], "evidence": [],
            "source": source, "requires_review": source != "source_title"}
