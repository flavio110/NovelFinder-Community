from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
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
from typing import Any, Iterable

VERSION = "4.6"

DOMAINS = (
    "research",
    "acquisition",
    "translation",
    "dubbing_tts",
    "voice_identity",
    "audio_video",
    "maintenance_recovery",
    "diagnostics_observability",
    "resource_intelligence",
    "evolutionary_optimization",
)

TRANSFER_MATRIX: dict[tuple[str, str], tuple[str, ...]] = {
    ("research", "search_strategy"): ("acquisition", "maintenance_recovery", "diagnostics_observability"),
    ("acquisition", "source_quality"): ("research", "maintenance_recovery"),
    ("translation", "phrasing_quality"): ("dubbing_tts", "voice_identity", "audio_video"),
    ("dubbing_tts", "timing_segmentation"): ("translation", "voice_identity", "audio_video"),
    ("voice_identity", "voice_fit"): ("dubbing_tts", "translation"),
    ("audio_video", "media_quality"): ("dubbing_tts", "voice_identity", "translation"),
    ("maintenance_recovery", "retry_recovery"): ("research", "acquisition", "resource_intelligence", "diagnostics_observability"),
    ("diagnostics_observability", "failure_pattern"): ("maintenance_recovery", "research"),
    ("resource_intelligence", "resource_quality"): ("research", "translation", "dubbing_tts", "audio_video", "maintenance_recovery"),
    ("evolutionary_optimization", "experiment_outcome"): ("resource_intelligence", "diagnostics_observability", "research"),
}

