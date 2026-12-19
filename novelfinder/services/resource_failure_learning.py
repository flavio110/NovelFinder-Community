from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
import argparse
import hashlib
import json
import math
import re
import sqlite3


VERSION = "1.0.1-resource-failure-learning-r1.4"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean(value: Any, limit: int = 50) -> str:
    return str(value or "").strip()[:limit]


def _redact(value: Any, limit: int = 50) -> str:
    """Remove likely secrets while preserving useful error semantics."""
    text = _clean(value, limit)
    if not text:
        return ""
    text = re.sub(
        r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}",
        "Bearer <redacted>",
        text,
    )
    text = re.sub(
        r"(?i)\b(api[_ -]?key|token|secret|password|authorization)\s*([:=])\s*[^\s,;]{4,}",
        lambda m: f"{m.group(1)}{m.group(2)}<redacted>",
        text,
    )
    text = re.sub(
        r"\bsk-[A-Za-z0-9_-]{12,}\b",
        "sk-<redacted>",
        text,
    )
    return text[:limit]


def _normal(value: Any, limit: int = 50) -> str:
    text = _redact(value, limit).casefold()
    text = re.sub(r"https?://\S+", "<url>", text)
    text = re.sub(
        r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
        "<uuid>",
        text,
    )
    text = re.sub(r"\b[0-9a-f]{24,}\b", "<hex>", text)
    text = re.sub(r"\b\d{4,}\b", "<n>", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(*values: Any) -> str:
    raw = "|".join(_normal(value, 1000) for value in values)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _confidence(successes: int, failures: int, prior: float = 0.5) -> float:
    # Smooth evidence accumulation; old solutions can always lose confidence.
    successes = max(0, int(successes))
    failures = max(0, int(failures))
    alpha = 1.0 + max(0.0, min(1.0, float(prior))) * 2.0
    beta = 1.0 + (1.0 - max(0.0, min(1.0, float(prior)))) * 2.0
    value = (successes + alpha) / (successes + failures + alpha + beta)
    return round(max(0.01, min(0.99, value)), 4)


class ResourceFailureLearning:
    """Adaptive, persistent website/provider failure memory.

    This layer does not decide whether an external action is allowed. It only
    observes, researches, ranks hypotheses, records attempts, and evolves
    confidence. Existing execution boundaries remain outside this class.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.data_dir = self.root / "data" / "free_resource_hunter"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        # Reuse the existing signup-orchestrator database rather than creating
        # a disconnected learning silo.
        self.database_path = self.data_dir / "signup_orchestrator.sqlite"
        self.cache_dir = self.data_dir / "failure_research_cache"
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS resource_failure_cases(
                    case_id TEXT PRIMARY KEY,
                    signature TEXT NOT NULL UNIQUE,
                    provider TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    error_type TEXT NOT NULL DEFAULT '',
                    error_text TEXT NOT NULL DEFAULT '',
                    http_status INTEGER,
                    page_url TEXT NOT NULL DEFAULT '',
                    page_fingerprint TEXT NOT NULL DEFAULT '',
                    context_json TEXT NOT NULL DEFAULT '{}',
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    occurrence_count INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'investigating',
                    recovered_count INTEGER NOT NULL DEFAULT 0,
                    last_recovered_at TEXT,
                    last_research_at TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_failure_cases_provider_stage
                ON resource_failure_cases(provider, stage, last_seen_at DESC);

                CREATE TABLE IF NOT EXISTS resource_failure_hypotheses(
                    hypothesis_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    rationale TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '',
                    confidence REAL NOT NULL DEFAULT 0.5,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL DEFAULT 'exploring',
                    first_seen_at TEXT NOT NULL,
                    last_attempt_at TEXT,
                    updated_at TEXT NOT NULL,
                    UNIQUE(case_id, strategy)
                );

                CREATE TABLE IF NOT EXISTS resource_failure_attempts(
                    attempt_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL,
                    hypothesis_id TEXT,
                    strategy TEXT NOT NULL,
                    success INTEGER NOT NULL,
                    result_detail TEXT NOT NULL DEFAULT '',
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_failure_attempts_case
                ON resource_failure_attempts(case_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS resource_failure_research(
                    research_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL,
                    query TEXT NOT NULL,
                    source_url TEXT NOT NULL DEFAULT '',
                    source_title TEXT NOT NULL DEFAULT '',
                    source_provider TEXT NOT NULL DEFAULT '',
                    evidence_text TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(case_id, query, source_url, evidence_text)
                );
                """
            )

    def _signature(
        self,
        *,
        provider: str,
        stage: str,
        error_type: str,
        error_text: str,
        http_status: int | None,
        page_fingerprint: str,
    ) -> str:
        return _digest(
            provider,
            stage,
            error_type,
            error_text,
            http_status or "",
            page_fingerprint,
        )

    def observe_failure(
        self,
        *,
        provider: str,
        stage: str,
        error_type: str = "",
        error_text: str = "",
        http_status: int | None = None,
        page_url: str = "",
        page_fingerprint: str = "",
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        provider = policy_dynamic_value('dyn_b2f61b1476811c9a85aa1194', _clean(provider, 200) or "unknown-provider")
        stage = _clean(stage, 200) or "unknown-stage"
        error_type = _clean(error_type, 300) or "unknown_error"
        error_text = _redact(error_text, 5000)
        page_url = _redact(page_url, 1200)
        page_fingerprint = _clean(page_fingerprint, 300)
        context = dict(context or {})
        context_json = _json(context)
        signature = self._signature(
            provider=provider,
            stage=stage,
            error_type=error_type,
            error_text=error_text,
            http_status=http_status,
            page_fingerprint=page_fingerprint,
        )
        case_id = signature[:24]
        now = utc_now()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO resource_failure_cases(
                    case_id, signature, provider, stage, error_type, error_text,
                    http_status, page_url, page_fingerprint, context_json,
                    first_seen_at, last_seen_at, occurrence_count, status, updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1,'investigating',?)
                ON CONFLICT(signature) DO UPDATE SET
                    provider=excluded.provider,
                    stage=excluded.stage,
                    error_type=excluded.error_type,
                    error_text=excluded.error_text,
                    http_status=excluded.http_status,
                    page_url=excluded.page_url,
                    page_fingerprint=excluded.page_fingerprint,
                    context_json=excluded.context_json,
                    last_seen_at=excluded.last_seen_at,
                    occurrence_count=resource_failure_cases.occurrence_count+1,
                    status=CASE
                        WHEN resource_failure_cases.status='recovered' THEN 'regressed'
                        ELSE 'investigating'
                    END,
                    updated_at=excluded.updated_at
                """,
                (
                    case_id,
                    signature,
                    provider,
                    stage,
                    error_type,
                    error_text,
                    http_status,
                    page_url,
                    page_fingerprint,
                    context_json,
                    now,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM resource_failure_cases WHERE signature=?",
                (signature,),
            ).fetchone()
        return self.case_context(str(row["case_id"])) if row else {"case_id": case_id}

    def observe_success(
        self,
        *,
        provider: str,
        stage: str,
        detail: str = "",
        strategy: str = "",
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        provider = policy_dynamic_value('dyn_168417b46801e2027b725722', _clean(provider, 200) or "unknown-provider")
        stage = _clean(stage, 200) or "unknown-stage"
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                """
                SELECT case_id
                FROM resource_failure_cases
                WHERE provider=? AND stage=? AND status IN('investigating','regressed')
                ORDER BY last_seen_at DESC
                LIMIT 1
                """,
                (provider, stage),
            ).fetchone()
        if row is None:
            return {"state": "success_observed", "matched_case": False}
        case_id = str(row["case_id"])
        if strategy:
            self.record_attempt(
                case_id,
                strategy=strategy,
                success=True,
                result_detail=detail,
                evidence=context or {},
            )
        now = utc_now()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                UPDATE resource_failure_cases
                SET status='recovered', recovered_count=recovered_count+1,
                    last_recovered_at=?, updated_at=?
                WHERE case_id=?
                """,
                (now, now, case_id),
            )
        return {"state": "recovered", "matched_case": True, "case_id": case_id}

    def add_hypothesis(
        self,
        case_id: str,
        *,
        strategy: str,
        rationale: str = "",
        source: str = "",
        confidence: float = 0.5,
    ) -> dict[str, Any]:
        strategy = _clean(strategy, 3000)
        if not strategy:
            raise ValueError("strategy_required")
        hypothesis_id = _digest(case_id, strategy)[:24]
        now = utc_now()
        confidence = max(0.01, min(0.99, float(confidence)))
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO resource_failure_hypotheses(
                    hypothesis_id, case_id, strategy, rationale, source,
                    confidence, first_seen_at, updated_at
                ) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(case_id, strategy) DO UPDATE SET
                    rationale=CASE WHEN excluded.rationale!='' THEN excluded.rationale ELSE resource_failure_hypotheses.rationale END,
                    source=CASE WHEN excluded.source!='' THEN excluded.source ELSE resource_failure_hypotheses.source END,
                    confidence=MAX(resource_failure_hypotheses.confidence, excluded.confidence),
                    updated_at=excluded.updated_at
                """,
                (
                    hypothesis_id,
                    case_id,
                    strategy,
                    _redact(rationale, 6000),
                    _redact(source, 1200),
                    confidence,
                    now,
                    now,
                ),
            )
        return self.hypotheses(case_id, limit=50)[0] if self.hypotheses(case_id, limit=50) else {"hypothesis_id": hypothesis_id}

    def record_attempt(
        self,
        case_id: str,
        *,
        strategy: str,
        success: bool,
        result_detail: str = "",
        evidence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        strategy = _clean(strategy, 3000)
        if not strategy:
            raise ValueError("strategy_required")
        self.add_hypothesis(case_id, strategy=strategy)
        hypothesis_id = _digest(case_id, strategy)[:24]
        now = utc_now()
        attempt_id = _digest(case_id, strategy, now, result_detail)[:24]
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM resource_failure_hypotheses WHERE hypothesis_id=?",
                (hypothesis_id,),
            ).fetchone()
            if row is None:
                raise KeyError("hypothesis_missing")
            successes = int(row["success_count"] or 0) + (1 if success else 0)
            failures = int(row["failure_count"] or 0) + (0 if success else 1)
            confidence = _confidence(successes, failures, float(row["confidence"] or 0.5))
            if successes >= 5 and failures == 0:
                state = "strong"
            elif successes >= 2 and failures <= 1:
                state = "probable"
            elif successes >= 1 and failures == 0:
                state = "promising"
            elif successes and failures:
                state = "degraded"
            else:
                state = "exploring"
            connection.execute(
                """
                UPDATE resource_failure_hypotheses
                SET confidence=?, success_count=?, failure_count=?,
                    attempt_count=attempt_count+1, state=?, last_attempt_at=?, updated_at=?
                WHERE hypothesis_id=?
                """,
                (confidence, successes, failures, state, now, now, hypothesis_id),
            )
            connection.execute(
                """
                INSERT INTO resource_failure_attempts(
                    attempt_id, case_id, hypothesis_id, strategy, success,
                    result_detail, evidence_json, created_at
                ) VALUES(?,?,?,?,?,?,?,?)
                """,
                (
                    attempt_id,
                    case_id,
                    hypothesis_id,
                    strategy,
                    int(bool(success)),
                    _redact(result_detail, 6000),
                    _json(evidence or {}),
                    now,
                ),
            )
            if success:
                connection.execute(
                    """
                    UPDATE resource_failure_cases
                    SET status='recovered', recovered_count=recovered_count+1,
                        last_recovered_at=?, updated_at=?
                    WHERE case_id=?
                    """,
                    (now, now, case_id),
                )
            else:
                connection.execute(
                    """
                    UPDATE resource_failure_cases
                    SET status='investigating', updated_at=?
                    WHERE case_id=?
                    """,
                    (now, case_id),
                )
        return {
            "case_id": case_id,
            "hypothesis_id": hypothesis_id,
            "success": bool(success),
            "confidence": confidence,
            "state": state,
        }

    def hypotheses(self, case_id: str, *, limit: int = 1) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                """
                SELECT * FROM resource_failure_hypotheses
                WHERE case_id=?
                ORDER BY confidence DESC, success_count DESC,
                         failure_count ASC, updated_at DESC
                LIMIT ?
                """,
                (case_id, max(1, min(100, int(limit)))),
            ).fetchall()
        return [dict(row) for row in rows]

    def case_context(self, case_id: str) -> dict[str, Any]:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM resource_failure_cases WHERE case_id=?",
                (case_id,),
            ).fetchone()
        if row is None:
            raise KeyError(case_id)
        case = dict(row)
        try:
            case["context"] = json.loads(case.pop("context_json") or "{}")
        except Exception:
            case["context"] = {}
        case["hypotheses"] = self.hypotheses(case_id)
        case["research_queries"] = self.research_queries(case_id)
        case["research_needed"] = not any(
            int(item.get("success_count") or 0) > 0 and float(item.get("confidence") or 0) >= 0.6
            for item in case["hypotheses"]
        )
        return case

    def research_queries(self, case_id: str) -> list[str]:
        case = self._case_row(case_id)
        provider = policy_dynamic_value('dyn_0b8618d9eff172b2aace7e49', _clean(case["provider"], 200))
        stage = _clean(case["stage"], 200)
        error_type = _clean(case["error_type"], 300)
        error_text = _clean(case["error_text"], 500)
        status = case["http_status"]
        exact = re.sub(r"\s+", " ", error_text).strip()
        queries: list[str] = []
        if exact:
            queries.append(f'"{provider}" "{exact[:180]}"')
        if error_type:
            queries.append(f'"{provider}" "{error_type}" {stage}')
        if status:
            queries.append(f'"{provider}" HTTP {status} {stage}')
        queries.append(f'"{provider}" {stage} troubleshooting')
        queries.append(f'"{provider}" {stage} documentation')
        output: list[str] = []
        seen: set[str] = set()
        for query in queries:
            key = query.casefold().strip()
            if key and key not in seen:
                seen.add(key)
                output.append(query[:350])
        return output[:5]

    def _case_row(self, case_id: str) -> sqlite3.Row:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM resource_failure_cases WHERE case_id=?",
                (case_id,),
            ).fetchone()
        if row is None:
            raise KeyError(case_id)
        return row

    def ingest_research(
        self,
        case_id: str,
        *,
        query: str,
        source_url: str = "",
        source_title: str = "",
        source_provider: str = "unknown",
        evidence_text: str = "",
    ) -> dict[str, Any]:
        query = _clean(query, 500)
        evidence_text = _redact(evidence_text, 5000)
        research_id = policy_dynamic_value('dyn_63c66f82067e2d969c7bb6f0', _digest(case_id, query, source_url, evidence_text)[:24])
        now = utc_now()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO resource_failure_research(
                    research_id, case_id, query, source_url, source_title,
                    source_provider, evidence_text, created_at
                ) VALUES(?,?,?,?,?,?,?,?)
                """,
                (
                    research_id,
                    case_id,
                    query,
                    _redact(source_url, 1500),
                    _redact(source_title, 1500),
                    _clean(source_provider, 200),
                    evidence_text,
                    now,
                ),
            )
            connection.execute(
                "UPDATE resource_failure_cases SET last_research_at=?, updated_at=? WHERE case_id=?",
                (now, now, case_id),
            )
        if source_title or evidence_text:
            strategy = "Research lead: " + (_clean(source_title, 500) or _clean(evidence_text, 500))
            self.add_hypothesis(
                case_id,
                strategy=strategy,
                rationale=evidence_text,
                source=source_url or source_provider,
                confidence=0.4,
            )
        return {"research_id": research_id, "case_id": case_id}

    def research_case(self, case_id: str, *, maximum_results: int = 12) -> dict[str, Any]:
        queries = self.research_queries(case_id)
        if not queries:
            return {"case_id": case_id, "state": "no_queries", "network": False, "results": 0}
        try:
            from novelfinder.services.search import web_search
            results = web_search(
                queries,
                results_per_query=max(1, min(4, math.ceil(maximum_results / max(1, len(queries))))),
                use_ddgs=True,
                use_tavily=False,
                use_jina_search=False,
                use_duckduckgo_tor=False,
                timeout=12,
                turbo=True,
                workers=3,
                adaptive=True,
                wave_size=2,
                cache_dir=self.cache_dir,
                cache_ttl_hours=168.0,
            )
        except Exception as exc:
            return {
                "case_id": case_id,
                "state": "research_failed",
                "error_type": type(exc).__name__,
                "error": _redact(str(exc), 1200),
                "network": True,
                "results": 0,
            }
        saved = 0
        for item in results[: max(1, int(maximum_results))]:
            query = _clean(item.get("query") or item.get("search_query") or queries[0], 500)
            title = _clean(item.get("title"), 1500)
            snippet = _clean(item.get("snippet") or item.get("content") or item.get("text"), 5000)
            url = _clean(item.get("url") or item.get("link"), 1500)
            provider = policy_dynamic_value('dyn_17a90638c8500a0481dfe147', _clean(item.get("provider") or item.get("source"), 200))
            self.ingest_research(
                case_id,
                query=query,
                source_url=url,
                source_title=title,
                source_provider=provider,
                evidence_text=snippet,
            )
            saved += 1
        return {
            "case_id": case_id,
            "state": "researched",
            "network": True,
            "queries": queries,
            "results": saved,
            "plan": self.adaptive_plan(case_id),
        }

    def pending_research(self, *, limit: int = 1) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                """
                SELECT case_id, provider, stage, error_type, error_text,
                       occurrence_count, status, last_seen_at, last_research_at
                FROM resource_failure_cases
                WHERE status IN('investigating','regressed')
                ORDER BY occurrence_count DESC, last_seen_at DESC
                LIMIT ?
                """,
                (max(1, min(100, int(limit))),),
            ).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            item["research_needed"] = self.case_context(str(row["case_id"]))["research_needed"]
            if item["research_needed"]:
                output.append(item)
        return output

    def pending_research_count(self) -> int:
        return len(self.pending_research(limit=100))

    def research_pending(self, *, maximum: int = 2) -> dict[str, Any]:
        pending = self.pending_research(limit=max(1, int(maximum)))
        results = [self.research_case(str(item["case_id"])) for item in pending]
        return {
            "version": VERSION,
            "state": "completed",
            "cases": len(results),
            "network": bool(results),
            "results": results,
        }

    def adaptive_plan(self, case_id: str) -> dict[str, Any]:
        case = self.case_context(case_id)
        hypotheses = case["hypotheses"]
        return {
            "case_id": case_id,
            "provider": case["provider"],
            "stage": case["stage"],
            "status": case["status"],
            "occurrences": case["occurrence_count"],
            "known_strategies": [
                {
                    "strategy": item["strategy"],
                    "confidence": round(float(item["confidence"] or 0.0), 4),
                    "success_count": int(item["success_count"] or 0),
                    "failure_count": int(item["failure_count"] or 0),
                    "state": item["state"],
                }
                for item in hypotheses
            ],
            "research_queries": case["research_queries"],
            "research_needed": case["research_needed"],
            "learning_mode": "adaptive_evidence_accumulation",
            "static_failure_rules": False,
        }

    def summary(self) -> dict[str, Any]:
        with closing(self._connect()) as connection, connection:
            totals = connection.execute(
                "SELECT status, COUNT(*) AS total FROM resource_failure_cases GROUP BY status"
            ).fetchall()
            hypothesis_total = int(connection.execute(
                "SELECT COUNT(*) FROM resource_failure_hypotheses"
            ).fetchone()[0])
            attempt_total = int(connection.execute(
                "SELECT COUNT(*) FROM resource_failure_attempts"
            ).fetchone()[0])
            research_total = policy_dynamic_value('dyn_d148a46b7f6c03be98ab7718', int(connection.execute(
                "SELECT COUNT(*) FROM resource_failure_research"
            ).fetchone()[0]))
            recent = connection.execute(
                """
                SELECT case_id, provider, stage, error_type, occurrence_count,
                       status, recovered_count, last_seen_at, last_research_at
                FROM resource_failure_cases
                ORDER BY updated_at DESC
                LIMIT 20
                """
            ).fetchall()
        return {
            "version": VERSION,
            "database": str(self.database_path),
            "cases_by_status": {str(row["status"]): int(row["total"]) for row in totals},
            "hypotheses": hypothesis_total,
            "attempts": attempt_total,
            "research_items": research_total,
            "pending_research": self.pending_research_count(),
            "recent": [dict(row) for row in recent],
            "static_failure_rules": False,
            "confidence_is_revisable": True,
        }


