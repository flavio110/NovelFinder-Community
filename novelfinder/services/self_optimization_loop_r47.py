from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from novelfinder.services.consistency_fabric import atomic_text_write

import contextlib
import hashlib
import json
import math
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "4.7"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _sha(*parts: Any) -> str:
    raw = "|".join(str(part) for part in parts).encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".r47-{os.getpid()}.tmp")
    atomic_text_write(
        path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        domain="self_optimization_report",
        critical=False,
    )


@dataclass(frozen=True)
class OptimizationLoopConfig:
    enabled: bool = False
    automatic_probe_planning: bool = False
    min_probe_confidence: float = 0.62
    min_handoff_confidence: float = 0.66
    min_validated_outcomes: int = 2
    min_success_rate: float = 0.60
    max_failures_before_retire: int = 2
    max_active_probes: int = 12
    max_handoff_candidates: int = 8
    automatic_probe_execution: bool = False
    automatic_install: bool = False
    automatic_promotion: bool = False
    automatic_stable_mutation: bool = False
    automatic_external_action: bool = False
    network_enabled: bool = False
    llm_enabled: bool = False
    gpu_enabled: bool = False
    persist_raw_text: bool = False
    use_private_credentials: bool = False
    allow_paid_api: bool = False

    @classmethod
    def from_mapping(cls, value: dict[str, Any] | None) -> "OptimizationLoopConfig":
        data = dict(value or {})
        kwargs = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        safe_when_unresolved = {
            "enabled": False,
            "automatic_probe_planning": False,
            "automatic_probe_execution": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "automatic_external_action": False,
            "network_enabled": False,
            "llm_enabled": False,
            "gpu_enabled": False,
            "allow_paid_api": False,
        }
        for name, fallback in safe_when_unresolved.items():
            kwargs.setdefault(name, fallback)
        cfg = cls(**kwargs)
        return OptimizationLoopConfig(
            enabled=bool(cfg.enabled),
            automatic_probe_planning=bool(cfg.automatic_probe_planning),
            min_probe_confidence=_clamp(float(cfg.min_probe_confidence), 0.40, 0.95),
            min_handoff_confidence=_clamp(float(cfg.min_handoff_confidence), 0.45, 0.98),
            min_validated_outcomes=max(2, min(20, int(cfg.min_validated_outcomes))),
            min_success_rate=_clamp(float(cfg.min_success_rate), 0.50, 0.95),
            max_failures_before_retire=max(1, min(10, int(cfg.max_failures_before_retire))),
            max_active_probes=max(1, min(50, int(cfg.max_active_probes))),
            max_handoff_candidates=max(1, min(30, int(cfg.max_handoff_candidates))),
            automatic_probe_execution=False,
            automatic_install=False,
            automatic_promotion=False,
            automatic_stable_mutation=False,
            automatic_external_action=False,
            network_enabled=False,
            llm_enabled=False,
            gpu_enabled=False,
            persist_raw_text=False,
            use_private_credentials=False,
            allow_paid_api=False,
        )