SENSITIVE_KEY_PARTS = (
    "prompt", "query", "text", "secret", "token", "password", "credential", "api_key",
    "apikey", "authorization", "cookie", "session", "email", "phone", "address", "url",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _epoch(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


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
    temp = path.with_name(path.name + f".r46-{os.getpid()}.tmp")
    atomic_text_write(
        path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        domain="cross_domain_learning_report",
        critical=False,
    )


def _safe_label(value: Any, limit: int = 50) -> str:
    text = " ".join(str(value or "").split()).strip()
    if len(text) > limit:
        return "sha256:" + hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:24]
    return text


def _safe_payload(value: dict[str, Any] | None) -> dict[str, Any]:
    """Keep only short operational metadata; never persist raw prompts, secrets or free text."""
    out: dict[str, Any] = {}
    for raw_key, raw_value in (value or {}).items():
        key = _safe_label(raw_key, 80)
        low = key.casefold()
        if not key or any(part in low for part in SENSITIVE_KEY_PARTS):
            continue
        if isinstance(raw_value, bool) or raw_value is None:
            out[key] = raw_value
        elif isinstance(raw_value, (int, float)):
            out[key] = raw_value
        elif isinstance(raw_value, str):
            out[key] = _safe_label(raw_value, 120)
        elif isinstance(raw_value, (list, tuple)):
            safe_items = []
            for item in list(raw_value)[:16]:
                if isinstance(item, (bool, int, float)) or item is None:
                    safe_items.append(item)
                elif isinstance(item, str):
                    safe_items.append(_safe_label(item, 80))
            out[key] = safe_items
    return out


@dataclass(frozen=True)
class CrossDomainConfig:
    enabled: bool = False
    min_source_confidence: float = 0.52
    min_transfer_confidence: float = 0.58
    min_samples: int = 2
    confidence_half_life_days: float = 30.0
    max_age_days: float = 120.0
    max_transfers_per_cycle: int = 80
    automatic_apply: bool = False
    automatic_stable_mutation: bool = False
    network_enabled: bool = False
    persist_raw_text: bool = False
    use_private_credentials: bool = False
    allow_paid_api: bool = False

    @classmethod
    def from_mapping(cls, value: dict[str, Any] | None) -> "CrossDomainConfig":
        data = dict(value or {})
        kwargs = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        # `enabled` defaults to an unresolved policy id when no override file
        # sets it; every other sentinel-backed field below is already forced
        # to a concrete value regardless, so only this one needs a safe
        # fallback before bool() would otherwise raise on it.
        kwargs.setdefault("enabled", False)
        cfg = cls(**kwargs)
        return CrossDomainConfig(
            enabled=bool(cfg.enabled),
            min_source_confidence=_clamp(float(cfg.min_source_confidence), 0.30, 0.95),
            min_transfer_confidence=_clamp(float(cfg.min_transfer_confidence), 0.35, 0.98),
            min_samples=max(1, min(20, int(cfg.min_samples))),
            confidence_half_life_days=max(1.0, min(365.0, float(cfg.confidence_half_life_days))),
            max_age_days=max(7.0, min(730.0, float(cfg.max_age_days))),
            max_transfers_per_cycle=max(5, min(500, int(cfg.max_transfers_per_cycle))),
            automatic_apply=False,
            automatic_stable_mutation=False,
            network_enabled=False,
            persist_raw_text=False,
            use_private_credentials=False,
            allow_paid_api=False,
        )


class CrossDomainLearningR46:
    """Evidence-gated knowledge transfer between NovelFinder domains.

    R4.6 learns from operational outcomes already produced by the system. It does
    not execute network requests, does not invoke an LLM, does not install a
    discovered resource, and does not mutate Stable. A transfer is a recommendation
    for a bounded probe only; real target-domain outcomes remain authoritative.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.settings_path = self.root / "data" / "settings" / "cross_domain_learning_r46.json"
        self.base = self.root / "data" / "learning"
        self.base.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "cross_domain_learning_r46.sqlite"
        self.report_path = self.base / "cross_domain_learning_r46.json"
        self.report_md_path = self.base / "cross_domain_learning_r46.md"
        self.handoff_path = self.root / "data" / "evolution" / "cross_domain_learning_r46_handoff.json"
        self._initialize()

    def config(self) -> CrossDomainConfig:
        return CrossDomainConfig.from_mapping(_read_json(self.settings_path))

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
                CREATE TABLE IF NOT EXISTS cross_domain_evidence(
                    event_id TEXT PRIMARY KEY,
                    source_key TEXT NOT NULL UNIQUE,
                    source_domain TEXT NOT NULL,
                    knowledge_kind TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    signal REAL NOT NULL,
                    confidence REAL NOT NULL,
                    sample_count INTEGER NOT NULL,
                    observed_at TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r46_evidence_domain_kind
                    ON cross_domain_evidence(source_domain, knowledge_kind, observed_at);

                CREATE TABLE IF NOT EXISTS cross_domain_transfers(
                    transfer_id TEXT PRIMARY KEY,
                    source_event_id TEXT NOT NULL,
                    source_domain TEXT NOT NULL,
                    target_domain TEXT NOT NULL,
                    knowledge_kind TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    base_confidence REAL NOT NULL,
                    effective_confidence REAL NOT NULL,
                    sample_count INTEGER NOT NULL,
                    state TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    outcome_count INTEGER NOT NULL DEFAULT 0,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    last_outcome_at TEXT,
                    FOREIGN KEY(source_event_id) REFERENCES cross_domain_evidence(event_id)
                );
                CREATE INDEX IF NOT EXISTS idx_r46_transfer_target_state
                    ON cross_domain_transfers(target_domain, state, effective_confidence);

                CREATE TABLE IF NOT EXISTS cross_domain_outcomes(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    transfer_id TEXT NOT NULL,
                    success INTEGER NOT NULL,
                    gain REAL NOT NULL,
                    cost_delta REAL NOT NULL,
                    observed_at TEXT NOT NULL,
                    FOREIGN KEY(transfer_id) REFERENCES cross_domain_transfers(transfer_id)
                );
                """
            )

    def record_evidence(
        self,
        *,
        source_key: str,
        source_domain: str,
        knowledge_kind: str,
        fingerprint: str,
        signal: float,
        confidence: float,
        sample_count: int,
        provenance: str,
        payload: dict[str, Any] | None = None,
        observed_at: str | None = None,
    ) -> dict[str, Any]:
        if source_domain not in DOMAINS:
            raise ValueError(f"unknown source domain: {source_domain}")
        source_key = _safe_label(source_key, 400)
        if not source_key:
            raise ValueError("source_key required")
        knowledge_kind = _safe_label(knowledge_kind, 80)
        if not knowledge_kind:
            raise ValueError("knowledge_kind required")
        observed = observed_at or utc_now()
        fp = _sha(source_domain, knowledge_kind, fingerprint)[:32]
        safe = _safe_payload(payload)
        event_id = _sha(source_key, source_domain, knowledge_kind, fp, observed)[:40]
        row = (
            event_id,
            source_key,
            source_domain,
            knowledge_kind,
            fp,
            float(signal),
            _clamp(confidence),
            max(1, int(sample_count)),
            observed,
            _safe_label(provenance, 100),
            json.dumps(safe, ensure_ascii=False, sort_keys=True),
            utc_now(),
        )
        with self._connection() as connection:
            before = connection.total_changes
            connection.execute(
                """INSERT OR IGNORE INTO cross_domain_evidence(
                    event_id,source_key,source_domain,knowledge_kind,fingerprint,signal,confidence,
                    sample_count,observed_at,provenance,payload_json,created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                row,
            )
            inserted = connection.total_changes > before
        return {"event_id": event_id, "inserted": inserted, "fingerprint": fp}

    def _ingest_r38_research(self) -> int:
        path = self.root / "data" / "learning" / "resource_research_observation_ledger_r38.json"
        data = _read_json(path)
        inserted = 0
        for event in (data.get("events") or [])[-500:]:
            if not isinstance(event, dict):
                continue
            event_id = str(event.get("event_id") or "")
            if not event_id:
                continue
            query_count = max(1, int(event.get("query_count") or 1))
            gain = float(event.get("score_gain") or 0.0)
            sufficient = bool(event.get("quality_sufficient_after"))
            confidence = _clamp(0.54 + min(0.22, abs(gain) * 0.8) + (0.12 if sufficient else 0.0))
            result = self.record_evidence(
                source_key="r38:" + event_id,
                source_domain="research",
                knowledge_kind="search_strategy",
                fingerprint=str(event.get("strategy_profile_id") or event_id),
                signal=gain,
                confidence=confidence,
                sample_count=max(2, query_count),
                provenance="resource_research_observation_ledger_r38",
                observed_at=str(event.get("observed_at") or utc_now()),
                payload={
                    "planner_class": event.get("planner_class"),
                    "evidence_gain_class": event.get("evidence_gain_class"),
                    "strategy_profile_id": event.get("strategy_profile_id"),
                    "query_count": query_count,
                    "quality_sufficient_after": sufficient,
                },
            )
            inserted += int(result["inserted"])
        return inserted

    def _targets_from_capabilities(self, capabilities: Iterable[Any]) -> list[str]:
        targets: list[str] = []
        for raw in capabilities:
            cap = policy_dynamic_value('dyn_b60f43f642e4d0653e39c62d', str(raw or "").casefold())
            if any(x in cap for x in ("search", "embedding", "rerank", "generation")):
                targets.append("research")
            if "translat" in cap or "language" in cap:
                targets.append("translation")
            if any(x in cap for x in ("speech", "tts", "audio")):
                targets.append("dubbing_tts")
            if any(x in cap for x in ("vision", "image", "video")):
                targets.append("audio_video")
        return list(dict.fromkeys(targets))[:6]

    def _ingest_r45_scout(self) -> int:
        path = self.root / "data" / "resource_intelligence" / "technology_scout_r45.json"
        data = _read_json(path)
        generated = str(data.get("generated_at") or utc_now())
        inserted = 0
        for item in (data.get("shortlist") or [])[:100]:
            if not isinstance(item, dict):
                continue
            resource_id = policy_dynamic_value('dyn_ee2c83a2f64fea8ae2ffd7c4', str(item.get("resource_id") or item.get("external_id") or ""))
            if not resource_id:
                continue
            fitness = _clamp(float(item.get("fitness") or 0.0))
            verification = _clamp(float(item.get("verification_score") or 0.0))
            reliability = _clamp(float(item.get("reliability") or 0.0))
            confidence = _clamp(0.35 * fitness + 0.35 * verification + 0.30 * reliability)
            targets = self._targets_from_capabilities(item.get("capabilities") or [])
            result = self.record_evidence(
                source_key=f"r45:{resource_id}:{generated}",
                source_domain="resource_intelligence",
                knowledge_kind="resource_quality",
                fingerprint=resource_id,
                signal=fitness,
                confidence=confidence,
                sample_count=2 if bool(item.get("installed")) else 1,
                provenance="technology_scout_r45",
                observed_at=generated,
                payload={
                    "kind": item.get("kind"),
                    "provider": item.get("provider"),
                    "decision": item.get("decision"),
                    "hardware_fit": item.get("hardware_fit"),
                    "capabilities": item.get("capabilities") or [],
                    "target_domains": targets,
                    "installed": bool(item.get("installed")),
                },
            )
            inserted += int(result["inserted"])
        return inserted

    def _ingest_failure_learning(self) -> int:
        try:
            from novelfinder.services.resource_failure_learning import ResourceFailureLearning
            summary = ResourceFailureLearning(self.root).summary()
        except Exception:
            return 0
        inserted = 0
        for row in summary.get("recent") or []:
            if not isinstance(row, dict):
                continue
            case_id = str(row.get("case_id") or "")
            if not case_id:
                continue
            occurrences = max(1, int(row.get("occurrence_count") or 1))
            recovered = max(0, int(row.get("recovered_count") or 0))
            signal = recovered / occurrences
            confidence = _clamp(0.45 + 0.10 * math.log2(occurrences + 1) + 0.25 * signal)
            result = self.record_evidence(
                source_key=f"r14:{case_id}:{row.get('last_seen_at')}:{recovered}",
                source_domain="maintenance_recovery",
                knowledge_kind="retry_recovery",
                fingerprint="|".join([str(row.get("provider") or ""), str(row.get("stage") or ""), str(row.get("error_type") or "")]),
                signal=signal,
                confidence=confidence,
                sample_count=occurrences,
                provenance="resource_failure_learning_r14",
                observed_at=str(row.get("last_seen_at") or utc_now()),
                payload={
                    "provider": row.get("provider"),
                    "stage": row.get("stage"),
                    "error_type": row.get("error_type"),
                    "status": row.get("status"),
                    "occurrence_count": occurrences,
                    "recovered_count": recovered,
                },
            )
            inserted += int(result["inserted"])
        return inserted

    def _ingest_evolution(self) -> int:
        inserted = 0
        adapters = (
            ("r28", "resource_predictive_evolution", "ResourcePredictiveEvolution"),
            ("r29", "resource_causal_evolution", "ResourceCausalEvolution"),
        )
        for prefix, module_name, class_name in adapters:
            try:
                module = __import__(f"novelfinder.services.{module_name}", fromlist=[class_name])
                cls = getattr(module, class_name)
                summary = cls(self.root).summary(limit=20)
            except Exception:
                continue
            for row in summary.get("lanes") or []:
                if not isinstance(row, dict):
                    continue
                lane = str(row.get("lane") or "")
                if not lane:
                    continue
                observations = max(1, int(row.get("observations") or 1))
                if prefix == "r28":
                    confidence = _clamp(float(row.get("confidence") or 0.0))
                    signal = float(row.get("utility") or row.get("expected_gain") or 0.0)
                    safe = {
                        "lane": lane,
                        "mode": row.get("mode"),
                        "uncertainty": row.get("uncertainty"),
                        "observations": observations,
                    }
                else:
                    confidence = _clamp(float(row.get("confidence") or 0.0))
                    signal = float(row.get("expected_effect") or 0.0)
                    safe = {
                        "lane": lane,
                        "design": row.get("design"),
                        "information_gain": row.get("information_gain"),
                        "observations": observations,
                    }
                result = self.record_evidence(
                    source_key=f"{prefix}:{lane}:{row.get('updated_at')}:{observations}",
                    source_domain="evolutionary_optimization",
                    knowledge_kind="experiment_outcome",
                    fingerprint=f"{prefix}:{lane}",
                    signal=signal,
                    confidence=confidence,
                    sample_count=observations,
                    provenance=f"{module_name}",
                    observed_at=str(row.get("updated_at") or utc_now()),
                    payload=safe,
                )
                inserted += int(result["inserted"])
        return inserted

    def ingest_existing_sources(self) -> dict[str, int]:
        return {
            "research_r38": self._ingest_r38_research(),
            "technology_scout_r45": self._ingest_r45_scout(),
            "failure_learning_r14": self._ingest_failure_learning(),
            "evolution_r28_r29": self._ingest_evolution(),
        }

    def _targets_for(self, row: sqlite3.Row) -> list[str]:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except Exception:
            payload = {}
        explicit = payload.get("target_domains") if isinstance(payload, dict) else None
        targets = [str(x) for x in (explicit or []) if str(x) in DOMAINS]
        if not targets:
            targets = list(TRANSFER_MATRIX.get((str(row["source_domain"]), str(row["knowledge_kind"])), ()))
        return [x for x in dict.fromkeys(targets) if x != str(row["source_domain"])]

    def _effective_confidence(self, row: sqlite3.Row, *, now_epoch: float | None = None) -> tuple[float, str]:
        cfg = self.config()
        now_epoch = now_epoch if now_epoch is not None else datetime.now(timezone.utc).timestamp()
        observed = _epoch(row["observed_at"])
        age_days = max(0.0, (now_epoch - observed) / 86400.0) if observed else cfg.max_age_days + 1
        if age_days > cfg.max_age_days:
            return 0.0, "expired_evidence"
        decay = 0.5 ** (age_days / cfg.confidence_half_life_days)
        samples = max(1, int(row["sample_count"]))
        sample_factor = min(1.0, 0.70 + 0.12 * math.log2(samples + 1))
        effective = _clamp(float(row["confidence"]) * decay * sample_factor)
        return effective, "fresh_evidence"

    def propose_transfers(self) -> dict[str, Any]:
        cfg = self.config()
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM cross_domain_evidence ORDER BY observed_at DESC LIMIT 2000"
            ).fetchall()
        created = 0
        eligible = 0
        watch = 0
        expired = 0
        now = utc_now()
        for row in rows:
            if created >= cfg.max_transfers_per_cycle:
                break
            effective, freshness = self._effective_confidence(row)
            samples = int(row["sample_count"])
            if freshness == "expired_evidence":
                expired += 1
                continue
            if float(row["confidence"]) < cfg.min_source_confidence:
                continue
            for target in self._targets_for(row):
                transfer_id = _sha(row["event_id"], target)[:40]
                state = "eligible_for_consumer_probe" if effective >= cfg.min_transfer_confidence and samples >= cfg.min_samples else "watchlist"
                reason = "confidence_and_samples_passed" if state.startswith("eligible") else "needs_more_evidence"
                with self._connection() as connection:
                    before = connection.total_changes
                    connection.execute(
                        """INSERT OR IGNORE INTO cross_domain_transfers(
                            transfer_id,source_event_id,source_domain,target_domain,knowledge_kind,fingerprint,
                            base_confidence,effective_confidence,sample_count,state,reason,created_at,updated_at
                        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            transfer_id, row["event_id"], row["source_domain"], target, row["knowledge_kind"], row["fingerprint"],
                            float(row["confidence"]), effective, samples, state, reason, now, now,
                        ),
                    )
                    was_created = connection.total_changes > before
                    if not was_created:
                        connection.execute(
                            "UPDATE cross_domain_transfers SET effective_confidence=?,sample_count=?,state=?,reason=?,updated_at=? WHERE transfer_id=? AND outcome_count=0",
                            (effective, samples, state, reason, now, transfer_id),
                        )
                if was_created:
                    created += 1
                if state.startswith("eligible"):
                    eligible += 1
                else:
                    watch += 1
        return {"created": created, "eligible_seen": eligible, "watch_seen": watch, "expired_evidence": expired}

    def observe_transfer(self, transfer_id: str, *, success: bool, gain: float = 0.0, cost_delta: float = 0.0, observed_at: str | None = None) -> dict[str, Any]:
        stamp = observed_at or utc_now()
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM cross_domain_transfers WHERE transfer_id=?", (transfer_id,)).fetchone()
            if row is None:
                raise ValueError("unknown transfer")
            connection.execute(
                "INSERT INTO cross_domain_outcomes(transfer_id,success,gain,cost_delta,observed_at) VALUES(?,?,?,?,?)",
                (transfer_id, 1 if success else 0, float(gain), float(cost_delta), stamp),
            )
            outcome_count = int(row["outcome_count"]) + 1
            success_count = int(row["success_count"]) + (1 if success else 0)
            failure_count = int(row["failure_count"]) + (0 if success else 1)
            posterior = (success_count + 1.0) / (outcome_count + 2.0)
            gain_factor = 1.0 + max(-0.15, min(0.15, float(gain) * 0.10))
            effective = _clamp(float(row["base_confidence"]) * (0.55 + 0.45 * posterior) * gain_factor)
            cfg = self.config()
            state = "validated_for_consumer_probe" if outcome_count >= 2 and posterior >= 0.60 and effective >= cfg.min_transfer_confidence else "watchlist_after_outcome"
            connection.execute(
                """UPDATE cross_domain_transfers SET effective_confidence=?,state=?,reason=?,outcome_count=?,
                    success_count=?,failure_count=?,last_outcome_at=?,updated_at=? WHERE transfer_id=?""",
                (effective, state, "real_target_outcome_recorded", outcome_count, success_count, failure_count, stamp, stamp, transfer_id),
            )
        return {
            "transfer_id": transfer_id,
            "state": state,
            "effective_confidence": round(effective, 6),
            "outcome_count": outcome_count,
            "success_count": success_count,
            "failure_count": failure_count,
            "automatic_apply": False,
            "stable_mutation": False,
        }

    def recommendations(self, target_domain: str | None = None, *, limit: int = 1) -> list[dict[str, Any]]:
        where = "WHERE state IN ('eligible_for_consumer_probe','validated_for_consumer_probe')"
        args: list[Any] = []
        if target_domain is not None:
            if target_domain not in DOMAINS:
                raise ValueError(f"unknown target domain: {target_domain}")
            where += " AND target_domain=?"
            args.append(target_domain)
        args.append(max(1, min(200, int(limit))))
        with self._connection() as connection:
            rows = connection.execute(
                f"SELECT * FROM cross_domain_transfers {where} ORDER BY effective_confidence DESC, sample_count DESC LIMIT ?",
                args,
            ).fetchall()
        return [
            {
                "transfer_id": row["transfer_id"],
                "source_domain": row["source_domain"],
                "target_domain": row["target_domain"],
                "knowledge_kind": row["knowledge_kind"],
                "fingerprint": row["fingerprint"],
                "effective_confidence": round(float(row["effective_confidence"]), 6),
                "sample_count": int(row["sample_count"]),
                "state": row["state"],
                "outcome_count": int(row["outcome_count"]),
                "consumer_action": "bounded_probe_only",
            }
            for row in rows
        ]

    def summary(self) -> dict[str, Any]:
        with self._connection() as connection:
            counts = connection.execute(
                """SELECT
                    (SELECT COUNT(*) FROM cross_domain_evidence) AS evidence_count,
                    (SELECT COUNT(*) FROM cross_domain_transfers) AS transfer_count,
                    (SELECT COUNT(*) FROM cross_domain_outcomes) AS outcome_count,
                    (SELECT COUNT(*) FROM cross_domain_transfers WHERE state IN ('eligible_for_consumer_probe','validated_for_consumer_probe')) AS eligible_count
                """
            ).fetchone()
            domains = connection.execute(
                "SELECT source_domain,COUNT(*) AS n FROM cross_domain_evidence GROUP BY source_domain ORDER BY source_domain"
            ).fetchall()
            targets = connection.execute(
                "SELECT target_domain,COUNT(*) AS n FROM cross_domain_transfers GROUP BY target_domain ORDER BY target_domain"
            ).fetchall()
        cfg = self.config()
        return {
            "version": VERSION,
            "state": "ready" if cfg.enabled else "disabled",
            "evidence_count": int(counts["evidence_count"] if counts else 0),
            "transfer_count": int(counts["transfer_count"] if counts else 0),
            "outcome_count": int(counts["outcome_count"] if counts else 0),
            "eligible_count": int(counts["eligible_count"] if counts else 0),
            "source_domains": {str(row["source_domain"]): int(row["n"]) for row in domains},
            "target_domains": {str(row["target_domain"]): int(row["n"]) for row in targets},
            "recommendations": self.recommendations(limit=20),
            "automatic_apply": False,
            "automatic_stable_mutation": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
            "private_credentials_used": False,
            "paid_api_used": False,
            "raw_prompt_persisted": False,
            "raw_query_text_persisted": False,
            "confidence_decay": True,
            "real_target_outcome_feedback": True,
            "blind_rule_copying": False,
        }

    def run_cycle(self) -> dict[str, Any]:
        cfg = self.config()
        if not cfg.enabled:
            return self.summary()
        ingested = self.ingest_existing_sources()
        transfers = self.propose_transfers()
        report = self.summary()
        report["generated_at"] = utc_now()
        report["ingested_this_cycle"] = ingested
        report["transfer_refresh"] = transfers
        _atomic_json(self.report_path, report)
        handoff = {
            "version": VERSION,
            "generated_at": report["generated_at"],
            "purpose": "cross-domain evidence input for bounded consumer probes; Stable changes remain R4.0-R4.4 governed",
            "recommendations": report["recommendations"],
            "automatic_apply": False,
            "automatic_stable_mutation": False,
            "network_used": False,
            "private_credentials_used": False,
            "paid_api_used": False,
            "raw_text_persisted": False,
        }
        _atomic_json(self.handoff_path, handoff)
        self._write_markdown(report)
        return report

    def _write_markdown(self, report: dict[str, Any]) -> None:
        lines = [
            "# NovelFinder Cross-Domain Learning R4.6",
            "",
            f"- Evidence: {report.get('evidence_count', 0)}",
            f"- Transfers: {report.get('transfer_count', 0)}",
            f"- Eligible probes: {report.get('eligible_count', 0)}",
            f"- Real outcomes: {report.get('outcome_count', 0)}",
            "- Automatic apply: no",
            "- Stable mutation: no",
            "- Network / LLM / GPU: no",
            "- Raw prompts, queries, secrets: not persisted",
            "",
            "## Top transfer probes",
        ]
        for item in report.get("recommendations") or []:
            lines.append(
                f"- {item['source_domain']} -> {item['target_domain']} | {item['knowledge_kind']} | confidence={item['effective_confidence']:.3f} | samples={item['sample_count']}"
            )
        self.report_md_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.report_md_path.with_name(self.report_md_path.name + f".r46-{os.getpid()}.tmp")
        atomic_text_write(
            self.report_md_path,
            "\n".join(lines) + "\n",
            domain="cross_domain_learning_report",
            critical=False,
        )


def record_domain_outcome(
    root: Path | str,
    *,
    source_domain: str,
    knowledge_kind: str,
    fingerprint: str,
    signal: float,
    confidence: float,
    sample_count: int,
    provenance: str,
    payload: dict[str, Any] | None = None,
    source_key: str | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Public local adapter for translation, dubbing, voice, media and future domains."""
    learner = CrossDomainLearningR46(root)
    source_key = source_key or _sha(source_domain, knowledge_kind, fingerprint, observed_at or utc_now())
    return learner.record_evidence(
        source_key=source_key,
        source_domain=source_domain,
        knowledge_kind=knowledge_kind,
        fingerprint=fingerprint,
        signal=signal,
        confidence=confidence,
        sample_count=sample_count,
        provenance=provenance,
        payload=payload,
        observed_at=observed_at,
    )