def learn_provider_result(
    root: Path | str,
    result: dict[str, Any],
    *,
    stage: str = "provider_access",
) -> dict[str, Any]:
    learner = ResourceFailureLearning(root)
    provider = policy_dynamic_value('dyn_2be765b932ea71cb37b311f6', _clean(result.get("provider"), 200) or "unknown-provider")
    status = _clean(result.get("status") or result.get("state"), 1000) or "unknown"
    success_states = {
        "created_and_saved",
        "already_configured",
        "verification_action_executed",
        "registered",
        "complete",
        "completed",
        "success",
        "ok",
    }
    normalized = status.casefold()
    context = {
        "status": status,
        "created": bool(result.get("created")),
        "saved": bool(result.get("saved_dpapi")),
    }
    gates = result.get("gates")
    if isinstance(gates, dict):
        context["gates"] = {
            str(key)[:100]: bool(value)
            for key, value in gates.items()
        }
    if result.get("error_type"):
        context["error_type"] = _clean(result.get("error_type"), 300)
    if bool(result.get("created")) or normalized in success_states:
        return learner.observe_success(
            provider=provider,
            stage=stage,
            detail=status,
            context=context,
        )
    http_status = result.get("http_status")
    try:
        http_status = int(http_status) if http_status is not None else None
    except (TypeError, ValueError):
        http_status = None
    return learner.observe_failure(
        provider=provider,
        stage=stage,
        error_type=_clean(result.get("error_type"), 300) or normalized.split(":", 1)[0] or "provider_result",
        error_text=status,
        http_status=http_status,
        page_url=_clean(result.get("final_url") or result.get("url"), 1200),
        page_fingerprint=_clean(result.get("page_fingerprint"), 300),
        context=context,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default= derive_project_root())
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--research-pending", action="store_true")
    parser.add_argument("--maximum", type=int, default=2)
    parser.add_argument("--case", default="")
    args = parser.parse_args()
    learner = ResourceFailureLearning(args.root)
    if args.case:
        result = learner.adaptive_plan(args.case)
    elif args.research_pending:
        result = learner.research_pending(maximum=max(1, args.maximum))
    else:
        result = learner.summary()
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ResourceFailureLearning",
    "learn_provider_result",
]
