from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import contextlib
import hashlib
import math
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

VERSION = "1.0.1-resource-intelligence-r2.9-causal-experimentation"
LANES = (
    "policy_evolution",
    "structural_evolution",
    "module_forge",
    "speciation",
    "genetic_exchange",
    "adaptive_speciation",
    "ecological_selection",
)
DESIGNS = ("probe", "balanced", "replicate", "isolate", "conserve")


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


def _signature(*parts: Any) -> str:
    raw = "|".join(str(part) for part in parts).encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()


class ResourceCausalEvolution:
    """Paired experimental evidence for evolutionary scheduling.

    This layer does not claim that correlation is proof of causality. It stores
    a baseline before each real lane execution, observes the real outcome, and
    accumulates repeated paired effect estimates. The estimates can only tune
    how much experimentation a lane receives. They never promote a candidate,
    never bypass downstream fitness gates, and never permanently block a lane.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "resource_causal_evolution.sqlite"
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
                CREATE TABLE IF NOT EXISTS causal_policy(
                    lane TEXT PRIMARY KEY,
                    design TEXT NOT NULL,
                    interval_multiplier REAL NOT NULL,
                    population_multiplier REAL NOT NULL,
                    intensity_multiplier REAL NOT NULL,
                    expected_effect REAL NOT NULL,
                    information_gain REAL NOT NULL,
                    confidence REAL NOT NULL,
                    observations INTEGER NOT NULL,
                    positive_trials INTEGER NOT NULL,
                    negative_trials INTEGER NOT NULL,
                    dispersion REAL NOT NULL,
                    reason TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS causal_trials(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lane TEXT NOT NULL,
                    design TEXT NOT NULL,
                    baseline_success REAL NOT NULL,
                    baseline_promotion REAL NOT NULL,
                    baseline_gain REAL NOT NULL,
                    baseline_cost REAL NOT NULL,
                    interval_multiplier REAL NOT NULL,
                    population_multiplier REAL NOT NULL,
                    intensity_multiplier REAL NOT NULL,
                    predictive_forecast_id INTEGER,
                    signature TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_causal_trials_lane_time
                    ON causal_trials(lane, created_at);
                CREATE TABLE IF NOT EXISTS causal_outcomes(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trial_id INTEGER NOT NULL UNIQUE,
                    lane TEXT NOT NULL,
                    actual_success REAL NOT NULL,
                    actual_promoted REAL NOT NULL,
                    actual_gain REAL NOT NULL,
                    actual_cost REAL NOT NULL,
                    success_effect REAL NOT NULL,
                    promotion_effect REAL NOT NULL,
                    gain_effect REAL NOT NULL,
                    cost_effect REAL NOT NULL,
                    net_effect REAL NOT NULL,
                    observed_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_causal_outcomes_lane_time
                    ON causal_outcomes(lane, observed_at);
                CREATE TABLE IF NOT EXISTS causal_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lane TEXT NOT NULL,
                    event TEXT NOT NULL,
                    previous_design TEXT,
                    new_design TEXT,
                    reason TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )
            for lane in LANES:
                connection.execute(
                    "INSERT OR IGNORE INTO causal_policy(lane,design,interval_multiplier,population_multiplier,intensity_multiplier,expected_effect,information_gain,confidence,observations,positive_trials,negative_trials,dispersion,reason,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (lane, "probe", 1.0, 1.0, 1.0, 0.0, 1.0, 0.0, 0, 0, 0, 1.0, "sem_evidencia_pareada_suficiente", utc_now()),
                )

    def _outcome_rows(self, lane: str, *, history_hours: float) -> list[dict[str, Any]]:
        if lane not in LANES:
            raise ValueError(f"unknown causal lane: {lane}")
        cutoff = datetime.fromtimestamp(
            time.time() - max(1.0, float(history_hours)) * 3600.0,
            timezone.utc,
        ).isoformat(timespec="seconds")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT net_effect,success_effect,promotion_effect,gain_effect,cost_effect,observed_at FROM causal_outcomes WHERE lane=? AND observed_at>=? ORDER BY id DESC LIMIT 1200",
                (lane, cutoff),
            ).fetchall()
        return [dict(row) for row in rows]

    def _metrics(self, lane: str, *, history_hours: float, minimum_trials: int) -> dict[str, Any]:
        rows = self._outcome_rows(lane, history_hours=history_hours)
        now = time.time()
        half_life_seconds = max(3600.0, float(history_hours) * 1800.0)
        weighted_n = 0.0
        weighted_effect = 0.0
        weighted_sq = 0.0
        positive = 0
        negative = 0
        for row in rows:
            epoch = _epoch(row.get("observed_at"))
            age = max(0.0, now - epoch) if epoch else half_life_seconds * 4.0
            weight = math.exp(-math.log(2.0) * age / half_life_seconds)
            effect = _clamp(float(row.get("net_effect") or 0.0), -1.0, 1.0)
            weighted_n += weight
            weighted_effect += effect * weight
            weighted_sq += effect * effect * weight
            if effect > 0.04:
                positive += 1
            elif effect < -0.04:
                negative += 1
        if weighted_n <= 1e-9:
            mean = 0.0
            dispersion = 1.0
        else:
            mean = weighted_effect / weighted_n
            variance = max(0.0, weighted_sq / weighted_n - mean * mean)
            dispersion = _clamp(math.sqrt(variance), 0.0, 1.0)
        evidence = _clamp(weighted_n / max(1.0, float(minimum_trials)), 0.0, 1.0)
        confidence = _clamp(evidence * (1.0 - 0.75 * dispersion), 0.0, 1.0)
        information_gain = _clamp((1.0 - confidence) * 0.70 + dispersion * 0.30, 0.0, 1.0)
        return {
            "observations": len(rows),
            "weighted_observations": weighted_n,
            "expected_effect": _clamp(mean, -1.0, 1.0),
            "dispersion": dispersion,
            "confidence": confidence,
            "information_gain": information_gain,
            "positive_trials": positive,
            "negative_trials": negative,
        }

    def refresh(
        self,
        *,
        history_hours: float = 336.0,
        minimum_trials: int = 6,
        maximum_adjustment: float = 0.20,
    ) -> dict[str, Any]:
        history_hours = _clamp(float(history_hours), 24.0, 4320.0)
        minimum_trials = max(2, min(1000, int(minimum_trials)))
        maximum_adjustment = _clamp(float(maximum_adjustment), 0.0, 0.40)
        previous = {row["lane"]: dict(row) for row in self._policy_rows()}
        policies: list[dict[str, Any]] = []
        with self._connection() as connection:
            for lane in LANES:
                metrics = self._metrics(lane, history_hours=history_hours, minimum_trials=minimum_trials)
                observations = int(metrics["observations"])
                effect = float(metrics["expected_effect"])
                confidence = float(metrics["confidence"])
                information_gain = float(metrics["information_gain"])
                if observations < minimum_trials:
                    design = "probe"
                    interval = population = intensity = 1.0
                    reason = "evidencia_pareada_insuficiente_probe_neutro"
                elif effect >= 0.10 and confidence >= 0.35:
                    design = "replicate"
                    strength = maximum_adjustment * confidence
                    interval = 1.0 - 0.60 * strength
                    population = 1.0 + 0.45 * strength
                    intensity = 1.0 + 0.35 * strength
                    reason = "efeito_positivo_repetido_replicar"
                elif effect <= -0.10 and confidence >= 0.45:
                    design = "conserve"
                    strength = maximum_adjustment * confidence
                    interval = 1.0 + 0.80 * strength
                    population = 1.0 - 0.55 * strength
                    intensity = 1.0 - 0.50 * strength
                    reason = "efeito_negativo_repetido_conservar_com_probe_periodico"
                elif information_gain >= 0.55:
                    design = "isolate"
                    strength = maximum_adjustment * max(0.25, information_gain)
                    interval = 1.0 - 0.20 * strength
                    population = 1.0
                    intensity = 1.0 - 0.35 * strength
                    reason = "incerteza_alta_isolar_variaveis"
                else:
                    design = "balanced"
                    interval = population = intensity = 1.0
                    reason = "efeito_ainda_ambiguo_manter_balanceado"
                item = {
                    "lane": lane,
                    "design": design,
                    "interval_multiplier": round(_clamp(interval, 0.80, 1.35), 6),
                    "population_multiplier": round(_clamp(population, 0.75, 1.30), 6),
                    "intensity_multiplier": round(_clamp(intensity, 0.75, 1.25), 6),
                    "expected_effect": round(effect, 6),
                    "information_gain": round(information_gain, 6),
                    "confidence": round(confidence, 6),
                    "observations": observations,
                    "positive_trials": int(metrics["positive_trials"]),
                    "negative_trials": int(metrics["negative_trials"]),
                    "dispersion": round(float(metrics["dispersion"]), 6),
                    "reason": reason,
                }
                before = previous.get(lane)
                if before and str(before.get("design")) != design:
                    connection.execute(
                        "INSERT INTO causal_events(lane,event,previous_design,new_design,reason,created_at) VALUES(?,?,?,?,?,?)",
                        (lane, "design_transition", before.get("design"), design, reason, utc_now()),
                    )
                connection.execute(
                    "INSERT OR REPLACE INTO causal_policy(lane,design,interval_multiplier,population_multiplier,intensity_multiplier,expected_effect,information_gain,confidence,observations,positive_trials,negative_trials,dispersion,reason,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        lane, design, item["interval_multiplier"], item["population_multiplier"], item["intensity_multiplier"],
                        item["expected_effect"], item["information_gain"], item["confidence"], item["observations"],
                        item["positive_trials"], item["negative_trials"], item["dispersion"], reason, utc_now(),
                    ),
                )
                policies.append(item)
        priority = max(
            policies,
            key=lambda item: (float(item["information_gain"]), abs(float(item["expected_effect"]))),
        ) if policies else None
        return {
            "state": "completed",
            "lanes": policies,
            "lane_count": len(policies),
            "priority_lane": priority.get("lane") if priority else None,
            "mean_confidence": round(sum(float(row["confidence"]) for row in policies) / max(1, len(policies)), 6),
            "mean_information_gain": round(sum(float(row["information_gain"]) for row in policies) / max(1, len(policies)), 6),
            "paired_experimentation": True,
            "correlation_alone_can_promote": False,
            "real_outcome_required_for_promotion": True,
            "revisable_causal_evidence": True,
            "old_evidence_expires": True,
            "permanent_lane_blocking": False,
            "stable_source_rewritten": False,
        }

    def _policy_rows(self) -> list[sqlite3.Row]:
        with self._connection() as connection:
            return connection.execute("SELECT * FROM causal_policy ORDER BY lane").fetchall()

    def lane_policy(self, lane: str) -> dict[str, Any]:
        if lane not in LANES:
            raise ValueError(f"unknown causal lane: {lane}")
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM causal_policy WHERE lane=?", (lane,)).fetchone()
        if row is None:
            self._initialize()
            return self.lane_policy(lane)
        return dict(row)

    def interval_for(self, lane: str, base_seconds: int | float) -> int:
        policy = policy_dynamic_value('dyn_3ffe0c6240033b9a4d6a0511', self.lane_policy(lane))
        return max(60, int(round(float(base_seconds) * float(policy.get("interval_multiplier") or 1.0))))

    def population_for(self, lane: str, base_population: int) -> int:
        policy = policy_dynamic_value('dyn_b827caa753d01416e92eb06e', self.lane_policy(lane))
        return max(1, int(round(int(base_population) * float(policy.get("population_multiplier") or 1.0))))

    def intensity_for(self, lane: str, base_intensity: float) -> float:
        policy = policy_dynamic_value('dyn_50293ca275176ccacf0c8d2d', self.lane_policy(lane))
        return _clamp(float(base_intensity) * float(policy.get("intensity_multiplier") or 1.0), 0.0, 1.0)

    def prepare_trial(self, lane: str, *, forecast: dict[str, Any] | None = None) -> dict[str, Any]:
        if lane not in LANES:
            raise ValueError(f"unknown causal lane: {lane}")
        policy = policy_dynamic_value('dyn_8c07bb691221fff6aad26471', self.lane_policy(lane))
        forecast = forecast if isinstance(forecast, dict) else {}
        stamp = utc_now()
        signature = _signature(lane, policy.get("design"), forecast.get("forecast_id"), stamp, time.time_ns())
        baseline_success = _clamp(float(forecast.get("predicted_success") or 0.5), 0.0, 1.0)
        baseline_promotion = _clamp(float(forecast.get("predicted_promotion") or 0.0), 0.0, 1.0)
        baseline_gain = float(forecast.get("predicted_gain") or 0.0)
        baseline_cost = max(0.0, float(forecast.get("predicted_cost") or 0.0))
        with self._connection() as connection:
            cursor = connection.execute(
                "INSERT INTO causal_trials(lane,design,baseline_success,baseline_promotion,baseline_gain,baseline_cost,interval_multiplier,population_multiplier,intensity_multiplier,predictive_forecast_id,signature,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    lane, policy.get("design", "probe"), baseline_success, baseline_promotion, baseline_gain, baseline_cost,
                    float(policy.get("interval_multiplier") or 1.0), float(policy.get("population_multiplier") or 1.0),
                    float(policy.get("intensity_multiplier") or 1.0), int(forecast.get("forecast_id") or 0) or None, signature, stamp,
                ),
            )
            trial_id = int(cursor.lastrowid)
        return {
            "trial_id": trial_id,
            "lane": lane,
            "design": policy.get("design", "probe"),
            "baseline_success": baseline_success,
            "baseline_promotion": baseline_promotion,
            "baseline_gain": baseline_gain,
            "baseline_cost": baseline_cost,
            "correlation_alone_can_promote": False,
        }

    def observe_trial(
        self,
        trial_id: int,
        *,
        success: bool,
        promoted: bool,
        gain: float,
        wall_seconds: float,
        observed_at: str | None = None,
    ) -> dict[str, Any]:
        with self._connection() as connection:
            trial = connection.execute("SELECT * FROM causal_trials WHERE id=?", (int(trial_id),)).fetchone()
            if trial is None:
                raise ValueError("unknown causal trial")
            actual_success = 1.0 if success else 0.0
            actual_promoted = 1.0 if promoted else 0.0
            actual_gain = float(gain)
            actual_cost = max(0.0, float(wall_seconds))
            success_effect = _clamp(actual_success - float(trial["baseline_success"]), -1.0, 1.0)
            promotion_effect = _clamp(actual_promoted - float(trial["baseline_promotion"]), -1.0, 1.0)
            gain_scale = max(1.0, abs(actual_gain), abs(float(trial["baseline_gain"])))
            gain_effect = _clamp((actual_gain - float(trial["baseline_gain"])) / gain_scale, -1.0, 1.0)
            baseline_cost = max(0.0, float(trial["baseline_cost"]))
            if baseline_cost <= 1e-9:
                cost_effect = 0.0
            else:
                cost_scale = max(1.0, baseline_cost, actual_cost)
                cost_effect = _clamp((baseline_cost - actual_cost) / cost_scale, -1.0, 1.0)
            net_effect = _clamp(
                0.30 * success_effect + 0.25 * promotion_effect + 0.30 * gain_effect + 0.15 * cost_effect,
                -1.0,
                1.0,
            )
            try:
                connection.execute(
                    "INSERT INTO causal_outcomes(trial_id,lane,actual_success,actual_promoted,actual_gain,actual_cost,success_effect,promotion_effect,gain_effect,cost_effect,net_effect,observed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        int(trial_id), str(trial["lane"]), actual_success, actual_promoted, actual_gain, actual_cost,
                        success_effect, promotion_effect, gain_effect, cost_effect, net_effect, observed_at or utc_now(),
                    ),
                )
                inserted = True
            except sqlite3.IntegrityError:
                inserted = False
        return {
            "trial_id": int(trial_id),
            "lane": str(trial["lane"]),
            "inserted": inserted,
            "net_effect": round(net_effect, 6),
        }

    def summary(self, *, limit: int = 1) -> dict[str, Any]:
        lanes = [dict(row) for row in self._policy_rows()]
        with self._connection() as connection:
            counts = connection.execute(
                "SELECT (SELECT COUNT(*) FROM causal_trials) AS trials, (SELECT COUNT(*) FROM causal_outcomes) AS outcomes"
            ).fetchone()
            events = connection.execute(
                "SELECT lane,event,previous_design,new_design,reason,created_at FROM causal_events ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        priority = max(
            lanes,
            key=lambda item: (float(item.get("information_gain") or 0.0), abs(float(item.get("expected_effect") or 0.0))),
        ) if lanes else None
        return {
            "state": "ready",
            "version": VERSION,
            "lanes": lanes,
            "lane_count": len(lanes),
            "trial_count": int(counts["trials"] if counts else 0),
            "outcome_count": int(counts["outcomes"] if counts else 0),
            "priority_lane": priority.get("lane") if priority else None,
            "mean_confidence": round(sum(float(row.get("confidence") or 0.0) for row in lanes) / max(1, len(lanes)), 6),
            "mean_information_gain": round(sum(float(row.get("information_gain") or 0.0) for row in lanes) / max(1, len(lanes)), 6),
            "events": [dict(row) for row in events],
            "paired_experimentation": True,
            "correlation_alone_can_promote": False,
            "real_outcome_required_for_promotion": True,
            "revisable_causal_evidence": True,
            "old_evidence_expires": True,
            "permanent_lane_blocking": False,
            "stable_source_rewritten": False,
        }
