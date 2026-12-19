"""Plan only the chapter work still needed; never repeats valid chapters."""
from __future__ import annotations
from typing import Any

VERSION = "author-chapter-recovery-a1"

def plan_recovery(*, manifest: dict[str, Any]) -> dict[str, Any]:
    required = sorted({int(x) for x in manifest.get("required_chapters", []) if str(x).isdigit()})
    chapters = manifest.get("chapters") if isinstance(manifest.get("chapters"), list) else []
    valid: set[int] = set()
    for chapter in chapters:
        if not isinstance(chapter, dict):
            continue
        n = chapter.get("chapter_number")
        if isinstance(n, int) and n > 0 and str(chapter.get("text") or "").strip() and not chapter.get("blocked") and not chapter.get("truncated"):
            valid.add(n)
    pending = [n for n in required if n not in valid]
    return {"version": VERSION, "required": required, "already_valid": sorted(valid & set(required)), "pending": pending, "reuse_count": len(valid & set(required))}
