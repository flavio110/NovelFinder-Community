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

VERSION = "1.0.1-resource-intelligence-r2.8-predictive-evolution"
LANES = (
    "policy_evolution",
    "structural_evolution",
    "module_forge",
    "speciation",
    "genetic_exchange",
    "adaptive_speciation",
    "ecological_selection",
)
MODES = ("conservative", "balanced", "exploratory")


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
    return hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8", "replace")).hexdigest()


class ResourcePredictiveEvolution:
    """Counterfactual scheduler for evolutionary experiments.

    Forecasts only decide how much experimentation a lane deserves. A forecast
    can never promote a mutation, species or module. Real downstream fitness
    gates remain authoritative. Every forecast is revisable, calibrated against
    observed outcomes and backed by decaying evidence so a weak lane is never
    permanently excluded from future probes.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "resource_predictive_evolution.sqlite"
        self.metabolic_database_path = self.base / "resource_metabolic_autonomy.sqlite"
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
                CREATE TABLE IF NOT EXISTS predictive_policy(
                    lane TEXT PRIMARY KEY,
                    mode TEXT NOT NULL,
                    interval_multiplier REAL NOT NULL,
                    population_multiplier REAL NOT NULL,
                    intensity_multiplier REAL NOT NULL,
                    expected_success REAL NOT NULL,
                    expected_promotion REAL NOT NULL,
                    expected_gain REAL NOT NULL,
                    expected_cost REAL NOT NULL,
                    uncertainty REAL NOT NULL,
                    utility REAL NOT NULL,
                    confidence REAL NOT NULL,
                    observations INTEGER NOT NULL,
                    calibration_error REAL NOT NULL,
                    reason TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS predictive_forecasts(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lane TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    predicted_success REAL NOT NULL,
                    predicted_promotion REAL NOT NULL,
                    predicted_gain REAL NOT NULL,
                    predicted_cost REAL NOT NULL,
                    uncertainty REAL NOT NULL,
                    utility REAL NOT NULL,
                    confidence REAL NOT NULL,
                    signature TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_predictive_forecasts_lane_time
                    ON predictive_forecasts(lane, created_at);
                CREATE TABLE IF NOT EXISTS predictive_outcomes(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    forecast_id INTEGER NOT NULL UNIQUE,
                    lane TEXT NOT NULL,
                    actual_success REAL NOT NULL,
                    actual_promoted REAL NOT NULL,
                    actual_gain REAL NOT NULL,
                    actual_cost REAL NOT NULL,
                    success_error REAL NOT NULL,
                    promotion_error REAL NOT NULL,
                    gain_error REAL NOT NULL,
                    cost_error REAL NOT NULL,
                    calibration_error REAL NOT NULL,
                    observed_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_predictive_outcomes_lane_time
                    ON predictive_outcomes(lane, observed_at);
                CREATE TABLE IF NOT EXISTS predictive_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lane TEXT NOT NULL,
                    event TEXT NOT NULL,
                    previous_mode TEXT,
                    new_mode TEXT,
                    reason TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )
            for lane in LANES:
                connection.execute(
                    "INSERT OR IGNORE INTO predictive_policy(lane,mode,interval_multiplier,population_multiplier,intensity_multiplier,expected_success,expected_promotion,expected_gain,expected_cost,uncertainty,utility,confidence,observations,calibration_error,reason,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (lane, "balanced", 1.0, 1.0, 1.0, 0.5, 0.0, 0.0, 0.0, 1.0, 0.5, 0.0, 0, 0.0, "sem_evidencia_suficiente", utc_now()),
                )

    def _metabolic_rows(self, lane: str, *, history_hours: float) -> list[dict[str, Any]]:
        if lane not in LANES:
            raise ValueError(f"unknown predictive lane: {lane}")
        if not self.metabolic_database_path.is_file():
            return []
        cutoff = datetime.fromtimestamp(time.time() - max(1.0, float(history_hours)) * 3600.0, timezone.utc).isoformat(timespec="seconds")
        connection = sqlite3.connect(self.metabolic_database_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        try:
            rows = connection.execute(
                "SELECT lane,wall_seconds,success,promoted,gain,signature,observed_at FROM metabolic_observations WHERE lane=? AND observed_at>=? ORDER BY id DESC LIMIT 1000",
                (lane, cutoff),
            ).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.OperationalError:
            return []
        finally:
            connection.close()

    def _calibration_rows(self, lane: str, *, maximum: int) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT calibration_error,observed_at FROM predictive_outcomes WHERE lane=? ORDER BY id DESC LIMIT ?",
                (lane, max(1, int(maximum))),
            ).fetchall()
        return [dict(row) for row in rows]

    def _metrics(
        self,
        lane: str,
        *,
        history_hours: float,
        calibration_window: int,
        minimum_observations: int,
    ) -> dict[str, Any]:
        rows = self._metabolic_rows(lane, history_hours=history_hours)
        now = time.time()
        half_life_seconds = max(3600.0, float(history_hours) * 1800.0)
        weighted_n = 0.0
        weighted_success = 0.0
        weighted_promotion = 0.0
        weighted_gain = 0.0
        weighted_cost = 0.0
        for row in rows:
            epoch = _epoch(row.get("observed_at"))
            age = max(0.0, now - epoch) if epoch else half_life_seconds * 4.0
            weight = math.exp(-math.log(2.0) * age / half_life_seconds)
            weighted_n += weight
            weighted_success += float(row.get("success") or 0.0) * weight
            weighted_promotion += float(row.get("promoted") or 0.0) * weight
            weighted_gain += _clamp(float(row.get("gain") or 0.0), -20.0, 20.0) * weight
            weighted_cost += max(0.0, float(row.get("wall_seconds") or 0.0)) * weight
        if weighted_n <= 1e-9:
            success = 0.5
            promotion = 0.0
            gain = 0.0
            cost = 0.0
        else:
            # Mild priors prevent tiny samples from producing extreme forecasts.
            success = (weighted_success + 1.0) / (weighted_n + 2.0)
            promotion = (weighted_promotion + 0.35) / (weighted_n + 2.0)
            gain = weighted_gain / weighted_n
            cost = weighted_cost / weighted_n
        calibration_rows = self._calibration_rows(lane, maximum=calibration_window)
        if calibration_rows:
            calibration_error = sum(_clamp(float(row.get("calibration_error") or 0.0), 0.0, 1.0) for row in calibration_rows) / len(calibration_rows)
        else:
            calibration_error = 0.0
        evidence_ratio = weighted_n / max(1.0, float(max(1, minimum_observations)))
        uncertainty = _clamp(1.0 / math.sqrt(1.0 + evidence_ratio), 0.05, 1.0)
        confidence = _clamp((1.0 - uncertainty) * (1.0 - 0.55 * calibration_error), 0.0, 1.0)
        return {
            "observations": len(rows),
            "weighted_observations": weighted_n,
            "success": _clamp(success, 0.0, 1.0),
            "promotion": _clamp(promotion, 0.0, 1.0),
            "gain": float(gain),
            "cost": float(cost),
            "uncertainty": uncertainty,
            "confidence": confidence,
            "calibration_error": calibration_error,
        }

    @staticmethod
    def _base_utility(metrics: dict[str, Any]) -> float:
        gain_norm = _clamp((float(metrics.get("gain") or 0.0) + 0.25) / 2.25, 0.0, 1.0)
        benefit = (
            0.36 * _clamp(float(metrics.get("success") or 0.0), 0.0, 1.0)
            + 0.34 * _clamp(float(metrics.get("promotion") or 0.0), 0.0, 1.0)
            + 0.30 * gain_norm
        )
        cost_factor = 1.0 / (1.0 + max(0.0, float(metrics.get("cost") or 0.0)) / 75.0)
        calibration_factor = 1.0 - 0.35 * _clamp(float(metrics.get("calibration_error") or 0.0), 0.0, 1.0)
        return _clamp(benefit * cost_factor * calibration_factor, 0.0, 1.0)

    def counterfactuals(self, lane: str, *, metrics: dict[str, Any] | None = None, exploration_weight: float = 0.25) -> list[dict[str, Any]]:
        if lane not in LANES:
            raise ValueError(f"unknown predictive lane: {lane}")
        metrics = metrics or self._metrics(lane, history_hours=168.0, calibration_window=40, minimum_observations=4)
        base = self._base_utility(metrics)
        uncertainty = _clamp(float(metrics.get("uncertainty") or 0.0), 0.0, 1.0)
        cost = max(0.0, float(metrics.get("cost") or 0.0))
        cost_pressure = _clamp(cost / 120.0, 0.0, 1.0)
        exploration_weight = _clamp(float(exploration_weight), 0.0, 1.0)
        candidates = [
            {
                "mode": "conservative",
                "utility": _clamp(base + 0.12 * cost_pressure - 0.05 * uncertainty, 0.0, 1.0),
                "interval_multiplier": 1.28,
                "population_multiplier": 0.82,
                "intensity_multiplier": 0.90,
            },
            {
                "mode": "balanced",
                "utility": _clamp(base, 0.0, 1.0),
                "interval_multiplier": 1.0,
                "population_multiplier": 1.0,
                "intensity_multiplier": 1.0,
            },
            {
                "mode": "exploratory",
                "utility": _clamp(base + exploration_weight * 0.45 * uncertainty - 0.08 * cost_pressure, 0.0, 1.0),
                "interval_multiplier": 0.88,
                "population_multiplier": 1.08,
                "intensity_multiplier": 1.12,
            },
        ]
        return sorted(candidates, key=lambda item: (-float(item["utility"]), str(item["mode"])))

    def refresh(
        self,
        *,
        history_hours: float = 168.0,
        minimum_observations: int = 4,
        exploration_weight: float = 0.25,
        calibration_window: int = 40,
    ) -> dict[str, Any]:
        history_hours = _clamp(float(history_hours), 12.0, 2160.0)
        minimum_observations = max(1, min(1000, int(minimum_observations)))
        exploration_weight = _clamp(float(exploration_weight), 0.0, 1.0)
        calibration_window = max(5, min(500, int(calibration_window)))
        previous = {row["lane"]: dict(row) for row in self._policy_rows()}
        policies: list[dict[str, Any]] = []
        with self._connection() as connection:
            for lane in LANES:
                metrics = self._metrics(
                    lane,
                    history_hours=history_hours,
                    calibration_window=calibration_window,
                    minimum_observations=minimum_observations,
                )
                candidates = self.counterfactuals(lane, metrics=metrics, exploration_weight=exploration_weight)
                best = dict(candidates[0])
                enough = int(metrics["observations"]) >= minimum_observations
                if not enough:
                    mode = "balanced"
                    interval_multiplier = population_multiplier = intensity_multiplier = 1.0
                    reason = "evidencia_insuficiente_experimentos_continuam_neutros"
                else:
                    mode = str(best["mode"])
                    confidence = _clamp(float(metrics["confidence"]), 0.0, 1.0)
                    interval_multiplier = 1.0 + (float(best["interval_multiplier"]) - 1.0) * confidence
                    population_multiplier = 1.0 + (float(best["population_multiplier"]) - 1.0) * confidence
                    intensity_multiplier = 1.0 + (float(best["intensity_multiplier"]) - 1.0) * confidence
                    reason = f"contrafactual_{mode}_maior_utilidade"
                item = {
                    "lane": lane,
                    "mode": mode,
                    "interval_multiplier": round(_clamp(interval_multiplier, 0.70, 1.60), 6),
                    "population_multiplier": round(_clamp(population_multiplier, 0.70, 1.35), 6),
                    "intensity_multiplier": round(_clamp(intensity_multiplier, 0.75, 1.25), 6),
                    "expected_success": round(float(metrics["success"]), 6),
                    "expected_promotion": round(float(metrics["promotion"]), 6),
                    "expected_gain": round(float(metrics["gain"]), 6),
                    "expected_cost": round(float(metrics["cost"]), 6),
                    "uncertainty": round(float(metrics["uncertainty"]), 6),
                    "utility": round(float(best["utility"]), 6),
                    "confidence": round(float(metrics["confidence"]), 6),
                    "observations": int(metrics["observations"]),
                    "calibration_error": round(float(metrics["calibration_error"]), 6),
                    "reason": reason,
                    "counterfactuals": candidates,
                }
                before = previous.get(lane)
                if before and str(before.get("mode")) != mode:
                    connection.execute(
                        "INSERT INTO predictive_events(lane,event,previous_mode,new_mode,reason,created_at) VALUES(?,?,?,?,?,?)",
                        (lane, "mode_transition", before.get("mode"), mode, reason, utc_now()),
                    )
                connection.execute(
                    "INSERT OR REPLACE INTO predictive_policy(lane,mode,interval_multiplier,population_multiplier,intensity_multiplier,expected_success,expected_promotion,expected_gain,expected_cost,uncertainty,utility,confidence,observations,calibration_error,reason,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        lane, mode, item["interval_multiplier"], item["population_multiplier"], item["intensity_multiplier"],
                        item["expected_success"], item["expected_promotion"], item["expected_gain"], item["expected_cost"],
                        item["uncertainty"], item["utility"], item["confidence"], item["observations"], item["calibration_error"],
                        reason, utc_now(),
                    ),
                )
                policies.append(item)
        priority = max(policies, key=lambda item: (float(item["utility"]), float(item["uncertainty"]))) if policies else None
        return {
            "state": "completed",
            "lanes": policies,
            "lane_count": len(policies),
            "priority_lane": priority.get("lane") if priority else None,
            "mean_uncertainty": round(sum(float(row["uncertainty"]) for row in policies) / max(1, len(policies)), 6),
            "counterfactual_lab": True,
            "prediction_calibration": True,
            "prediction_can_promote": False,
            "real_outcome_required_for_promotion": True,
            "revisable_forecasts": True,
            "old_evidence_expires": True,
            "permanent_lane_blocking": False,
            "stable_source_rewritten": False,
        }

    def _policy_rows(self) -> list[sqlite3.Row]:
        with self._connection() as connection:
            return connection.execute("SELECT * FROM predictive_policy ORDER BY lane").fetchall()

    def lane_policy(self, lane: str) -> dict[str, Any]:
        if lane not in LANES:
            raise ValueError(f"unknown predictive lane: {lane}")
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM predictive_policy WHERE lane=?", (lane,)).fetchone()
        if row is None:
            self._initialize()
            return self.lane_policy(lane)
        return dict(row)

    def interval_for(self, lane: str, base_seconds: int | float) -> int:
        policy = policy_dynamic_value('dyn_170407847291e91c6b10e70f', self.lane_policy(lane))
        return max(60, int(round(float(base_seconds) * float(policy.get("interval_multiplier") or 1.0))))

    def population_for(self, lane: str, base_population: int) -> int:
        policy = policy_dynamic_value('dyn_caa4d932d7f300dd48e20299', self.lane_policy(lane))
        return max(1, int(round(int(base_population) * float(policy.get("population_multiplier") or 1.0))))

    def intensity_for(self, lane: str, base_intensity: float) -> float:
        policy = policy_dynamic_value('dyn_58d37592f010e59777b9d190', self.lane_policy(lane))
        return _clamp(float(base_intensity) * float(policy.get("intensity_multiplier") or 1.0), 0.0, 1.0)

    def prepare_forecast(self, lane: str) -> dict[str, Any]:
        policy = policy_dynamic_value('dyn_3732ec7e10204c3a7bda643d', self.lane_policy(lane))
        stamp = utc_now()
        signature = _signature(
            lane,
            policy.get("mode"),
            policy.get("expected_success"),
            policy.get("expected_promotion"),
            policy.get("expected_gain"),
            policy.get("expected_cost"),
            stamp,
            time.time_ns(),
        )
        with self._connection() as connection:
            cursor = connection.execute(
                "INSERT INTO predictive_forecasts(lane,mode,predicted_success,predicted_promotion,predicted_gain,predicted_cost,uncertainty,utility,confidence,signature,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    lane,
                    policy.get("mode", "balanced"),
                    float(policy.get("expected_success") or 0.5),
                    float(policy.get("expected_promotion") or 0.0),
                    float(policy.get("expected_gain") or 0.0),
                    float(policy.get("expected_cost") or 0.0),
                    float(policy.get("uncertainty") or 1.0),
                    float(policy.get("utility") or 0.5),
                    float(policy.get("confidence") or 0.0),
                    signature,
                    stamp,
                ),
            )
            forecast_id = int(cursor.lastrowid)
        return {
            "forecast_id": forecast_id,
            "lane": lane,
            "mode": policy.get("mode", "balanced"),
            "predicted_success": float(policy.get("expected_success") or 0.5),
            "predicted_promotion": float(policy.get("expected_promotion") or 0.0),
            "predicted_gain": float(policy.get("expected_gain") or 0.0),
            "predicted_cost": float(policy.get("expected_cost") or 0.0),
            "uncertainty": float(policy.get("uncertainty") or 1.0),
            "utility": float(policy.get("utility") or 0.5),
            "confidence": float(policy.get("confidence") or 0.0),
            "prediction_can_promote": False,
        }

    def observe_outcome(
        self,
        forecast_id: int,
        *,
        success: bool,
        promoted: bool,
        gain: float,
        wall_seconds: float,
        observed_at: str | None = None,
    ) -> dict[str, Any]:
        with self._connection() as connection:
            forecast = connection.execute("SELECT * FROM predictive_forecasts WHERE id=?", (int(forecast_id),)).fetchone()
            if forecast is None:
                raise ValueError("unknown predictive forecast")
            success_error = abs(float(forecast["predicted_success"]) - (1.0 if success else 0.0))
            promotion_error = abs(float(forecast["predicted_promotion"]) - (1.0 if promoted else 0.0))
            gain_scale = max(1.0, abs(float(gain)), abs(float(forecast["predicted_gain"])))
            gain_error = _clamp(abs(float(forecast["predicted_gain"]) - float(gain)) / gain_scale, 0.0, 1.0)
            cost_scale = max(1.0, float(wall_seconds), float(forecast["predicted_cost"]))
            cost_error = _clamp(abs(float(forecast["predicted_cost"]) - max(0.0, float(wall_seconds))) / cost_scale, 0.0, 1.0)
            calibration_error = _clamp(0.35 * success_error + 0.20 * promotion_error + 0.25 * gain_error + 0.20 * cost_error, 0.0, 1.0)
            try:
                connection.execute(
                    "INSERT INTO predictive_outcomes(forecast_id,lane,actual_success,actual_promoted,actual_gain,actual_cost,success_error,promotion_error,gain_error,cost_error,calibration_error,observed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        int(forecast_id),
                        str(forecast["lane"]),
                        1.0 if success else 0.0,
                        1.0 if promoted else 0.0,
                        float(gain),
                        max(0.0, float(wall_seconds)),
                        success_error,
                        promotion_error,
                        gain_error,
                        cost_error,
                        calibration_error,
                        observed_at or utc_now(),
                    ),
                )
                inserted = True
            except sqlite3.IntegrityError:
                inserted = False
        return {
            "forecast_id": int(forecast_id),
            "lane": str(forecast["lane"]),
            "inserted": inserted,
            "calibration_error": round(calibration_error, 6),
        }

    def summary(self, *, limit: int = 1) -> dict[str, Any]:
        lanes = [dict(row) for row in self._policy_rows()]
        with self._connection() as connection:
            counts = connection.execute(
                "SELECT (SELECT COUNT(*) FROM predictive_forecasts) AS forecasts, (SELECT COUNT(*) FROM predictive_outcomes) AS outcomes"
            ).fetchone()
            events = connection.execute(
                "SELECT lane,event,previous_mode,new_mode,reason,created_at FROM predictive_events ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        priority = max(lanes, key=lambda item: (float(item.get("utility") or 0.0), float(item.get("uncertainty") or 0.0))) if lanes else None
        return {
            "state": "ready",
            "version": VERSION,
            "lanes": lanes,
            "lane_count": len(lanes),
            "forecast_count": int(counts["forecasts"] if counts else 0),
            "outcome_count": int(counts["outcomes"] if counts else 0),
            "priority_lane": priority.get("lane") if priority else None,
            "mean_uncertainty": round(sum(float(row.get("uncertainty") or 0.0) for row in lanes) / max(1, len(lanes)), 6),
            "events": [dict(row) for row in events],
            "counterfactual_lab": True,
            "prediction_calibration": True,
            "prediction_can_promote": False,
            "real_outcome_required_for_promotion": True,
            "revisable_forecasts": True,
            "old_evidence_expires": True,
            "permanent_lane_blocking": False,
            "stable_source_rewritten": False,
        }
