from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any


_DIAGNOSTICS_LIMIT = 20_000
_DIAGNOSTICS_ENCODER = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _diagnostics_summary(data: dict[str, Any]) -> dict[str, Any]:
    """Keep bounded progress and resource signals, never per-segment details."""
    def fields(source: dict[str, Any], labels: str, metrics: str) -> dict[str, Any]:
        result = {}
        for key in labels.split():
            value = source.get(key)
            if isinstance(value, str):
                result[key] = value[:180].encode("utf-8", "replace").decode("utf-8")
        for key in metrics.split():
            value = source.get(key)
            if isinstance(value, int) and value.bit_length() <= 64:
                result[key] = value
            elif isinstance(value, float) and math.isfinite(value):
                result[key] = value
        return result

    summary = fields(
        data,
        "status translation_status translation_decision pause_reason translation_resource_pause_reason mode",
        "translation_resource_paused checkpoint_preserved resume_available safe_for_full_dubbing "
        "translated_count pending_review_count eligible_segment_count pending_count accepted_count "
        "rejected_count blocking_review_count needs_review_count warning_review_count coverage_percent "
        "excluded_source_count new_segments_translated original_fallback_count dubbable_count error_count "
        "automatic_repair_accepted_count automatic_repair_rejected_count checkpoint_used "
        "paused_due_to_provider_failures",
    )
    summary["diagnostics_truncated"] = True
    judge = data.get("semantic_judge")
    if isinstance(judge, dict):
        summary["semantic_judge"] = fields(
            judge, "status resource_pause_reason",
            "resource_paused deferred_by_resource_count circuit_open batches fallback_single_count "
            "error_count unique_candidates_judged cached_candidate_reuses accepted_verdicts "
            "rejected_verdicts next_batch_rows timeout_batch_count timeout_single_count "
            "server_error_batch_count server_error_single_count format_error_count other_error_count "
            "batch_size_reductions batch_size_increases",
        )
    repair = data.get("automatic_repair")
    if isinstance(repair, dict):
        saved = fields(
            repair, "decision",
            "unjudged_count judge_rejudge_rounds semantic_judge_accepted_count "
            "semantic_judge_rejected_count online_deferred_count",
        )
        providers = repair.get("accepted_by_provider")
        if isinstance(providers, dict):
            saved["accepted_by_provider"] = fields(
                providers, "",
                "ollama_local m2m100_local argos_local youtube_translated_captions mymemory_free_anonymous "
                "libretranslate_public_free microsoft_translator_free_f0 deepl_api_free_existing",
            )
        summary["automatic_repair"] = saved
    return summary


def _serialize_diagnostics(diagnostics: dict[str, Any]) -> str:
    """Stop at the budget instead of slicing JSON in the middle of a value."""
    data = {key: value for key, value in diagnostics.items() if key != "errors"}
    remaining = _DIAGNOSTICS_LIMIT
    parts = []
    try:
        for part in _DIAGNOSTICS_ENCODER.iterencode(data):
            remaining -= len(part)
            if remaining < 0:
                break
            parts.append(part)
        else:
            payload = "".join(parts)
            payload.encode("utf-8")  # SQLite requires valid UTF-8.
            return payload
    except (TypeError, ValueError, RecursionError):
        # An invalid optional metric must not prevent the status update.
        pass
    return _DIAGNOSTICS_ENCODER.encode(_diagnostics_summary(data))


