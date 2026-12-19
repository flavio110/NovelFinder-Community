from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


def build_chapter_index(
    *, pages: list[dict[str, Any]], matches: list[dict[str, Any]], database_path: Path
) -> dict[str, Any]:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    by_url = {str(item.get("url") or item.get("canonical_url") or ""): item for item in pages}
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("DROP TABLE IF EXISTS chapters")
        connection.execute(
            "CREATE TABLE chapters (chapter_number INTEGER, title TEXT, url TEXT PRIMARY KEY, text TEXT, matched_terms TEXT, score INTEGER)"
        )
        try:
            connection.execute("DROP TABLE IF EXISTS chapters_fts")
            connection.execute("CREATE VIRTUAL TABLE chapters_fts USING fts5(title, text, url UNINDEXED)")
            fts = True
        except sqlite3.OperationalError:
            fts = False
        inserted = 0
        for match in matches:
            url = str(match.get("url") or "")
            page = by_url.get(url) or {}
            title = str(match.get("page_title") or page.get("title") or "")
            text = str(page.get("text") or "")[:120000]
            connection.execute(
                "INSERT OR REPLACE INTO chapters VALUES (?, ?, ?, ?, ?, ?)",
                (match.get("chapter_number"), title, url, text,
                 json.dumps(match.get("matched_terms") or [], ensure_ascii=False),
                 int(match.get("score") or 0)),
            )
            if fts:
                connection.execute("INSERT INTO chapters_fts(title, text, url) VALUES (?, ?, ?)", (title, text, url))
            inserted += 1
        connection.commit()
        return {"path": str(database_path), "chapter_count": inserted, "fts5": fts, "version": "0.9.1"}
    finally:
        connection.close()
