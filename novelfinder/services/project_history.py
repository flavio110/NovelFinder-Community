"""Local project history: remembers past pipeline runs so a user can reopen
an analysis without repeating YouTube download, Whisper, OCR or research.

Storage is a single SQLite row per video_id holding the full artifacts blob
(the same shape ``PipelineArtifactsContract.to_dict()`` produces) plus a few
denormalised columns used for the history list UI.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from novelfinder.core.db.connection import open_connection


@dataclass
class HistoryEntry:
    video_id: str
    work_title: str
    analysis_version: str
    identified: bool
    confidence: float
    autonomous_rounds: int
    cycle_stage: str
    last_stage: str
    source_url: str
    media_available: bool
    restorable: bool
    publication_archived: bool
    needs_upgrade: bool


class ProjectHistoryStore:
    def __init__(self, database_path: Path, data_dir: Path, reports_dir: Path, current_version: str) -> None:
        self.database_path = Path(database_path)
        self.data_dir = Path(data_dir)
        self.reports_dir = Path(reports_dir)
        self.current_version = str(current_version)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = open_connection(self.database_path)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS project_history ("
            "video_id TEXT PRIMARY KEY, work_title TEXT, analysis_version TEXT, "
            "identified INTEGER, confidence REAL, autonomous_rounds INTEGER, "
            "cycle_stage TEXT, last_stage TEXT, source_url TEXT, "
            "artifacts_json TEXT, updated_at REAL)"
        )
        self._conn.commit()

    def _reconcile_archived_paths(self, video_id: str, artifacts: dict[str, Any]) -> dict[str, Any]:
        reconciled = dict(artifacts or {})
        current_result = Path(str(reconciled.get("result_json_path") or ""))
        if current_result.is_file():
            return reconciled
        archive_dir = self.data_dir / "youtube_archives" / str(video_id)
        archived_result = archive_dir / "result.json"
        if archived_result.is_file():
            reconciled["result_json_path"] = str(archived_result)
            archived_report = archive_dir / "report.html"
            if archived_report.is_file():
                reconciled["report_html_path"] = str(archived_report)
            reconciled["publication_archive_dir"] = str(archive_dir)
            publication_record = archive_dir / "publication_record.json"
            if publication_record.is_file():
                reconciled["publication_record_path"] = str(publication_record)
        return reconciled

    def remember(self, artifacts: dict[str, Any], reason: str = "") -> None:
        video = artifacts.get("video") or {}
        video_id = str(video.get("video_id") or "").strip()
        if not video_id:
            raise ValueError("artifacts is missing video.video_id")
        result = artifacts.get("result") or {}
        work_title = str(
            result.get("title") or result.get("work_title") or video.get("title") or "Projeto sem título"
        )
        self._conn.execute(
            "INSERT INTO project_history (video_id, work_title, analysis_version, identified, "
            "confidence, autonomous_rounds, cycle_stage, last_stage, source_url, artifacts_json, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(video_id) DO UPDATE SET work_title=excluded.work_title, "
            "analysis_version=excluded.analysis_version, identified=excluded.identified, "
            "confidence=excluded.confidence, autonomous_rounds=excluded.autonomous_rounds, "
            "cycle_stage=excluded.cycle_stage, last_stage=excluded.last_stage, "
            "source_url=excluded.source_url, artifacts_json=excluded.artifacts_json, "
            "updated_at=excluded.updated_at",
            (
                video_id,
                work_title,
                self.current_version,
                1 if result.get("identified") else 0,
                float(result.get("confidence") or 0),
                int(result.get("autonomous_rounds") or 0),
                str(result.get("cycle_stage") or ""),
                str(result.get("last_stage") or reason or ""),
                str(video.get("source_url") or ""),
                json.dumps(artifacts, default=str),
                time.time(),
            ),
        )
        self._conn.commit()

    def list_recent(self, limit: int = 60) -> list[HistoryEntry]:
        rows = self._conn.execute(
            "SELECT * FROM project_history ORDER BY updated_at DESC LIMIT ?", (limit,)
        ).fetchall()
        entries: list[HistoryEntry] = []
        for row in rows:
            try:
                artifacts = json.loads(row["artifacts_json"] or "{}")
            except Exception:
                artifacts = {}
            artifacts = self._reconcile_archived_paths(str(row["video_id"]), artifacts)
            video_path = str((artifacts.get("video") or {}).get("video_path") or "")
            result_json_path = str(artifacts.get("result_json_path") or "")
            restorable = bool(result_json_path and Path(result_json_path).is_file())
            media_available = bool(video_path and Path(video_path).is_file())
            publication_archived = bool((self.data_dir / "youtube_archives" / str(row["video_id"]) / "publication_record.json").is_file())
            entries.append(
                HistoryEntry(
                    video_id=row["video_id"],
                    work_title=row["work_title"],
                    analysis_version=row["analysis_version"],
                    identified=bool(row["identified"]),
                    confidence=row["confidence"] or 0,
                    autonomous_rounds=row["autonomous_rounds"] or 0,
                    cycle_stage=row["cycle_stage"] or "",
                    last_stage=row["last_stage"] or "",
                    source_url=row["source_url"] or "",
                    media_available=media_available,
                    restorable=restorable,
                    publication_archived=publication_archived,
                    needs_upgrade=(row["analysis_version"] != self.current_version),
                )
            )
        return entries

    def restore(self, entry: HistoryEntry) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT artifacts_json FROM project_history WHERE video_id=?", (entry.video_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"No history entry for video_id={entry.video_id}")
        artifacts = json.loads(row["artifacts_json"] or "{}")
        return self._reconcile_archived_paths(entry.video_id, artifacts)
