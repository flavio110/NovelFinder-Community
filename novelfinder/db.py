from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any


class AnalysisDatabase:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS analyses (
                    video_id TEXT PRIMARY KEY,
                    source_url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    model TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    report_html_path TEXT NOT NULL,
                    transcript_path TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    def get(self, video_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM analyses WHERE video_id = ?", (video_id,)
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["result"] = json.loads(data.pop("result_json"))
        return data

    def list_recent(self, limit: int = 1) -> list[dict[str, Any]]:
        """Return recent analyses without trusting a broken row.

        Older NovelFinder releases already stored enough information to reopen
        an analysis, but the UI had no way to list it.  A single malformed JSON
        row must not hide all the other projects, so rows are decoded one by
        one and damaged rows are reported with an empty result.
        """

        safe_limit = policy_dynamic_value('dyn_501cbf8d5a497f98682cbcfb', max(1, min(500, int(limit or 50))))
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                """
                SELECT * FROM analyses
                ORDER BY datetime(created_at) DESC, rowid DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        output: list[dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            raw_result = data.pop("result_json", "{}")
            try:
                decoded = json.loads(raw_result)
            except (TypeError, ValueError):
                decoded = {}
                data["history_error"] = "result_json_invalid"
            data["result"] = decoded if isinstance(decoded, dict) else {}
            output.append(data)
        return output

    def latest(self) -> dict[str, Any] | None:
        rows = self.list_recent(limit=1)
        return rows[0] if rows else None

    def save(self, *, video_id: str, source_url: str, title: str, model: str,
             result: dict[str, Any], report_html_path: Path, transcript_path: Path) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO analyses (
                    video_id, source_url, title, model, result_json,
                    report_html_path, transcript_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_id) DO UPDATE SET
                    source_url = excluded.source_url,
                    title = excluded.title,
                    model = excluded.model,
                    result_json = excluded.result_json,
                    report_html_path = excluded.report_html_path,
                    transcript_path = excluded.transcript_path,
                    created_at = CURRENT_TIMESTAMP
                """,
                (video_id, source_url, title, model,
                 json.dumps(result, ensure_ascii=False),
                 str(report_html_path), str(transcript_path)),
            )