class TranslationStore:
    """Transactional per-segment translation checkpoint store.

    JSON checkpoints are still emitted for backwards compatibility, but this store
    is the primary incremental checkpoint for v0.9.5.0. It avoids rewriting a huge
    JSON document after every batch on multi-hour videos.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._known_rows: dict[str, dict[int, tuple[str, str, str]]] = {}
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute("PRAGMA busy_timeout=30000")
        except sqlite3.DatabaseError:
            pass
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS translation_runs (
                    fingerprint TEXT PRIMARY KEY,
                    source_language TEXT NOT NULL,
                    target_language TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'running',
                    diagnostics_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS translation_segments (
                    fingerprint TEXT NOT NULL,
                    segment_id INTEGER NOT NULL,
                    source_hash TEXT NOT NULL,
                    source_text TEXT NOT NULL,
                    translated_text TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (fingerprint, segment_id)
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_translation_segments_source_hash
                ON translation_segments(source_hash)
                """
            )

    @staticmethod
    def source_hash(text: str) -> str:
        return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()

    def begin_run(self, *, fingerprint: str, source_language: str, target_language: str) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO translation_runs (
                    fingerprint, source_language, target_language, status
                ) VALUES (?, ?, ?, 'running')
                ON CONFLICT(fingerprint) DO UPDATE SET
                    source_language=excluded.source_language,
                    target_language=excluded.target_language,
                    status='running',
                    updated_at=CURRENT_TIMESTAMP
                """,
                (fingerprint, source_language, target_language),
            )

    def load(self, fingerprint: str) -> tuple[dict[int, str], dict[int, str]]:
        translations: dict[int, str] = {}
        statuses: dict[int, str] = {}
        known: dict[int, tuple[str, str, str]] = {}
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                """
                SELECT segment_id, source_hash, translated_text, status
                FROM translation_segments
                WHERE fingerprint = ?
                ORDER BY segment_id
                """,
                (fingerprint,),
            )
            for row in rows:
                identifier = int(row["segment_id"])
                text = str(row["translated_text"] or "").strip()
                status = str(row["status"] or "translated")
                known[identifier] = (
                    str(row["source_hash"] or ""),
                    text,
                    status,
                )
                if text:
                    translations[identifier] = text
                    statuses[identifier] = status
        self._known_rows[fingerprint] = known
        return translations, statuses

    def loaded_source_hashes(self, fingerprint: str) -> dict[int, str]:
        """Hashes of the rows returned by the most recent successful load."""
        return {identifier: row[0] for identifier, row in self._known_rows.get(fingerprint, {}).items()}

    def upsert_many(
        self,
        *,
        fingerprint: str,
        translations: dict[int, str],
        statuses: dict[int, str],
        source_by_id: dict[int, str],
    ) -> int:
        rows: list[tuple[Any, ...]] = []
        pending: list[tuple[int, tuple[str, str, str]]] = []
        known = self._known_rows.setdefault(fingerprint, {})
        for identifier, translated in translations.items():
            translated = str(translated or "").strip()
            source = str(source_by_id.get(int(identifier)) or "")
            if not translated or not source:
                continue
            status = str(statuses.get(int(identifier)) or "translated")
            signature = (self.source_hash(source), translated, status)
            if known.get(int(identifier)) == signature:
                continue
            rows.append(
                (
                    fingerprint,
                    int(identifier),
                    signature[0],
                    source,
                    translated,
                    status,
                )
            )
            pending.append((int(identifier), signature))
        if not rows:
            return 0
        with closing(self._connect()) as connection, connection:
            connection.executemany(
                """
                INSERT INTO translation_segments (
                    fingerprint, segment_id, source_hash, source_text,
                    translated_text, status
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint, segment_id) DO UPDATE SET
                    source_hash=excluded.source_hash,
                    source_text=excluded.source_text,
                    translated_text=excluded.translated_text,
                    status=excluded.status,
                    updated_at=CURRENT_TIMESTAMP
                """,
                rows,
            )
            connection.execute(
                """
                UPDATE translation_runs
                SET updated_at=CURRENT_TIMESTAMP
                WHERE fingerprint=?
                """,
                (fingerprint,),
            )
        for identifier, signature in pending:
            known[identifier] = signature
        return len(rows)

    def finish_run(self, *, fingerprint: str, status: str, diagnostics: dict[str, Any]) -> None:
        payload = _serialize_diagnostics(diagnostics)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                UPDATE translation_runs
                SET status=?, diagnostics_json=?, updated_at=CURRENT_TIMESTAMP
                WHERE fingerprint=?
                """,
                (
                    str(status or "complete"),
                    payload,
                    fingerprint,
                ),
            )

    def summary(self, fingerprint: str) -> dict[str, Any]:
        with closing(self._connect()) as connection, connection:
            run = connection.execute(
                "SELECT * FROM translation_runs WHERE fingerprint=?",
                (fingerprint,),
            ).fetchone()
            count = connection.execute(
                "SELECT COUNT(*) FROM translation_segments WHERE fingerprint=?",
                (fingerprint,),
            ).fetchone()[0]
        if run is None:
            return {"available": False, "segment_count": int(count or 0)}
        return {
            "available": True,
            "status": str(run["status"] or ""),
            "segment_count": int(count or 0),
            "updated_at": str(run["updated_at"] or ""),
        }
