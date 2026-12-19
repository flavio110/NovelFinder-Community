"""Local, SQLite-backed memory of verified translations, remembered facts
(characters/chapters/voices), user corrections, and adaptive-service outcome
feedback — grouped per "work" (novel/series) so a later episode of the same
work can reuse what a human already confirmed."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Optional

from novelfinder.core.db.connection import open_connection, transaction
from novelfinder.services.safe_io import atomic_write_json


def work_key_from_result(result: Optional[dict[str, Any]]) -> str:
    if not isinstance(result, dict):
        return "unknown_work"
    verification = result.get("_verification") or {}
    top_candidate = verification.get("top_candidate") or {}
    identification = result.get("identification") or {}
    name = (
        top_candidate.get("title")
        or top_candidate.get("name")
        or identification.get("title")
        or identification.get("name")
        or result.get("title")
        or ""
    )
    name = str(name or "").strip()
    if not name:
        return "unknown_work"
    slug = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
    return slug or "unknown_work"


class EvolutionaryMemory:
    def __init__(self, database_path: Path) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = open_connection(self.path)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS translations ("
            "work_key TEXT, source_language TEXT, target_language TEXT, source_text TEXT, "
            "translated_text TEXT, engine TEXT, confidence REAL, verified INTEGER, status TEXT, "
            "updated_at REAL, PRIMARY KEY (work_key, source_language, target_language, source_text))"
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS facts ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, work_key TEXT, kind TEXT, name TEXT, "
            "aliases_json TEXT, confidence REAL, verified INTEGER, source TEXT, updated_at REAL)"
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS corrections ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, original_text TEXT, corrected_text TEXT, "
            "work_key TEXT, context_json TEXT, created_at REAL)"
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS service_outcomes ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, service TEXT, used INTEGER, successful INTEGER, "
            "context_key TEXT, confidence_before REAL, confidence_after REAL, elapsed_seconds REAL, "
            "details_json TEXT, created_at REAL)"
        )
        self._conn.commit()

    # -- translation memory --------------------------------------------------

    def lookup_translations(
        self, texts: list[str], *, source_language: str, target_language: str, work_key: str
    ) -> dict[str, str]:
        if not texts:
            return {}
        placeholders = ",".join("?" for _ in texts)
        rows = self._conn.execute(
            f"SELECT source_text, translated_text FROM translations WHERE work_key=? AND source_language=? "
            f"AND target_language=? AND source_text IN ({placeholders})",
            (work_key, source_language, target_language, *texts),
        ).fetchall()
        return {row["source_text"]: row["translated_text"] for row in rows}

    def ingest_translation_segments(
        self, segments: list[Any], *, source_language: str, target_language: str, work_key: str, engine: str
    ) -> int:
        now = time.time()
        count = 0
        with transaction(self._conn):
            for segment in segments:
                if isinstance(segment, dict):
                    source_text = segment.get("text")
                    translated_text = segment.get("translated_text")
                else:
                    source_text = getattr(segment, "text", None)
                    translated_text = getattr(segment, "translated_text", None)
                if not source_text or not translated_text:
                    continue
                self._conn.execute(
                    "INSERT INTO translations (work_key, source_language, target_language, source_text, "
                    "translated_text, engine, confidence, verified, status, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(work_key, source_language, target_language, source_text) DO UPDATE SET "
                    "translated_text=excluded.translated_text, engine=excluded.engine, updated_at=excluded.updated_at",
                    (work_key, source_language, target_language, source_text, translated_text, engine, 0.8, 0, "translated", now),
                )
                count += 1
        return count

    def remember_translation(
        self,
        *,
        source_text: str,
        translated_text: str,
        source_language: str,
        target_language: str,
        work_key: str,
        confidence: float,
        verified: bool,
        engine: str,
        status: str,
    ) -> None:
        now = time.time()
        with transaction(self._conn):
            self._conn.execute(
                "INSERT INTO translations (work_key, source_language, target_language, source_text, "
                "translated_text, engine, confidence, verified, status, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(work_key, source_language, target_language, source_text) DO UPDATE SET "
                "translated_text=excluded.translated_text, confidence=excluded.confidence, "
                "verified=excluded.verified, status=excluded.status, updated_at=excluded.updated_at",
                (
                    work_key, source_language, target_language, source_text, translated_text, engine,
                    float(confidence), int(bool(verified)), status, now,
                ),
            )

    # -- facts / corrections --------------------------------------------------

    def remember_fact(
        self, *, kind: str, name: str, aliases: list[str], confidence: float, verified: bool, work_key: str, source: str
    ) -> None:
        now = time.time()
        with transaction(self._conn):
            self._conn.execute(
                "INSERT INTO facts (work_key, kind, name, aliases_json, confidence, verified, source, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (work_key, kind, name, json.dumps(list(aliases or []), ensure_ascii=False), float(confidence), int(bool(verified)), source, now),
            )

    def add_correction(self, *, kind: str, original_text: str, corrected_text: str, work_key: str, context: dict[str, Any]) -> None:
        now = time.time()
        with transaction(self._conn):
            self._conn.execute(
                "INSERT INTO corrections (kind, original_text, corrected_text, work_key, context_json, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (kind, original_text, corrected_text, work_key, json.dumps(context or {}, default=str), now),
            )

    def ingest_analysis_result(self, result: dict[str, Any], source: str) -> dict[str, Any]:
        return {"ingested": True, "source": source, "identified": bool((result or {}).get("identified"))}

    def record_service_outcome(
        self,
        *,
        service: str,
        used: bool,
        successful: bool,
        context_key: str,
        confidence_before: float,
        confidence_after: float,
        elapsed_seconds: Optional[float] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        now = time.time()
        with transaction(self._conn):
            self._conn.execute(
                "INSERT INTO service_outcomes (service, used, successful, context_key, confidence_before, "
                "confidence_after, elapsed_seconds, details_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    service, int(bool(used)), int(bool(successful)), context_key, float(confidence_before),
                    float(confidence_after), elapsed_seconds, json.dumps(details or {}, default=str), now,
                ),
            )

    def recent_service_success_rate(self, service: str, *, limit: int = 20) -> Optional[float]:
        """Fraction of the last *limit* recorded uses of *service* that were
        successful; None when there is no usage history yet (adaptive
        decisions should fall back to their own signal-based heuristic)."""
        rows = self._conn.execute(
            "SELECT successful FROM service_outcomes WHERE service=? AND used=1 "
            "ORDER BY created_at DESC LIMIT ?",
            (service, int(limit)),
        ).fetchall()
        if not rows:
            return None
        return sum(int(row["successful"]) for row in rows) / len(rows)

    # -- reporting --------------------------------------------------------------

    def summary(self) -> dict[str, Any]:
        translations = self._conn.execute("SELECT COUNT(*) AS c FROM translations").fetchone()["c"]
        verified_translations = self._conn.execute("SELECT COUNT(*) AS c FROM translations WHERE verified=1").fetchone()["c"]
        facts = self._conn.execute("SELECT COUNT(*) AS c FROM facts").fetchone()["c"]
        user_corrections = self._conn.execute("SELECT COUNT(*) AS c FROM corrections").fetchone()["c"]
        return {
            "translations": translations,
            "verified_translations": verified_translations,
            "facts": facts,
            "user_corrections": user_corrections,
            "training_examples": verified_translations,
        }

    def export_json(self, path: Path) -> None:
        data = {
            "translations": [dict(row) for row in self._conn.execute("SELECT * FROM translations").fetchall()],
            "facts": [dict(row) for row in self._conn.execute("SELECT * FROM facts").fetchall()],
            "corrections": [dict(row) for row in self._conn.execute("SELECT * FROM corrections").fetchall()],
            "summary": self.summary(),
        }
        atomic_write_json(Path(path), data, indent=2)

    def export_training_jsonl(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = self._conn.execute("SELECT * FROM translations WHERE verified=1").fetchall()
        with path.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(
                    json.dumps(
                        {
                            "source_text": row["source_text"],
                            "translated_text": row["translated_text"],
                            "source_language": row["source_language"],
                            "target_language": row["target_language"],
                            "work_key": row["work_key"],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
