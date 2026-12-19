from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import contextlib
import hashlib
import json
import math
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

VERSION = "1.0.1-resource-intelligence-r2.7-meta-fitness"
OBJECTIVES = (
    "quality",
    "reliability",
    "economy",
    "exploration",
    "recovery",
    "diversity",
    "speed",
)
LANES = (
    "policy_evolution",
    "structural_evolution",
    "module_forge",
    "speciation",
    "genetic_exchange",
    "adaptive_speciation",
    "ecological_selection",
)
DEFAULT_WEIGHTS = {name: 1.0 / len(OBJECTIVES) for name in OBJECTIVES}
LANE_AFFINITY = {
    "policy_evolution": {"quality": 0.20, "reliability": 0.20, "exploration": 0.30, "diversity": 0.15, "speed": 0.15},
    "structural_evolution": {"quality": 0.30, "reliability": 0.15, "exploration": 0.15, "diversity": 0.25, "economy": 0.15},
    "module_forge": {"quality": 0.30, "reliability": 0.25, "economy": 0.15, "speed": 0.20, "recovery": 0.10},
    "speciation": {"quality": 0.15, "exploration": 0.30, "diversity": 0.30, "reliability": 0.10, "economy": 0.15},
    "genetic_exchange": {"reliability": 0.20, "recovery": 0.25, "diversity": 0.25, "quality": 0.15, "economy": 0.15},
    "adaptive_speciation": {"exploration": 0.30, "diversity": 0.30, "economy": 0.15, "quality": 0.15, "speed": 0.10},
    "ecological_selection": {"economy": 0.30, "reliability": 0.20, "recovery": 0.20, "quality": 0.10, "speed": 0.20},
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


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


def _normalize_weights(raw: dict[str, float], minimum: float = 0.05, maximum: float = 0.34) -> dict[str, float]:
    values = {name: max(0.0, float(raw.get(name, 0.0))) for name in OBJECTIVES}
    if sum(values.values()) <= 1e-12:
        values = dict(DEFAULT_WEIGHTS)
    for _ in range(12):
        total = sum(values.values()) or 1.0
        values = {name: value / total for name, value in values.items()}
        values = {name: _clamp(value, minimum, maximum) for name, value in values.items()}
    total = sum(values.values()) or 1.0
    values = {name: value / total for name, value in values.items()}
    return {name: round(values[name], 9) for name in OBJECTIVES}


def _entropy_normalized(counts: dict[str, int]) -> float:
    total = float(sum(max(0, int(value)) for value in counts.values()))
    if total <= 0.0:
        return 0.0
    entropy = 0.0
    for value in counts.values():
        if value <= 0:
            continue
        p = float(value) / total
        entropy -= p * math.log(max(p, 1e-12))
    maximum = math.log(max(2, len(LANES)))
    return _clamp(entropy / maximum, 0.0, 1.0)


class ResourceMetaFitness:
    """Learns which evolutionary objectives deserve more attention.

    The policy changes only objective weights and promotion pressure. It does
    not rewrite Stable source code and all promoted objective profiles retain
    lineage so they can be rolled back.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "resource_meta_fitness.sqlite"
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    @contextlib.contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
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
                CREATE TABLE IF NOT EXISTS meta_policy(
                    id INTEGER PRIMARY KEY CHECK(id=1),
                    generation INTEGER NOT NULL,
                    parent_generation INTEGER,
                    weights_json TEXT NOT NULL,
                    metrics_json TEXT NOT NULL,
                    objective_score REAL NOT NULL,
                    confidence REAL NOT NULL,
                    evidence_count INTEGER NOT NULL,
                    regime TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS meta_history(
                    generation INTEGER PRIMARY KEY,
                    parent_generation INTEGER,
                    weights_json TEXT NOT NULL,
                    metrics_json TEXT NOT NULL,
                    objective_score REAL NOT NULL,
                    confidence REAL NOT NULL,
                    evidence_count INTEGER NOT NULL,
                    regime TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    promoted INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS meta_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event TEXT NOT NULL,
                    from_generation INTEGER,
                    to_generation INTEGER,
                    reason TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )
            row = connection.execute("SELECT id FROM meta_policy WHERE id=1").fetchone()
            if row is None:
                weights = json.dumps(DEFAULT_WEIGHTS, sort_keys=True)
                metrics = json.dumps({}, sort_keys=True)
                stamp = utc_now()
                connection.execute(
                    "INSERT INTO meta_policy(id,generation,parent_generation,weights_json,metrics_json,objective_score,confidence,evidence_count,regime,reason,updated_at) VALUES(1,?,?,?,?,?,?,?,?,?,?)",
                    (0, None, weights, metrics, 0.0, 0.0, 0, "neutral", "sem_evidencia_suficiente", stamp),
                )
                connection.execute(
                    "INSERT OR IGNORE INTO meta_history(generation,parent_generation,weights_json,metrics_json,objective_score,confidence,evidence_count,regime,reason,promoted,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (0, None, weights, metrics, 0.0, 0.0, 0, "neutral", "bootstrap", 1, stamp),
                )

    def _homeostasis_regime(self) -> str:
        database = self.base / "resource_homeostasis.sqlite"
        if not database.is_file():
            return "neutral"
        connection = sqlite3.connect(database, timeout=10.0)
        try:
            row = connection.execute("SELECT regime FROM homeostasis_policy WHERE id=1").fetchone()
            return str(row[0] if row else "neutral")
        except Exception:
            return "neutral"
        finally:
            connection.close()

    def _recent_observations(self, history_hours: float) -> list[dict[str, Any]]:
        database = self.base / "resource_metabolic_autonomy.sqlite"
        if not database.is_file():
            return []
        cutoff = datetime.fromtimestamp(time.time() - max(1.0, float(history_hours)) * 3600.0, timezone.utc).isoformat(timespec="seconds")
        connection = sqlite3.connect(database, timeout=30.0)
        connection.row_factory = sqlite3.Row
        try:
            exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='metabolic_observations'").fetchone()
            if not exists:
                return []
            rows = connection.execute(
                "SELECT id,lane,wall_seconds,success,promoted,gain,observed_at FROM metabolic_observations WHERE observed_at>=? ORDER BY id ASC LIMIT 3000",
                (cutoff,),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()

    def _metrics(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        if n <= 0:
            return {
                "observations": 0,
                "quality": 0.5,
                "reliability": 0.5,
                "economy": 0.5,
                "exploration": 0.5,
                "recovery": 0.5,
                "diversity": 0.5,
                "speed": 0.5,
                "success_rate": 0.5,
                "promotion_rate": 0.0,
                "avg_gain": 0.0,
                "avg_cost": 0.0,
                "lane_coverage": 0.0,
                "recovery_opportunities": 0,
            }
        successes = sum(float(row.get("success") or 0.0) for row in rows)
        promotions = sum(float(row.get("promoted") or 0.0) for row in rows)
        gains = [_clamp(float(row.get("gain") or 0.0), -20.0, 20.0) for row in rows]
        costs = [max(0.0, float(row.get("wall_seconds") or 0.0)) for row in rows]
        success_rate = _clamp(successes / n, 0.0, 1.0)
        promotion_rate = _clamp(promotions / n, 0.0, 1.0)
        avg_gain = sum(gains) / n
        avg_cost = sum(costs) / n
        gain_norm = _clamp((avg_gain + 0.5) / 2.5, 0.0, 1.0)
        quality = _clamp(0.52 * promotion_rate + 0.48 * gain_norm, 0.0, 1.0)
        speed = _clamp(1.0 / (1.0 + avg_cost / 30.0), 0.0, 1.0)
        economy = _clamp((0.45 * success_rate + 0.55 * gain_norm) * (1.0 / (1.0 + avg_cost / 60.0)), 0.0, 1.0)
        lane_counts = {lane: 0 for lane in LANES}
        for row in rows:
            lane = str(row.get("lane") or "")
            if lane in lane_counts:
                lane_counts[lane] += 1
        covered = sum(1 for value in lane_counts.values() if value > 0)
        coverage = covered / max(1, len(LANES))
        diversity = _entropy_normalized(lane_counts)
        exploration = _clamp(0.58 * coverage + 0.42 * diversity, 0.0, 1.0)
        previous_success: dict[str, float] = {}
        recovery_opportunities = 0
        recoveries = 0
        for row in rows:
            lane = str(row.get("lane") or "")
            success = float(row.get("success") or 0.0)
            if lane in previous_success and previous_success[lane] < 0.5:
                recovery_opportunities += 1
                if success >= 0.5:
                    recoveries += 1
            previous_success[lane] = success
        recovery = 0.5 if recovery_opportunities == 0 else _clamp(recoveries / recovery_opportunities, 0.0, 1.0)
        return {
            "observations": n,
            "quality": round(quality, 6),
            "reliability": round(success_rate, 6),
            "economy": round(economy, 6),
            "exploration": round(exploration, 6),
            "recovery": round(recovery, 6),
            "diversity": round(diversity, 6),
            "speed": round(speed, 6),
            "success_rate": round(success_rate, 6),
            "promotion_rate": round(promotion_rate, 6),
            "avg_gain": round(avg_gain, 6),
            "avg_cost": round(avg_cost, 6),
            "lane_coverage": round(coverage, 6),
            "recovery_opportunities": recovery_opportunities,
        }

    def _regime_boost(self, regime: str) -> dict[str, float]:
        boosts = {name: 0.0 for name in OBJECTIVES}
        regime = str(regime or "neutral").casefold()
        if regime == "stagnating":
            boosts.update(exploration=0.22, diversity=0.16, recovery=0.08)
        elif regime == "overdriven":
            boosts.update(economy=0.22, reliability=0.16, speed=0.12)
        elif regime == "thrashing":
            boosts.update(reliability=0.22, quality=0.18, recovery=0.10)
        elif regime == "imbalanced":
            boosts.update(diversity=0.22, economy=0.16, reliability=0.06)
        elif regime == "underutilized":
            boosts.update(exploration=0.18, speed=0.12, diversity=0.08)
        return boosts

    def _target_weights(self, metrics: dict[str, Any], regime: str) -> dict[str, float]:
        boosts = self._regime_boost(regime)
        raw: dict[str, float] = {}
        for name in OBJECTIVES:
            performance = _clamp(float(metrics.get(name, 0.5)), 0.0, 1.0)
            need = (1.0 - performance) ** 1.15
            raw[name] = 0.18 + need + boosts[name]
        return _normalize_weights(raw)

    def _focus_score(self, weights: dict[str, float], metrics: dict[str, Any], regime: str) -> float:
        boosts = self._regime_boost(regime)
        score = 0.0
        for name in OBJECTIVES:
            need = 1.0 - _clamp(float(metrics.get(name, 0.5)), 0.0, 1.0)
            score += float(weights.get(name, 0.0)) * (need + boosts[name])
        return float(score)

    def policy(self) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM meta_policy WHERE id=1").fetchone()
        if row is None:
            self._initialize()
            return self.policy()
        item = dict(row)
        try:
            item["weights"] = _normalize_weights(json.loads(str(item.pop("weights_json"))))
        except Exception:
            item["weights"] = dict(DEFAULT_WEIGHTS)
        try:
            item["metrics"] = json.loads(str(item.pop("metrics_json")))
        except Exception:
            item["metrics"] = {}
        item["dominant_objective"] = max(item["weights"], key=item["weights"].get)
        return item

    def refresh(
        self,
        *,
        history_hours: float = 96.0,
        minimum_observations: int = 8,
        learning_rate: float = 0.18,
        minimum_shift: float = 0.001,
    ) -> dict[str, Any]:
        rows = self._recent_observations(history_hours)
        metrics = self._metrics(rows)
        current = self.policy()
        evidence_count = int(metrics.get("observations") or 0)
        minimum_observations = max(1, int(minimum_observations))
        confidence = _clamp(evidence_count / max(1.0, minimum_observations * 2.0), 0.0, 1.0)
        regime = self._homeostasis_regime()
        if evidence_count < minimum_observations:
            with self._connection() as connection:
                connection.execute(
                    "UPDATE meta_policy SET metrics_json=?,confidence=?,evidence_count=?,regime=?,reason=?,updated_at=? WHERE id=1",
                    (json.dumps(metrics, sort_keys=True), confidence, evidence_count, regime, "evidencia_insuficiente_para_meta_mudanca", utc_now()),
                )
            result = self.policy()
            result.update(state="learning", promoted=False, target_weights=dict(result["weights"]), focus_gain=0.0)
            return result

        current_weights = dict(current["weights"])
        target = self._target_weights(metrics, regime)
        rate = _clamp(float(learning_rate), 0.01, 0.60) * confidence
        candidate = _normalize_weights({name: current_weights[name] * (1.0 - rate) + target[name] * rate for name in OBJECTIVES})
        current_score = self._focus_score(current_weights, metrics, regime)
        candidate_score = self._focus_score(candidate, metrics, regime)
        focus_gain = candidate_score - current_score
        distance = sum(abs(candidate[name] - current_weights[name]) for name in OBJECTIVES)
        threshold = policy_dynamic_value('dyn_8ad227dbc4d17c0cd45a6771', max(0.0, float(minimum_shift)))
        promoted = bool(focus_gain >= threshold and distance >= 0.005)
        if promoted:
            generation = int(current.get("generation") or 0) + 1
            parent = int(current.get("generation") or 0)
            reason = "meta_objetivos_rebalanceados_por_evidencia"
            stamp = utc_now()
            with self._connection() as connection:
                connection.execute(
                    "INSERT OR REPLACE INTO meta_history(generation,parent_generation,weights_json,metrics_json,objective_score,confidence,evidence_count,regime,reason,promoted,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (generation, parent, json.dumps(candidate, sort_keys=True), json.dumps(metrics, sort_keys=True), candidate_score, confidence, evidence_count, regime, reason, 1, stamp),
                )
                connection.execute(
                    "UPDATE meta_policy SET generation=?,parent_generation=?,weights_json=?,metrics_json=?,objective_score=?,confidence=?,evidence_count=?,regime=?,reason=?,updated_at=? WHERE id=1",
                    (generation, parent, json.dumps(candidate, sort_keys=True), json.dumps(metrics, sort_keys=True), candidate_score, confidence, evidence_count, regime, reason, stamp),
                )
                connection.execute(
                    "INSERT INTO meta_events(event,from_generation,to_generation,reason,created_at) VALUES(?,?,?,?,?)",
                    ("objective_profile_promoted", parent, generation, reason, stamp),
                )
        else:
            reason = "candidato_meta_fitness_mantido_em_sombra"
            with self._connection() as connection:
                connection.execute(
                    "UPDATE meta_policy SET metrics_json=?,objective_score=?,confidence=?,evidence_count=?,regime=?,reason=?,updated_at=? WHERE id=1",
                    (json.dumps(metrics, sort_keys=True), current_score, confidence, evidence_count, regime, reason, utc_now()),
                )
        result = self.policy()
        result.update(
            state="completed",
            promoted=promoted,
            target_weights=target,
            focus_gain=round(focus_gain, 9),
            candidate_distance=round(distance, 9),
            revisable_objectives=True,
            lineage_enabled=True,
            stable_source_rewritten=False,
        )
        return result

    def priority_for(self, lane: str) -> float:
        if lane not in LANES:
            raise ValueError(f"unknown meta-fitness lane: {lane}")
        weights = self.policy()["weights"]
        affinity = LANE_AFFINITY[lane]
        score = sum(float(weights.get(name, 0.0)) * float(affinity.get(name, 0.0)) for name in OBJECTIVES)
        neutral = sum(float(DEFAULT_WEIGHTS[name]) * float(affinity.get(name, 0.0)) for name in OBJECTIVES)
        if neutral <= 1e-12:
            return 1.0
        return _clamp(score / neutral, 0.82, 1.18)

    def minimum_gain_for(self, lane: str, base_gain: float) -> float:
        if lane not in LANES:
            raise ValueError(f"unknown meta-fitness lane: {lane}")
        base = float(base_gain)
        if base <= 0.0:
            return base
        return max(0.0, base / self.priority_for(lane))

    def rollback_to_parent(self) -> dict[str, Any]:
        current = self.policy()
        generation = int(current.get("generation") or 0)
        parent = current.get("parent_generation")
        if generation <= 0 or parent is None:
            return {"state": "no_parent", "rolled_back": False, "generation": generation}
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM meta_history WHERE generation=?", (int(parent),)).fetchone()
            if row is None:
                return {"state": "parent_missing", "rolled_back": False, "generation": generation}
            stamp = utc_now()
            connection.execute(
                "UPDATE meta_policy SET generation=?,parent_generation=?,weights_json=?,metrics_json=?,objective_score=?,confidence=?,evidence_count=?,regime=?,reason=?,updated_at=? WHERE id=1",
                (
                    int(row["generation"]), row["parent_generation"], row["weights_json"], row["metrics_json"], row["objective_score"],
                    row["confidence"], row["evidence_count"], row["regime"], "rollback_meta_fitness", stamp,
                ),
            )
            connection.execute(
                "INSERT INTO meta_events(event,from_generation,to_generation,reason,created_at) VALUES(?,?,?,?,?)",
                ("objective_profile_rollback", generation, int(parent), "rollback_para_ancestral", stamp),
            )
        result = self.policy()
        result.update(state="rolled_back", rolled_back=True)
        return result

    def events(self, limit: int = 1) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute("SELECT * FROM meta_events ORDER BY id DESC LIMIT ?", (max(1, int(limit)),)).fetchall()
        return [dict(row) for row in rows]

    def lineage(self, limit: int = 1) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute("SELECT * FROM meta_history ORDER BY generation DESC LIMIT ?", (max(1, int(limit)),)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["weights"] = json.loads(str(item.pop("weights_json")))
            except Exception:
                item["weights"] = {}
            try:
                item["metrics"] = json.loads(str(item.pop("metrics_json")))
            except Exception:
                item["metrics"] = {}
            result.append(item)
        return result

    def summary(self, limit: int = 50) -> dict[str, Any]:
        policy = policy_dynamic_value('dyn_3e5f39d10b8a70ce410421dd', self.policy())
        return {
            "version": VERSION,
            "state": "ready",
            "generation": int(policy.get("generation") or 0),
            "parent_generation": policy.get("parent_generation"),
            "weights": policy.get("weights") or dict(DEFAULT_WEIGHTS),
            "metrics": policy.get("metrics") or {},
            "objective_score": float(policy.get("objective_score") or 0.0),
            "confidence": float(policy.get("confidence") or 0.0),
            "evidence_count": int(policy.get("evidence_count") or 0),
            "regime": str(policy.get("regime") or "neutral"),
            "reason": str(policy.get("reason") or ""),
            "dominant_objective": policy.get("dominant_objective") or "quality",
            "events": self.events(limit=limit),
            "lineage": self.lineage(limit=limit),
            "revisable_objectives": True,
            "objective_lineage": True,
            "objective_rollback": True,
            "old_evidence_expires_by_window": True,
            "stable_source_rewritten": False,
        }


__all__ = ["OBJECTIVES", "LANES", "DEFAULT_WEIGHTS", "ResourceMetaFitness"]
