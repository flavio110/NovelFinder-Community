"""Safe merge helpers for resumable Books manifests and search checkpoints."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from novelfinder.services.books_reuse_a1 import reusable_chapter
from novelfinder.services.books_source_scope_a1 import candidate_matches


def load_json_object(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    if not target.is_file():
        return {}
    try:
        value = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def reusable_chapters_by_number(manifest: dict[str, Any]) -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = {}
    candidates: list[dict[str, Any]] = []
    hash_counts: dict[str, int] = {}
    chapters = manifest.get("chapters", [])
    if not isinstance(chapters, list):
        return result
    for chapter in chapters:
        if not isinstance(chapter, dict) or not reusable_chapter(chapter):
            continue
        candidates.append(chapter)
        digest = str(chapter.get("text_sha256") or "")
        hash_counts[digest] = hash_counts.get(digest, 0) + 1
    source_url = str(manifest.get("source_url") or manifest.get("canonical_url") or "")
    for chapter in candidates:
        number = chapter.get("chapter_number")
        digest = str(chapter.get("text_sha256") or "")
        url = str(chapter.get("url") or "")
        if hash_counts.get(digest, 0) != 1:
            continue
        if source_url and url and not candidate_matches(source_url=source_url, candidate_url=url, candidate_title=str(chapter.get("title") or ""), chapter_number=int(number or 0)):
            continue
        if isinstance(number, int) and number > 0:
            result[number] = dict(chapter)
    return result


def merge_chapters(previous_manifest: dict[str, Any], new_chapters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged = reusable_chapters_by_number(previous_manifest)
    for chapter in new_chapters:
        if isinstance(chapter, dict) and reusable_chapter(chapter):
            number = chapter.get("chapter_number")
            if isinstance(number, int) and number > 0:
                merged[number] = dict(chapter)
    return [merged[number] for number in sorted(merged)]


def merge_search_results(previous: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[int, dict[str, Any]] = {}
    for item in [*previous, *new]:
        if not isinstance(item, dict):
            continue
        try:
            number = int(item.get("chapter_number"))
        except (TypeError, ValueError):
            continue
        old = merged.get(number)
        if old is None or (not old.get("results") and item.get("results")):
            merged[number] = dict(item)
    return [merged[number] for number in sorted(merged)]
