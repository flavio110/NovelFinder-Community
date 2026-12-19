"""Persistent, context-scoped memory of rejected translation candidates."""
from __future__ import annotations
from novelfinder.core.config import derive_project_root

import hashlib
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

VERSION = "A1.0.0"


def _normalize_text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _source_text(value: Any) -> str:
    return str(value or "").strip()


def candidate_sha256(source: str, candidate: str, target_language: str) -> str:
    normalized_candidate = _normalize_text(candidate)
    return hashlib.sha256(
        (_source_text(source) + "\0" + normalized_candidate + "\0" + str(target_language)).encode("utf-8")
    ).hexdigest()


def _source_sha256(source: str) -> str:
    return hashlib.sha256(_source_text(source).encode("utf-8")).hexdigest()


def _context_sha256(context: str) -> str:
    return hashlib.sha256(_normalize_text(context).encode("utf-8")).hexdigest()


class TranslationRejectionLedger:
    """SQLite-backed rejection history, isolated by source, language pair and context."""

    def __init__(self, path: str | Path | None = None, *, scope: str = "live") -> None:
        if path is None:
            root = derive_project_root()
            path = root / "data" / "diagnostics" / "translation_rejection_ledger.sqlite3"
        self.path = Path(path)
        self.scope = str(scope or "translation")[:40]

    def _connect(self, *, create: bool) -> sqlite3.Connection | None:
        if not create and not self.path.is_file():
            return None
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        if create:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS rejected_translation_candidates (
                    scope TEXT NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    source_language TEXT NOT NULL,
                    target_language TEXT NOT NULL,
                    context_sha256 TEXT NOT NULL,
                    candidate_sha256 TEXT NOT NULL,
                    candidate TEXT NOT NULL,
                    provider TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL,
                    seen_count INTEGER NOT NULL DEFAULT 1,
                    first_seen REAL NOT NULL,
                    last_seen REAL NOT NULL,
                    PRIMARY KEY (
                        scope, source_sha256, source_language, target_language,
                        context_sha256, candidate_sha256
                    )
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_rejected_translation_lookup "
                "ON rejected_translation_candidates "
                "(scope, source_sha256, source_language, target_language, context_sha256, last_seen)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS semantic_judge_advisories (
                    scope TEXT NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    source_language TEXT NOT NULL,
                    target_language TEXT NOT NULL,
                    context_sha256 TEXT NOT NULL,
                    candidate_sha256 TEXT NOT NULL,
                    provider TEXT NOT NULL DEFAULT '',
                    decision TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    reviewer TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    review_json TEXT NOT NULL DEFAULT '{}',
                    seen_count INTEGER NOT NULL DEFAULT 1,
                    first_seen REAL NOT NULL,
                    last_seen REAL NOT NULL,
                    PRIMARY KEY (
                        scope, source_sha256, source_language, target_language,
                        context_sha256, candidate_sha256
                    )
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_semantic_judge_advisory_lookup "
                "ON semantic_judge_advisories "
                "(scope, source_sha256, source_language, target_language, context_sha256, last_seen)"
            )
        return connection

    def record_advisory(
        self,
        *,
        source: str,
        source_language: str,
        target_language: str,
        candidate: str,
        reason: str,
        provider: str = "",
        context: str = "",
        review: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Persist the judge's opinion as diagnostics, never as a gate decision."""
        source_value = _source_text(source)
        candidate_value = _normalize_text(candidate)
        if not source_value or not candidate_value:
            raise ValueError("source and candidate are required for judge advisory")

        raw_review = review if isinstance(review, dict) else {}
        evidence: dict[str, Any] = {}
        for key in ("source_facts", "candidate_facts", "omissions", "additions", "uncertainties"):
            values = raw_review.get(key)
            evidence[key] = (
                [str(value)[:160] for value in values[:4]]
                if isinstance(values, list)
                else []
            )
        compact_review = {
            **evidence,
            "semantic_policy_version": str(raw_review.get("semantic_policy_version") or "")[:80],
            "advisory_only": True,
            "judge_queue_wait_seconds": raw_review.get("judge_queue_wait_seconds"),
            "judge_active_seconds": raw_review.get("judge_active_seconds"),
        }
        review_json = json.dumps(compact_review, ensure_ascii=False, sort_keys=True)[:12000]
        source_hash = _source_sha256(source_value)
        context_hash = _context_sha256(context)
        candidate_hash = candidate_sha256(source_value, candidate_value, target_language)
        decision = str(raw_review.get("decision") or "unavailable")[:32]
        reason_value = str(reason or raw_review.get("reason") or "semantic_judge_unavailable")[:600]
        reviewer = str(raw_review.get("reviewer") or "")[:80]
        model = str(raw_review.get("model") or "")[:120]
        provider_value = str(provider or "")[:120]
        now = time.time()
        connection = self._connect(create=True)
        assert connection is not None
        try:
            with connection:
                connection.execute(
                    """
                    INSERT INTO semantic_judge_advisories (
                        scope, source_sha256, source_language, target_language,
                        context_sha256, candidate_sha256, provider, decision, reason,
                        reviewer, model, review_json, seen_count, first_seen, last_seen
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    ON CONFLICT (
                        scope, source_sha256, source_language, target_language,
                        context_sha256, candidate_sha256
                    ) DO UPDATE SET
                        provider=excluded.provider,
                        decision=excluded.decision,
                        reason=excluded.reason,
                        reviewer=excluded.reviewer,
                        model=excluded.model,
                        review_json=excluded.review_json,
                        seen_count=semantic_judge_advisories.seen_count + 1,
                        last_seen=excluded.last_seen
                    """,
                    (
                        self.scope,
                        source_hash,
                        str(source_language),
                        str(target_language),
                        context_hash,
                        candidate_hash,
                        provider_value,
                        decision,
                        reason_value,
                        reviewer,
                        model,
                        review_json,
                        now,
                        now,
                    ),
                )
                connection.execute(
                    """
                    DELETE FROM semantic_judge_advisories
                    WHERE rowid IN (
                        SELECT rowid FROM semantic_judge_advisories
                        ORDER BY last_seen DESC LIMIT -1 OFFSET 20000
                    )
                    """
                )
                row = connection.execute(
                    """
                    SELECT seen_count FROM semantic_judge_advisories
                    WHERE scope=? AND source_sha256=? AND source_language=?
                      AND target_language=? AND context_sha256=? AND candidate_sha256=?
                    """,
                    (
                        self.scope, source_hash, str(source_language),
                        str(target_language), context_hash, candidate_hash,
                    ),
                ).fetchone()
                seen_count = int(row[0]) if row else 1
        finally:
            connection.close()
        return {
            "source_sha256": source_hash,
            "candidate_sha256": candidate_hash,
            "context_sha256": context_hash,
            "decision": decision,
            "reason": reason_value,
            "provider": provider_value,
            "reviewer": reviewer,
            "model": model,
            "seen_count": seen_count,
        }

    def get_advisories(
        self,
        *,
        source: str,
        source_language: str,
        target_language: str,
        context: str = "",
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Read recorded opinions for one source/context without exposing other scopes."""
        source_value = _source_text(source)
        if not source_value:
            return []
        connection = self._connect(create=False)
        if connection is None:
            return []
        try:
            try:
                rows = connection.execute(
                    """
                    SELECT candidate_sha256, provider, decision, reason, reviewer,
                           model, review_json, seen_count, source_sha256,
                           source_language, target_language, context_sha256
                    FROM semantic_judge_advisories
                    WHERE scope=? AND source_sha256=? AND source_language=?
                      AND target_language=? AND context_sha256=?
                    ORDER BY last_seen DESC LIMIT ?
                    """,
                    (
                        self.scope, _source_sha256(source_value),
                        str(source_language), str(target_language),
                        _context_sha256(context), max(1, min(64, int(limit))),
                    ),
                ).fetchall()
            except sqlite3.OperationalError:
                return []
            output = []
            for row in rows:
                item = dict(row)
                try:
                    item["review"] = json.loads(item.pop("review_json") or "{}")
                except (TypeError, ValueError):
                    item["review"] = {}
                output.append(item)
            return output
        finally:
            connection.close()

    def get_rejections(
        self,
        *,
        source: str,
        source_language: str,
        target_language: str,
        context: str = "",
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        source_value = _source_text(source)
        if not source_value:
            return []
        connection = self._connect(create=False)
        if connection is None:
            return []
        try:
            try:
                rows = connection.execute(
                    """
                    SELECT candidate_sha256, candidate, provider, reason, seen_count,
                           source_sha256, source_language, target_language, context_sha256
                    FROM rejected_translation_candidates
                    WHERE scope = ? AND source_sha256 = ? AND source_language = ?
                      AND target_language = ? AND context_sha256 = ?
                    ORDER BY last_seen DESC
                    LIMIT ?
                    """,
                    (
                        self.scope,
                        _source_sha256(source_value),
                        str(source_language),
                        str(target_language),
                        _context_sha256(context),
                        max(1, min(64, int(limit))),
                    ),
                ).fetchall()
            except sqlite3.OperationalError:
                return []
            rows.reverse()
            return [dict(row) for row in rows]
        finally:
            connection.close()

    def record_rejection(
        self,
        *,
        source: str,
        source_language: str,
        target_language: str,
        candidate: str,
        reason: str,
        provider: str = "",
        context: str = "",
    ) -> dict[str, Any]:
        source_value = _source_text(source)
        candidate_value = _normalize_text(candidate)
        if not source_value or not candidate_value:
            raise ValueError("source and candidate are required for rejection memory")
        source_hash = _source_sha256(source_value)
        context_hash = _context_sha256(context)
        candidate_hash = candidate_sha256(source_value, candidate_value, target_language)
        now = time.time()
        connection = self._connect(create=True)
        assert connection is not None
        try:
            with connection:
                connection.execute(
                    """
                    INSERT INTO rejected_translation_candidates (
                        scope, source_sha256, source_language, target_language,
                        context_sha256, candidate_sha256, candidate, provider, reason,
                        seen_count, first_seen, last_seen
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    ON CONFLICT (
                        scope, source_sha256, source_language, target_language,
                        context_sha256, candidate_sha256
                    ) DO UPDATE SET
                        candidate = excluded.candidate,
                        provider = excluded.provider,
                        reason = excluded.reason,
                        seen_count = rejected_translation_candidates.seen_count + 1,
                        last_seen = excluded.last_seen
                    """,
                    (
                        self.scope,
                        source_hash,
                        str(source_language),
                        str(target_language),
                        context_hash,
                        candidate_hash,
                        candidate_value[:2000],
                        str(provider or "")[:120],
                        str(reason or "semantic_judge_rejected")[:600],
                        now,
                        now,
                    ),
                )
                connection.execute(
                    """
                    DELETE FROM rejected_translation_candidates
                    WHERE rowid IN (
                        SELECT rowid FROM rejected_translation_candidates
                        ORDER BY last_seen DESC LIMIT -1 OFFSET 20000
                    )
                    """
                )
                seen_row = connection.execute(
                    """
                    SELECT seen_count FROM rejected_translation_candidates
                    WHERE scope = ? AND source_sha256 = ? AND source_language = ?
                      AND target_language = ? AND context_sha256 = ? AND candidate_sha256 = ?
                    """,
                    (
                        self.scope,
                        source_hash,
                        str(source_language),
                        str(target_language),
                        context_hash,
                        candidate_hash,
                    ),
                ).fetchone()
                seen_count = int(seen_row[0]) if seen_row else 1
        finally:
            connection.close()
        return {
            "source_sha256": source_hash,
            "candidate_sha256": candidate_hash,
            "candidate": candidate_value[:2000],
            "provider": str(provider or "")[:120],
            "reason": str(reason or "semantic_judge_rejected")[:600],
            "context_sha256": context_hash,
            "seen_count": seen_count,
        }
