"""Deterministic gap/conflict detection before semantic repair."""
from __future__ import annotations
from hashlib import sha256
from typing import Any

def detect_gaps(*, manifest: dict[str, Any]) -> dict[str, Any]:
    chapters = [c for c in manifest.get("chapters", []) if isinstance(c, dict)]
    numbers = [int(c.get("chapter_number")) for c in chapters if str(c.get("chapter_number", "")).isdigit()]
    issues: list[dict[str, Any]] = []
    seen: dict[int, dict[str, Any]] = {}
    hashes: dict[str, int] = {}
    for chapter in chapters:
        n = chapter.get("chapter_number")
        if isinstance(n, int) and n in seen:
            issues.append({"type": "Duplicate Gap", "chapter": n, "evidence": "duplicate chapter_number"})
        elif isinstance(n, int):
            seen[n] = chapter
        text = str(chapter.get("text") or "").strip()
        digest = str(chapter.get("text_sha256") or (sha256(text.encode()).hexdigest() if text else ""))
        if digest:
            if digest in hashes:
                issues.append({"type": "Duplicate Gap", "chapter": n, "evidence": "identical text hash", "other_chapter": hashes[digest]})
            else:
                hashes[digest] = n
        if not text:
            issues.append({"type": "Acquisition Gap", "chapter": n, "evidence": "empty text"})
        if chapter.get("blocked") or chapter.get("truncated"):
            issues.append({"type": "Acquisition Gap", "chapter": n, "evidence": "blocked or truncated"})
    required = sorted({int(x) for x in manifest.get("required_chapters", []) if str(x).isdigit()})
    missing = [n for n in required if n not in seen]
    for n in missing:
        issues.append({"type": "Structural Gap", "chapter": n, "evidence": "required chapter absent"})
    if numbers and numbers != sorted(numbers):
        issues.append({"type": "Ordering Gap", "evidence": "chapter order differs from numeric order"})
    return {"version": "author-gap-detector-a1", "chapter_count": len(chapters),
            "issues": issues, "issue_count": len(issues),
            "recoverable_first": [i for i in issues if i["type"] in {"Structural Gap", "Acquisition Gap", "Duplicate Gap"}]}