class SelfOptimizationLoopR47:
    """Closed feedback loop over R4.6 transfer evidence.

    R4.7 plans bounded probes, watches real outcomes already recorded by R4.6,
    updates confidence/priority, retires failing transfers, and emits evidence-only
    handoffs for the governed R4.0-R4.4 evolution chain. It never executes a probe,
    installs a resource, promotes Stable, performs network access, invokes an LLM,
    or mutates Stable by itself.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.settings_path = self.root / "data" / "settings" / "self_optimization_loop_r47.json"
        self.base = self.root / "data" / "learning"
        self.base.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "self_optimization_loop_r47.sqlite"
        self.report_path = self.base / "self_optimization_loop_r47.json"
        self.report_md_path = self.base / "self_optimization_loop_r47.md"
        self.active_probes_path = self.root / "data" / "evolution" / "self_optimization_r47_active_probes.json"
        self.handoff_path = self.root / "data" / "evolution" / "self_optimization_r47_handoff.json"
        self._initialize()

    def config(self) -> OptimizationLoopConfig:
        return OptimizationLoopConfig.from_mapping(_read_json(self.settings_path))

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    @contextlib.contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS optimization_candidates(
                    transfer_id TEXT PRIMARY KEY,
                    source_domain TEXT NOT NULL,
                    target_domain TEXT NOT NULL,
                    knowledge_kind TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    r46_state TEXT NOT NULL,
                    effective_confidence REAL NOT NULL,
                    sample_count INTEGER NOT NULL,
                    outcome_count INTEGER NOT NULL,
                    success_count INTEGER NOT NULL,
                    failure_count INTEGER NOT NULL,
                    success_rate REAL NOT NULL,
                    priority REAL NOT NULL,
                    loop_state TEXT NOT NULL,
                    decision_reason TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r47_candidate_state_priority
                    ON optimization_candidates(loop_state, priority DESC);

                CREATE TABLE IF NOT EXISTS optimization_events(
                    event_id TEXT PRIMARY KEY,
                    transfer_id TEXT NOT NULL,
                    loop_state TEXT NOT NULL,
                    priority REAL NOT NULL,
                    outcome_count INTEGER NOT NULL,
                    success_count INTEGER NOT NULL,
                    failure_count INTEGER NOT NULL,
                    observed_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r47_events_transfer
                    ON optimization_events(transfer_id, observed_at);
                """
            )

    def _r46_rows(self) -> list[dict[str, Any]]:
        path = self.root / "data" / "learning" / "cross_domain_learning_r46.sqlite"
        if not path.is_file():
            return []
        connection = sqlite3.connect(path, timeout=15.0)
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(
                """SELECT transfer_id,source_domain,target_domain,knowledge_kind,fingerprint,
                    effective_confidence,sample_count,state,outcome_count,success_count,failure_count,
                    updated_at FROM cross_domain_transfers ORDER BY effective_confidence DESC, sample_count DESC"""
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()

    @staticmethod
    def _posterior_success_rate(success_count: int, outcome_count: int) -> float:
        return (max(0, success_count) + 1.0) / (max(0, outcome_count) + 2.0)

    def _decision(self, row: dict[str, Any], cfg: OptimizationLoopConfig) -> tuple[str, str, float, float]:
        confidence = _clamp(float(row.get("effective_confidence") or 0.0))
        samples = max(1, int(row.get("sample_count") or 1))
        outcomes = max(0, int(row.get("outcome_count") or 0))
        successes = max(0, int(row.get("success_count") or 0))
        failures = max(0, int(row.get("failure_count") or 0))
        r46_state = str(row.get("state") or "")
        success_rate = self._posterior_success_rate(successes, outcomes)
        sample_factor = min(1.0, math.log2(samples + 1) / 4.0)
        outcome_factor = min(1.0, outcomes / max(2.0, float(cfg.min_validated_outcomes)))
        failure_penalty = min(0.35, failures * 0.10)
        priority = _clamp(0.62 * confidence + 0.18 * sample_factor + 0.20 * success_rate * outcome_factor - failure_penalty)

        if failures >= cfg.max_failures_before_retire and success_rate < cfg.min_success_rate:
            return "retired_after_failures", "failure_limit_reached", priority, success_rate
        if (
            outcomes >= cfg.min_validated_outcomes
            and r46_state == "validated_for_consumer_probe"
            and success_rate >= cfg.min_success_rate
            and confidence >= cfg.min_handoff_confidence
        ):
            return "validated_for_evolution_handoff", "real_outcomes_validated", priority, success_rate
        if (
            cfg.automatic_probe_planning
            and r46_state in {"eligible_for_consumer_probe", "validated_for_consumer_probe"}
            and confidence >= cfg.min_probe_confidence
        ):
            return "active_bounded_probe", "confidence_gate_passed", priority, success_rate
        if outcomes > 0:
            return "watchlist_after_outcome", "more_real_outcomes_required", priority, success_rate
        return "watchlist", "more_evidence_required", priority, success_rate

    def refresh_candidates(self) -> dict[str, int]:
        cfg = self.config()
        rows = self._r46_rows()
        created = 0
        updated = 0
        now = utc_now()
        for row in rows:
            transfer_id = str(row.get("transfer_id") or "")
            if not transfer_id:
                continue
            loop_state, reason, priority, success_rate = self._decision(row, cfg)
            fingerprint = str(row.get("fingerprint") or "")
            if len(fingerprint) > 64 or any(ch.isspace() for ch in fingerprint):
                fingerprint = _sha(fingerprint)[:32]
            with self._connection() as connection:
                existing = connection.execute(
                    "SELECT transfer_id,loop_state,priority,outcome_count,success_count,failure_count FROM optimization_candidates WHERE transfer_id=?",
                    (transfer_id,),
                ).fetchone()
                first_seen = now if existing is None else connection.execute(
                    "SELECT first_seen_at FROM optimization_candidates WHERE transfer_id=?", (transfer_id,)
                ).fetchone()[0]
                connection.execute(
                    """INSERT INTO optimization_candidates(
                        transfer_id,source_domain,target_domain,knowledge_kind,fingerprint,r46_state,
                        effective_confidence,sample_count,outcome_count,success_count,failure_count,
                        success_rate,priority,loop_state,decision_reason,first_seen_at,last_seen_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(transfer_id) DO UPDATE SET
                        source_domain=excluded.source_domain,target_domain=excluded.target_domain,
                        knowledge_kind=excluded.knowledge_kind,fingerprint=excluded.fingerprint,
                        r46_state=excluded.r46_state,effective_confidence=excluded.effective_confidence,
                        sample_count=excluded.sample_count,outcome_count=excluded.outcome_count,
                        success_count=excluded.success_count,failure_count=excluded.failure_count,
                        success_rate=excluded.success_rate,priority=excluded.priority,
                        loop_state=excluded.loop_state,decision_reason=excluded.decision_reason,
                        last_seen_at=excluded.last_seen_at""",
                    (
                        transfer_id,
                        str(row.get("source_domain") or ""),
                        str(row.get("target_domain") or ""),
                        str(row.get("knowledge_kind") or ""),
                        fingerprint,
                        str(row.get("state") or ""),
                        _clamp(float(row.get("effective_confidence") or 0.0)),
                        max(1, int(row.get("sample_count") or 1)),
                        max(0, int(row.get("outcome_count") or 0)),
                        max(0, int(row.get("success_count") or 0)),
                        max(0, int(row.get("failure_count") or 0)),
                        success_rate,
                        priority,
                        loop_state,
                        reason,
                        first_seen,
                        now,
                    ),
                )
                event_id = _sha(
                    transfer_id,
                    loop_state,
                    round(priority, 6),
                    int(row.get("outcome_count") or 0),
                    int(row.get("success_count") or 0),
                    int(row.get("failure_count") or 0),
                )[:40]
                connection.execute(
                    """INSERT OR IGNORE INTO optimization_events(
                        event_id,transfer_id,loop_state,priority,outcome_count,success_count,failure_count,observed_at
                    ) VALUES(?,?,?,?,?,?,?,?)""",
                    (
                        event_id,
                        transfer_id,
                        loop_state,
                        priority,
                        max(0, int(row.get("outcome_count") or 0)),
                        max(0, int(row.get("success_count") or 0)),
                        max(0, int(row.get("failure_count") or 0)),
                        now,
                    ),
                )
            if existing is None:
                created += 1
            else:
                updated += 1
        return {"r46_seen": len(rows), "created": created, "updated": updated}

    def active_probes(self, target_domain: str | None = None) -> list[dict[str, Any]]:
        cfg = self.config()
        where = "WHERE loop_state='active_bounded_probe'"
        args: list[Any] = []
        if target_domain:
            where += " AND target_domain=?"
            args.append(str(target_domain))
        args.append(cfg.max_active_probes)
        with self._connection() as connection:
            rows = connection.execute(
                f"SELECT * FROM optimization_candidates {where} ORDER BY priority DESC,effective_confidence DESC LIMIT ?",
                args,
            ).fetchall()
        return [self._public_row(row, "consumer_may_run_bounded_probe") for row in rows]

    def evolution_candidates(self) -> list[dict[str, Any]]:
        cfg = self.config()
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT * FROM optimization_candidates
                   WHERE loop_state='validated_for_evolution_handoff'
                   ORDER BY priority DESC,effective_confidence DESC LIMIT ?""",
                (cfg.max_handoff_candidates,),
            ).fetchall()
        return [self._public_row(row, "submit_evidence_to_r41_mutation_lab") for row in rows]

    @staticmethod
    def _public_row(row: sqlite3.Row, action: str) -> dict[str, Any]:
        return {
            "transfer_id": str(row["transfer_id"]),
            "source_domain": str(row["source_domain"]),
            "target_domain": str(row["target_domain"]),
            "knowledge_kind": str(row["knowledge_kind"]),
            "fingerprint": str(row["fingerprint"]),
            "effective_confidence": round(float(row["effective_confidence"]), 6),
            "sample_count": int(row["sample_count"]),
            "outcome_count": int(row["outcome_count"]),
            "success_count": int(row["success_count"]),
            "failure_count": int(row["failure_count"]),
            "success_rate": round(float(row["success_rate"]), 6),
            "priority": round(float(row["priority"]), 6),
            "loop_state": str(row["loop_state"]),
            "decision_reason": str(row["decision_reason"]),
            "consumer_action": action,
        }

    def record_probe_outcome(
        self,
        transfer_id: str,
        *,
        success: bool,
        gain: float = 0.0,
        cost_delta: float = 0.0,
        observed_at: str | None = None,
    ) -> dict[str, Any]:
        from novelfinder.services.cross_domain_learning_r46 import CrossDomainLearningR46

        result = CrossDomainLearningR46(self.root).observe_transfer(
            transfer_id,
            success=bool(success),
            gain=float(gain),
            cost_delta=float(cost_delta),
            observed_at=observed_at,
        )
        refresh = self.refresh_candidates()
        return {
            "version": VERSION,
            "r46_outcome": result,
            "refresh": refresh,
            "automatic_probe_execution": False,
            "automatic_stable_mutation": False,
            "automatic_promotion": False,
        }

    def summary(self) -> dict[str, Any]:
        with self._connection() as connection:
            counts = connection.execute(
                """SELECT
                    COUNT(*) AS candidate_count,
                    SUM(CASE WHEN loop_state='active_bounded_probe' THEN 1 ELSE 0 END) AS active_count,
                    SUM(CASE WHEN loop_state='validated_for_evolution_handoff' THEN 1 ELSE 0 END) AS validated_count,
                    SUM(CASE WHEN loop_state='retired_after_failures' THEN 1 ELSE 0 END) AS retired_count,
                    SUM(outcome_count) AS outcome_count
                   FROM optimization_candidates"""
            ).fetchone()
        cfg = self.config()
        return {
            "version": VERSION,
            "state": "ready" if cfg.enabled else "disabled",
            "candidate_count": int((counts["candidate_count"] if counts else 0) or 0),
            "active_probe_count": int((counts["active_count"] if counts else 0) or 0),
            "validated_handoff_count": int((counts["validated_count"] if counts else 0) or 0),
            "retired_count": int((counts["retired_count"] if counts else 0) or 0),
            "observed_outcome_count": int((counts["outcome_count"] if counts else 0) or 0),
            "active_probes": self.active_probes(),
            "evolution_handoff_candidates": self.evolution_candidates(),
            "closed_loop_feedback": True,
            "automatic_probe_planning": bool(cfg.automatic_probe_planning),
            "automatic_probe_execution": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "automatic_external_action": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
            "private_credentials_used": False,
            "paid_api_used": False,
            "raw_text_persisted": False,
            "r44_human_approval_preserved": True,
        }

    def run_cycle(self) -> dict[str, Any]:
        cfg = self.config()
        if not cfg.enabled:
            report = self.summary()
            report["generated_at"] = utc_now()
            return report
        refresh = self.refresh_candidates()
        report = self.summary()
        report["generated_at"] = utc_now()
        report["refresh"] = refresh
        _atomic_json(self.report_path, report)
        _atomic_json(
            self.active_probes_path,
            {
                "version": VERSION,
                "generated_at": report["generated_at"],
                "purpose": "bounded probe contracts only; consumers must report real outcomes through R4.6/R4.7",
                "probes": report["active_probes"],
                "automatic_probe_execution": False,
                "stable_mutation": False,
                "network_used": False,
            },
        )
        _atomic_json(
            self.handoff_path,
            {
                "version": VERSION,
                "generated_at": report["generated_at"],
                "purpose": "validated evidence handoff to governed R4.1 mutation lab and R4.2/R4.3/R4.4 evaluation chain",
                "candidates": report["evolution_handoff_candidates"],
                "automatic_install": False,
                "automatic_promotion": False,
                "automatic_stable_mutation": False,
                "human_approval_r44_required": True,
                "network_used": False,
                "private_credentials_used": False,
                "paid_api_used": False,
            },
        )
        self._write_markdown(report)
        return report

    def _write_markdown(self, report: dict[str, Any]) -> None:
        lines = [
            "# NovelFinder Self-Optimization Loop R4.7",
            "",
            f"- Candidates: {report.get('candidate_count', 0)}",
            f"- Active bounded probes: {report.get('active_probe_count', 0)}",
            f"- Validated evolution handoffs: {report.get('validated_handoff_count', 0)}",
            f"- Retired after failures: {report.get('retired_count', 0)}",
            f"- Observed target outcomes: {report.get('observed_outcome_count', 0)}",
            "- Closed-loop feedback: yes",
            "- Automatic probe planning: yes",
            "- Automatic probe execution: no",
            "- Stable mutation / promotion: no",
            "- Network / LLM / GPU: no",
            "",
            "## Active bounded probes",
        ]
        for item in report.get("active_probes") or []:
            lines.append(
                f"- {item['source_domain']} -> {item['target_domain']} | {item['knowledge_kind']} | priority={item['priority']:.3f} | confidence={item['effective_confidence']:.3f}"
            )
        lines.extend(["", "## Validated evolution handoff candidates"])
        for item in report.get("evolution_handoff_candidates") or []:
            lines.append(
                f"- {item['target_domain']} | outcomes={item['outcome_count']} | success_rate={item['success_rate']:.3f} | priority={item['priority']:.3f}"
            )
        self.report_md_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.report_md_path.with_name(self.report_md_path.name + f".r47-{os.getpid()}.tmp")
        atomic_text_write(
            self.report_md_path,
            "\n".join(lines) + "\n",
            domain="self_optimization_report",
            critical=False,
        )


def record_optimization_probe_outcome(
    root: Path | str,
    transfer_id: str,
    *,
    success: bool,
    gain: float = 0.0,
    cost_delta: float = 0.0,
    observed_at: str | None = None,
) -> dict[str, Any]:
    return SelfOptimizationLoopR47(root).record_probe_outcome(
        transfer_id,
        success=success,
        gain=gain,
        cost_delta=cost_delta,
        observed_at=observed_at,
    )
