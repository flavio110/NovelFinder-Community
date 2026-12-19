"""Approved, local terminology memory for translation prompts (no auto-learning)."""
from __future__ import annotations

import sqlite3
from pathlib import Path


def approved_terms(db_path: str | Path, *, source_language: str,
                   target_language: str, source_text: str, limit: int = 30) -> list[str]:
    """Retrieve only approved exact terms occurring in the current source."""
    path = Path(db_path)
    if not path.is_file() or not source_text or limit <= 0:
        return []
    try:
        uri = f"file:{path.resolve().as_posix()}?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=1) as con:
            rows = con.execute(
                "SELECT source_term, target_term FROM approved_terms "
                "WHERE source_language=? AND target_language=? AND approved=1 "
                "ORDER BY length(source_term) DESC, source_term LIMIT 2000",
                (source_language.casefold(), target_language.casefold()),
            ).fetchall()
    except (sqlite3.Error, OSError, ValueError):
        return []
    results = []
    for original, translated in rows:
        original, translated = str(original or "").strip(), str(translated or "").strip()
        if len(original) < 2 or not translated or "\n" in translated or "\r" in translated:
            continue
        if original in source_text:
            results.append(f"{original} = {translated}")
            if len(results) >= min(limit, 50):
                break
    return results


def approved_study_prompt_examples(root: str | Path, *, source_language: str,
                                   target_language: str, source_text: str,
                                   limit: int = 4) -> list[str]:
    """Optional, read-only examples with explicit human approval and source hash.

    Never applies examples directly or modifies translation checkpoints.
    """
    if not source_language.casefold().startswith("zh") or not source_text or limit <= 0:
        return []
    target = target_language.casefold()
    field = "portuguese" if target.startswith("pt") else "english" if target.startswith("en") else ""
    if not field:
        return []
    from novelfinder.services.language_study_human_review import approved_study_references
    try:
        records = approved_study_references(root)
    except (OSError, ValueError, TypeError):
        return []
    output = []
    for item in records:
        original = str(item.get("chinese") or "").strip()
        translation = str(item.get(field) or "").strip()
        if (not original or len(original) > 180 or not translation or len(translation) > 260
                or "\n" in original or "\n" in translation):
            continue
        if original in source_text:
            output.append(f"{original} = {translation}")
        if len(output) >= min(5, limit):
            break
    return output


def initialize_terminology_db(db_path: str | Path) -> None:
    """Explicit initialization only; never called during translation/read."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path, timeout=10) as con:
        con.execute(
            "CREATE TABLE IF NOT EXISTS approved_terms ("
            "source_language TEXT NOT NULL, target_language TEXT NOT NULL,"
            "source_term TEXT NOT NULL, target_term TEXT NOT NULL,"
            "approved INTEGER NOT NULL DEFAULT 0 CHECK(approved IN (0,1)),"
            "source_note TEXT NOT NULL DEFAULT '',"
            "PRIMARY KEY(source_language,target_language,source_term))"
        )
