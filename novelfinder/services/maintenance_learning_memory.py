from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import hashlib
import json
import re
import sqlite3


def _utc_now() -> str:
    return datetime.now(
        timezone.utc
    ).isoformat()


def _tokens(value: str) -> set[str]:
    return {
        item
        for item in re.findall(
            r"[a-zA-Z0-9_\-]{3,}",
            str(value or "").casefold(),
        )
    }


def _clean(value: Any, limit: int = 50) -> str:
    return str(
        value or ""
    ).strip()[:limit]


def _issue_key(value: str) -> str:
    return re.sub(
        r"[^a-z0-9_\-]+",
        "_",
        str(value or "").casefold(),
    ).strip("_")[:220]


def _digest(*values: str) -> str:
    raw = "|".join(
        str(value or "")
        for value in values
    )

    return hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()


class MaintenanceLearningMemory:
    """
    Persistent operational memory for NovelFinder maintenance.

    Verified lessons may guide future decisions.

    New observations are stored as unverified candidates.
    Candidates never become verified merely because a repair
    was attempted.

    Promotion requires:
      - explicit resolution evidence;
      - gates_passed=True;
      - problem absent for at least three consecutive reports.
    """

    def __init__(
        self,
        database_path: Path | str,
    ) -> None:

        self.database_path = Path(
            database_path
        ).resolve()

        self.database_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._initialize_feedback_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            timeout=30.0,
        )

        connection.row_factory = sqlite3.Row

        connection.execute(
            "PRAGMA busy_timeout=30000"
        )

        return connection

    def _initialize_feedback_schema(
        self,
    ) -> None:

        with self._connect() as connection:

            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS maintenance_candidates (
                    candidate_id TEXT PRIMARY KEY,
                    issue_key TEXT NOT NULL UNIQUE,
                    issue TEXT NOT NULL,
                    severity TEXT NOT NULL DEFAULT '',
                    problem TEXT NOT NULL DEFAULT '',
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    occurrence_count INTEGER NOT NULL DEFAULT 1,
                    consecutive_absent INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'candidate',
                    root_cause TEXT NOT NULL DEFAULT '',
                    solution TEXT NOT NULL DEFAULT '',
                    verification TEXT NOT NULL DEFAULT '',
                    evidence_source TEXT NOT NULL DEFAULT '',
                    evidence_recorded_at TEXT,
                    gates_passed INTEGER NOT NULL DEFAULT 0,
                    promoted_lesson_id TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )

            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS
                idx_maintenance_candidates_status
                ON maintenance_candidates(status)
                """
            )

            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS maintenance_observations (
                    observation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    issue_key TEXT NOT NULL,
                    present INTEGER NOT NULL,
                    severity TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '',
                    observed_at TEXT NOT NULL
                )
                """
            )

            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS
                idx_maintenance_observations_issue
                ON maintenance_observations(issue_key, observed_at)
                """
            )

            connection.commit()

    def count(
        self,
    ) -> dict[str, int]:

        with self._connect() as connection:

            total = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM maintenance_lessons
                    """
                ).fetchone()[0]
            )

            verified = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM maintenance_lessons
                    WHERE verified=1
                    """
                ).fetchone()[0]
            )

            candidates = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM maintenance_candidates
                    WHERE status!='promoted'
                    """
                ).fetchone()[0]
            )

        return {
            "total": total,
            "verified": verified,
            "candidates": candidates,
        }

    def _mark_used(
        self,
        lesson_ids: list[str],
    ) -> None:

        if not lesson_ids:
            return

        now = _utc_now()

        with self._connect() as connection:

            for lesson_id in lesson_ids:

                connection.execute(
                    """
                    UPDATE maintenance_lessons
                    SET
                        use_count=use_count+1,
                        last_used_at=?
                    WHERE lesson_id=?
                    """,
                    (
                        now,
                        lesson_id,
                    ),
                )

            connection.commit()

    def search(
        self,
        query: str,
        *,
        limit: int = 50,
        verified_only: bool = True,
    ) -> list[dict[str, Any]]:

        query_tokens = _tokens(
            query
        )

        if not query_tokens:
            return []

        sql = """
            SELECT
                lesson_id,
                category,
                title,
                problem,
                root_cause,
                solution,
                verification,
                confidence,
                verified,
                source,
                learned_at,
                use_count,
                last_used_at
            FROM maintenance_lessons
        """

        if verified_only:
            sql += " WHERE verified=1"

        with self._connect() as connection:
            rows = connection.execute(
                sql
            ).fetchall()

        ranked = []

        for row in rows:

            payload = dict(
                row
            )

            searchable = " ".join(
                str(
                    payload.get(key)
                    or ""
                )
                for key in (
                    "category",
                    "title",
                    "problem",
                    "root_cause",
                    "solution",
                    "verification",
                )
            )

            lesson_tokens = _tokens(
                searchable
            )

            overlap = (
                query_tokens
                & lesson_tokens
            )

            if not overlap:
                continue

            title_tokens = _tokens(
                payload.get(
                    "title"
                )
                or ""
            )

            category_tokens = _tokens(
                payload.get(
                    "category"
                )
                or ""
            )

            score = (
                len(overlap) * 2.0
                + len(
                    query_tokens
                    & title_tokens
                ) * 3.0
                + len(
                    query_tokens
                    & category_tokens
                ) * 2.0
                + float(
                    payload.get(
                        "confidence"
                    )
                    or 0.0
                )
            )

            payload[
                "retrieval_score"
            ] = round(
                score,
                4,
            )

            payload[
                "matched_terms"
            ] = sorted(
                overlap
            )

            ranked.append(
                payload
            )

        ranked.sort(
            key=lambda item: (
                float(
                    item.get(
                        "retrieval_score"
                    )
                    or 0.0
                ),
                float(
                    item.get(
                        "confidence"
                    )
                    or 0.0
                ),
            ),
            reverse=True,
        )

        selected = ranked[
            : max(
                1,
                int(limit),
            )
        ]

        self._mark_used(
            [
                str(
                    item.get(
                        "lesson_id"
                    )
                    or ""
                )
                for item in selected
                if item.get(
                    "lesson_id"
                )
            ]
        )

        return selected

    def maintenance_context(
        self,
        problem: str,
        *,
        limit: int = 50,
    ) -> dict[str, Any]:

        lessons = self.search(
            problem,
            limit=limit,
            verified_only=True,
        )

        return {
            "query": problem,
            "verified_memory_used":
                bool(lessons),
            "lesson_count":
                len(lessons),
            "lessons":
                lessons,
            "rules": [
                (
                    "Previous verified experience is "
                    "advisory evidence, not permission "
                    "to mutate production."
                ),
                (
                    "Prefer a previously verified repair "
                    "when current evidence matches its "
                    "preconditions."
                ),
                (
                    "If current evidence conflicts with "
                    "memory, fail closed and investigate."
                ),
                (
                    "Code changes still require backup, "
                    "regression proof and approval gates."
                ),
                (
                    "A new maintenance candidate remains "
                    "unverified until resolution evidence "
                    "and repeated absence prove success."
                ),
            ],
        }

    def _finding_problem(
        self,
        finding: dict[str, Any],
    ) -> str:

        payload = {
            "issue":
                finding.get(
                    "issue"
                ),
            "severity":
                finding.get(
                    "severity"
                ),
            "occurrences":
                finding.get(
                    "occurrences"
                ),
            "paths":
                (
                    finding.get(
                        "paths"
                    )
                    or []
                )[:8],
        }

        return json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
        )[:12000]

    def observe_findings(
        self,
        findings: list[dict[str, Any]],
        *,
        source: str = "autonomous_maintenance",
    ) -> dict[str, Any]:

        now = _utc_now()

        current_keys = set()
        candidates_created = 0
        candidates_updated = 0

        with self._connect() as connection:

            for finding in findings or []:

                if not isinstance(
                    finding,
                    dict,
                ):
                    continue

                issue = _clean(
                    finding.get(
                        "issue"
                    ),
                    400,
                )

                if not issue:
                    continue

                memory_context = (
                    finding.get(
                        "maintenance_memory"
                    )
                    or {}
                )

                # If a verified lesson already matches,
                # do not create a duplicate candidate.
                if memory_context.get(
                    "verified_memory_used"
                ):
                    continue

                key = _issue_key(
                    issue
                )

                if not key:
                    continue

                current_keys.add(
                    key
                )

                severity = _clean(
                    finding.get(
                        "severity"
                    ),
                    100,
                )

                problem = self._finding_problem(
                    finding
                )

                row = connection.execute(
                    """
                    SELECT candidate_id, status
                    FROM maintenance_candidates
                    WHERE issue_key=?
                    """,
                    (
                        key,
                    ),
                ).fetchone()

                if row is None:

                    candidate_id = _digest(
                        "maintenance_candidate",
                        key,
                    )[:24]

                    connection.execute(
                        """
                        INSERT INTO maintenance_candidates(
                            candidate_id,
                            issue_key,
                            issue,
                            severity,
                            problem,
                            first_seen_at,
                            last_seen_at,
                            occurrence_count,
                            consecutive_absent,
                            status,
                            updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, 'candidate', ?)
                        """,
                        (
                            candidate_id,
                            key,
                            issue,
                            severity,
                            problem,
                            now,
                            now,
                            now,
                        ),
                    )

                    candidates_created += 1

                else:

                    connection.execute(
                        """
                        UPDATE maintenance_candidates
                        SET
                            severity=?,
                            problem=?,
                            last_seen_at=?,
                            occurrence_count=occurrence_count+1,
                            consecutive_absent=0,
                            updated_at=?
                        WHERE issue_key=?
                          AND status!='promoted'
                        """,
                        (
                            severity,
                            problem,
                            now,
                            now,
                            key,
                        ),
                    )

                    candidates_updated += 1

                connection.execute(
                    """
                    INSERT INTO maintenance_observations(
                        issue_key,
                        present,
                        severity,
                        source,
                        observed_at
                    )
                    VALUES (?, 1, ?, ?, ?)
                    """,
                    (
                        key,
                        severity,
                        _clean(
                            source,
                            500,
                        ),
                        now,
                    ),
                )

            unresolved = connection.execute(
                """
                SELECT issue_key
                FROM maintenance_candidates
                WHERE status IN (
                    'candidate',
                    'evidence_recorded'
                )
                """
            ).fetchall()

            absent_updated = 0

            for row in unresolved:

                key = str(
                    row[
                        "issue_key"
                    ]
                )

                if key in current_keys:
                    continue

                connection.execute(
                    """
                    UPDATE maintenance_candidates
                    SET
                        consecutive_absent=
                            consecutive_absent+1,
                        updated_at=?
                    WHERE issue_key=?
                    """,
                    (
                        now,
                        key,
                    ),
                )

                connection.execute(
                    """
                    INSERT INTO maintenance_observations(
                        issue_key,
                        present,
                        severity,
                        source,
                        observed_at
                    )
                    VALUES (?, 0, '', ?, ?)
                    """,
                    (
                        key,
                        _clean(
                            source,
                            500,
                        ),
                        now,
                    ),
                )

                absent_updated += 1

            connection.commit()

        promoted = self._promote_ready_candidates()

        summary = self.candidate_summary()

        return {
            "enabled": True,
            "mode":
                "evidence_gated_feedback_learning",
            "candidates_created":
                candidates_created,
            "candidates_updated":
                candidates_updated,
            "absence_observations":
                absent_updated,
            "promoted_now":
                promoted,
            **summary,
        }

    def record_resolution_evidence(
        self,
        issue: str,
        *,
        root_cause: str,
        solution: str,
        verification: str,
        source: str,
        gates_passed: bool,
    ) -> dict[str, Any]:

        key = _issue_key(
            issue
        )

        if not key:
            raise ValueError(
                "issue_required"
            )

        root_cause = _clean(
            root_cause
        )

        solution = _clean(
            solution
        )

        verification = _clean(
            verification
        )

        source = _clean(
            source,
            1000,
        )

        if not (
            root_cause
            and solution
            and verification
            and source
        ):
            raise ValueError(
                "complete_resolution_evidence_required"
            )

        now = _utc_now()

        with self._connect() as connection:

            row = connection.execute(
                """
                SELECT candidate_id
                FROM maintenance_candidates
                WHERE issue_key=?
                """,
                (
                    key,
                ),
            ).fetchone()

            if row is None:
                raise KeyError(
                    "maintenance_candidate_not_found:"
                    + key
                )

            connection.execute(
                """
                UPDATE maintenance_candidates
                SET
                    root_cause=?,
                    solution=?,
                    verification=?,
                    evidence_source=?,
                    evidence_recorded_at=?,
                    gates_passed=?,
                    status='evidence_recorded',
                    updated_at=?
                WHERE issue_key=?
                  AND status!='promoted'
                """,
                (
                    root_cause,
                    solution,
                    verification,
                    source,
                    now,
                    1 if gates_passed else 0,
                    now,
                    key,
                ),
            )

            connection.commit()

        promoted = self._promote_ready_candidates()

        return {
            "issue": issue,
            "issue_key": key,
            "gates_passed":
                bool(gates_passed),
            "promoted_now":
                promoted,
        }

    def _promote_ready_candidates(
        self,
    ) -> int:

        now = _utc_now()

        promoted = 0

        with self._connect() as connection:

            rows = connection.execute(
                """
                SELECT *
                FROM maintenance_candidates
                WHERE
                    status='evidence_recorded'
                    AND gates_passed=1
                    AND consecutive_absent>=3
                    AND root_cause!=''
                    AND solution!=''
                    AND verification!=''
                    AND evidence_source!=''
                """
            ).fetchall()

            for row in rows:

                issue = str(
                    row[
                        "issue"
                    ]
                )

                lesson_id = _digest(
                    "autonomous_feedback",
                    issue,
                )[:24]

                title = (
                    "Resolved maintenance issue: "
                    + issue
                )[:1000]

                confidence = 0.95

                connection.execute(
                    """
                    INSERT INTO maintenance_lessons(
                        lesson_id,
                        category,
                        title,
                        problem,
                        root_cause,
                        solution,
                        verification,
                        confidence,
                        verified,
                        source,
                        learned_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    ON CONFLICT(lesson_id) DO UPDATE SET
                        problem=excluded.problem,
                        root_cause=excluded.root_cause,
                        solution=excluded.solution,
                        verification=excluded.verification,
                        confidence=MAX(
                            maintenance_lessons.confidence,
                            excluded.confidence
                        ),
                        verified=1,
                        source=excluded.source,
                        learned_at=excluded.learned_at
                    """,
                    (
                        lesson_id,
                        "autonomous_feedback",
                        title,
                        str(
                            row[
                                "problem"
                            ]
                        ),
                        str(
                            row[
                                "root_cause"
                            ]
                        ),
                        str(
                            row[
                                "solution"
                            ]
                        ),
                        str(
                            row[
                                "verification"
                            ]
                        ),
                        confidence,
                        str(
                            row[
                                "evidence_source"
                            ]
                        ),
                        now,
                    ),
                )

                connection.execute(
                    """
                    UPDATE maintenance_candidates
                    SET
                        status='promoted',
                        promoted_lesson_id=?,
                        updated_at=?
                    WHERE candidate_id=?
                    """,
                    (
                        lesson_id,
                        now,
                        str(
                            row[
                                "candidate_id"
                            ]
                        ),
                    ),
                )

                promoted += 1

            connection.commit()

        return promoted

    def candidate_summary(
        self,
    ) -> dict[str, Any]:

        with self._connect() as connection:

            rows = connection.execute(
                """
                SELECT
                    status,
                    COUNT(*) AS total
                FROM maintenance_candidates
                GROUP BY status
                ORDER BY status
                """
            ).fetchall()

            recent = connection.execute(
                """
                SELECT
                    issue,
                    severity,
                    occurrence_count,
                    consecutive_absent,
                    status,
                    gates_passed,
                    last_seen_at
                FROM maintenance_candidates
                ORDER BY updated_at DESC
                LIMIT 20
                """
            ).fetchall()

        by_status = {
            str(
                row[
                    "status"
                ]
            ):
            int(
                row[
                    "total"
                ]
            )
            for row in rows
        }

        return {
            "candidate_count":
                sum(
                    by_status.values()
                ),
            "by_status":
                by_status,
            "recent_candidates":
                [
                    dict(row)
                    for row in recent
                ],
        }
