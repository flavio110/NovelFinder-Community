"""Validate reusable prepared chapter content by its recorded fingerprint."""
from __future__ import annotations
from hashlib import sha256

def reusable_chapter(chapter: dict) -> bool:
    text = str(chapter.get("text") or "")
    expected = str(chapter.get("text_sha256") or "")
    return bool(text.strip() and expected and sha256(text.encode("utf-8")).hexdigest() == expected and not chapter.get("blocked") and not chapter.get("truncated"))
