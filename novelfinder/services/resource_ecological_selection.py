from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import hashlib
import json
import math
import os
import sqlite3
import time
import uuid

from novelfinder.services.resource_speciation_runtime import (
    PROFILE_BOUNDS,
    SPECIES_ORDER,
    SPECIES_LABELS,
    load_active_species_profile,
)


VERSION = "1.0.1-resource-ecological-selection-r2.4"
MODE = "adaptive_ecological_selection_and_metabolic_budget"
BASE_ENERGY = 62.0
COST_HALF_LIFE_HOURS = 21.0 * 24.0


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _parse_time(value: Any) -> float:
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _profile_distance(left: dict[str, Any], right: dict[str, Any]) -> float:
    values: list[float] = []
    for key, bounds in PROFILE_BOUNDS.items():
        low, high = float(bounds[0]), float(bounds[1])
        span = max(1e-9, high - low)
        try:
            a = float(left.get(key) or 0.0)
            b = float(right.get(key) or 0.0)
        except Exception:
            continue
        values.append(abs(a - b) / span)
    return _clamp(sum(values) / max(1, len(values)), 0.0, 1.0)


class ResourceEcologicalSelection:
    """Natural-selection layer for the Resource Intelligence species ecosystem.

    This layer does not delete the Stable core or mutate source files. It keeps
    an ecological state for each specialist, learns measured execution cost,
    protects the five base species, and can place redundant/inefficient
    emergent species in reversible dormancy. Extinction is logical only: code
    and lineage remain available for audit and revival.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "resource_ecological_selection.sqlite"
        self.state_path = self.base / "resource_ecological_selection.json"
        self._initialize()
        self._bootstrap_base_species()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            try:
                connection.rollback()
            except Exception:
                pass
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS species_ecology (
                    species_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    energy REAL NOT NULL,
                    ecological_score REAL NOT NULL,
                    trust REAL NOT NULL,
                    fitness_signal REAL NOT NULL,
                    efficiency REAL NOT NULL,
                    redundancy REAL NOT NULL,
                    evidence_count INTEGER NOT NULL,
                    cost_observations INTEGER NOT NULL,
                    protected INTEGER NOT NULL,
                    niche_signature TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ecological_costs (
                    signature TEXT PRIMARY KEY,
                    species_id TEXT NOT NULL,
                    wall_seconds REAL NOT NULL,
                    cpu_seconds REAL NOT NULL,
                    memory_mb_seconds REAL NOT NULL,
                    outcome REAL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ecological_costs_species ON ecological_costs(species_id, created_at);
                CREATE TABLE IF NOT EXISTS ecological_transitions (
                    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    species_id TEXT NOT NULL,
                    from_status TEXT NOT NULL,
                    to_status TEXT NOT NULL,
                    energy REAL NOT NULL,
                    ecological_score REAL NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _bootstrap_base_species(self) -> None:
        now = utc_now()
        with self._connection() as connection:
            for species_id in SPECIES_ORDER:
                connection.execute(
                    """
                    INSERT INTO species_ecology(
                        species_id,status,energy,ecological_score,trust,fitness_signal,
                        efficiency,redundancy,evidence_count,cost_observations,protected,
                        niche_signature,reason,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(species_id) DO NOTHING
                    """,
                    (
                        species_id, "active", BASE_ENERGY, 0.62, 0.5, 0.62,
                        1.0, 0.0, 0, 0, 1, "", "base_species_protected", now,
                    ),
                )

    def observe_cost(
        self,
        species_id: str,
        *,
        wall_seconds: float = 0.0,
        cpu_seconds: float = 0.0,
        memory_mb_seconds: float = 0.0,
        outcome: float | bool | None = None,
        signature: str | None = None,
    ) -> dict[str, Any]:
        species_id = str(species_id or "").strip().casefold()
        if not species_id:
            return {"recorded": False, "reason": "missing_species_id"}
        wall = max(0.0, float(wall_seconds))
        cpu = policy_dynamic_value('dyn_f8212ace55670f1e8aac7097', max(0.0, float(cpu_seconds)))
        memory = max(0.0, float(memory_mb_seconds))
        normalized_outcome = None if outcome is None else _clamp(float(outcome), 0.0, 1.0)
        if signature:
            key = str(signature)
        else:
            payload = f"{species_id}|{wall:.6f}|{cpu:.6f}|{memory:.6f}|{normalized_outcome}|{time.time_ns()}"
            key = _sha(payload)
        with self._connection() as connection:
            try:
                connection.execute(
                    "INSERT INTO ecological_costs(signature,species_id,wall_seconds,cpu_seconds,memory_mb_seconds,outcome,created_at) VALUES(?,?,?,?,?,?,?)",
                    (key, species_id, wall, cpu, memory, normalized_outcome, utc_now()),
                )
            except sqlite3.IntegrityError:
                return {"recorded": False, "reason": "duplicate", "signature": key}
        return {"recorded": True, "signature": key, "species_id": species_id}

    def _cost_metrics(self, species_id: str) -> dict[str, float | int]:
        now = time.time()
        weighted_cost = 0.0
        weighted_outcome = 0.0
        outcome_weight = 0.0
        count = 0
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM ecological_costs WHERE species_id=? ORDER BY created_at DESC LIMIT 250",
                (species_id,),
            ).fetchall()
        for raw in rows:
            row = dict(raw)
            age_hours = max(0.0, (now - _parse_time(row.get("created_at"))) / 3600.0)
            decay = math.pow(0.5, age_hours / COST_HALF_LIFE_HOURS)
            cost_units = (
                float(row.get("wall_seconds") or 0.0)
                + 0.65 * float(row.get("cpu_seconds") or 0.0)
                + float(row.get("memory_mb_seconds") or 0.0) / 4096.0
            )
            weighted_cost += cost_units * decay
            if row.get("outcome") is not None:
                weighted_outcome += float(row.get("outcome")) * decay
                outcome_weight += decay
            count += 1
        efficiency = math.exp(-weighted_cost / 45.0)
        return {
            "cost_units": round(weighted_cost, 6),
            "efficiency": round(_clamp(efficiency, 0.0, 1.0), 6),
            "outcome": round(weighted_outcome / outcome_weight, 6) if outcome_weight > 0 else 0.5,
            "count": count,
        }

    def _reputation_map(self) -> dict[str, dict[str, Any]]:
        try:
            from novelfinder.services.resource_species_council import ResourceSpeciesCouncil
            rows = ResourceSpeciesCouncil(self.root).summary(limit=200).get("reputations") or []
            return {str(row.get("species_id") or ""): dict(row) for row in rows if isinstance(row, dict)}
        except Exception:
            return {}

    def _emergent_map(self) -> dict[str, dict[str, Any]]:
        try:
            from novelfinder.services.resource_adaptive_speciation import ResourceAdaptiveSpeciation
            return ResourceAdaptiveSpeciation(self.root).active_species()
        except Exception:
            return {}

    def _redundancy(self, species_id: str, emergent: dict[str, Any]) -> float:
        if not emergent:
            return 0.0
        profile = emergent.get("profile") if isinstance(emergent.get("profile"), dict) else {}
        parents = [str(emergent.get("primary_species") or ""), str(emergent.get("secondary_species") or "")]
        distances: list[float] = []
        for parent in parents:
            if parent not in SPECIES_ORDER:
                continue
            distances.append(_profile_distance(profile, load_active_species_profile(self.root, parent)))
        if not distances:
            return 0.0
        return _clamp(1.0 - min(distances) * 2.5, 0.0, 1.0)

    def _previous(self) -> dict[str, dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute("SELECT * FROM species_ecology").fetchall()
        return {str(row["species_id"]): dict(row) for row in rows}

    def refresh(
        self,
        *,
        maximum_active_emergent: int = 10,
        dormancy_threshold: float = 0.5,
        extinction_threshold: float = 0.1,
        revival_threshold: float = 0.9,
        minimum_evidence_for_pressure: int = 3,
    ) -> dict[str, Any]:
        maximum_active_emergent = max(1, min(64, int(maximum_active_emergent)))
        dormancy_threshold = policy_dynamic_value('dyn_ddf8fc2fda451d00db455589', _clamp(dormancy_threshold, 0.05, 0.85))
        extinction_threshold = policy_dynamic_value('dyn_d7b77579316725b79a006a8a', _clamp(extinction_threshold, 0.0, dormancy_threshold))
        revival_threshold = policy_dynamic_value('dyn_f5e162b1995191058763acc9', _clamp(revival_threshold, dormancy_threshold, 0.95))
        minimum_evidence_for_pressure = max(1, min(50, int(minimum_evidence_for_pressure)))

        previous = self._previous()
        reputations = self._reputation_map()
        emergent = self._emergent_map()
        species_ids = list(SPECIES_ORDER) + sorted(emergent)
        rows: list[dict[str, Any]] = []

        for species_id in species_ids:
            protected = species_id in SPECIES_ORDER
            rep = reputations.get(species_id) or {}
            trust = _clamp(float(rep.get("trust") or 0.5), 0.0, 1.0)
            participations = max(0, int(rep.get("participations") or 0))
            item = emergent.get(species_id) or {}
            if protected:
                fitness_signal = 0.62 + 0.22 * (trust - 0.5)
                redundancy = 0.0
                niche_signature = ""
            else:
                fitness = float(item.get("fitness") or 50.0)
                fitness_signal = _clamp((fitness - 42.0) / 24.0, 0.0, 1.0)
                redundancy = self._redundancy(species_id, item)
                niche_signature = str(item.get("niche_signature") or "")
            cost = self._cost_metrics(species_id)
            efficiency = float(cost["efficiency"])
            outcome = float(cost["outcome"])
            evidence_count = participations + int(cost["count"])
            novelty = 1.0 - redundancy
            ecological_score = _clamp(
                0.30 * trust
                + 0.25 * fitness_signal
                + 0.20 * efficiency
                + 0.15 * outcome
                + 0.10 * novelty,
                0.0,
                1.0,
            )
            old = previous.get(species_id) or {}
            old_energy = float(old.get("energy") or BASE_ENERGY)
            target_energy = ecological_score * 100.0
            energy = _clamp(0.62 * old_energy + 0.38 * target_energy, 0.0, 100.0)
            old_status = str(old.get("status") or "active")
            reason = "healthy"
            if protected:
                status = "active"
                energy = max(35.0, energy)
                reason = "base_species_protected"
            elif evidence_count < minimum_evidence_for_pressure:
                status = "active"
                reason = "grace_period_insufficient_evidence"
            elif old_status in {"dormant", "extinct"} and ecological_score >= revival_threshold:
                status = "active"
                reason = "recovered_above_revival_threshold"
            elif ecological_score <= extinction_threshold and evidence_count >= minimum_evidence_for_pressure + 2:
                status = "extinct"
                reason = "low_fitness_efficiency_after_evidence"
            elif ecological_score <= dormancy_threshold or (redundancy >= 0.97 and trust < 0.52):
                status = "dormant"
                reason = "low_ecological_value_or_high_redundancy"
            else:
                status = "active"
            rows.append({
                "species_id": species_id,
                "label": SPECIES_LABELS.get(species_id, str(item.get("label") or species_id)),
                "status": status,
                "energy": round(energy, 6),
                "ecological_score": round(ecological_score, 6),
                "trust": round(trust, 6),
                "fitness_signal": round(fitness_signal, 6),
                "efficiency": round(efficiency, 6),
                "cost_units": float(cost["cost_units"]),
                "outcome_signal": round(outcome, 6),
                "redundancy": round(redundancy, 6),
                "evidence_count": evidence_count,
                "cost_observations": int(cost["count"]),
                "protected": protected,
                "niche_signature": niche_signature,
                "reason": reason,
            })

        # Capacity pressure applies only to emergent species; base coverage is never removed.
        active_emergent = sorted(
            [row for row in rows if not row["protected"] and row["status"] == "active"],
            key=lambda row: (-float(row["ecological_score"]), -float(row["energy"]), str(row["species_id"])),
        )
        for row in active_emergent[maximum_active_emergent:]:
            row["status"] = "dormant"
            row["reason"] = "population_capacity_pressure"

        now = utc_now()
        transitions = 0
        with self._connection() as connection:
            for row in rows:
                old_status = str((previous.get(str(row["species_id"])) or {}).get("status") or "")
                connection.execute(
                    """
                    INSERT INTO species_ecology(
                        species_id,status,energy,ecological_score,trust,fitness_signal,
                        efficiency,redundancy,evidence_count,cost_observations,protected,
                        niche_signature,reason,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(species_id) DO UPDATE SET
                        status=excluded.status,energy=excluded.energy,ecological_score=excluded.ecological_score,
                        trust=excluded.trust,fitness_signal=excluded.fitness_signal,efficiency=excluded.efficiency,
                        redundancy=excluded.redundancy,evidence_count=excluded.evidence_count,
                        cost_observations=excluded.cost_observations,protected=excluded.protected,
                        niche_signature=excluded.niche_signature,reason=excluded.reason,updated_at=excluded.updated_at
                    """,
                    (
                        row["species_id"], row["status"], row["energy"], row["ecological_score"],
                        row["trust"], row["fitness_signal"], row["efficiency"], row["redundancy"],
                        row["evidence_count"], row["cost_observations"], int(bool(row["protected"])),
                        row["niche_signature"], row["reason"], now,
                    ),
                )
                if old_status and old_status != row["status"]:
                    transitions += 1
                    connection.execute(
                        "INSERT INTO ecological_transitions(species_id,from_status,to_status,energy,ecological_score,reason,created_at) VALUES(?,?,?,?,?,?,?)",
                        (row["species_id"], old_status, row["status"], row["energy"], row["ecological_score"], row["reason"], now),
                    )

        snapshot = {
            "version": VERSION,
            "updated_at": now,
            "species": {str(row["species_id"]): row for row in rows},
            "maximum_active_emergent": maximum_active_emergent,
        }
        _atomic_json(self.state_path, snapshot)
        return {
            "state": "completed",
            "species_count": len(rows),
            "active_count": sum(row["status"] == "active" for row in rows),
            "dormant_count": sum(row["status"] == "dormant" for row in rows),
            "extinct_count": sum(row["status"] == "extinct" for row in rows),
            "transitions": transitions,
            "species": rows,
            "population_cap": maximum_active_emergent,
            "base_species_protected": True,
        }

    def state_for(self, species_id: str) -> dict[str, Any]:
        species_id = str(species_id or "").strip().casefold()
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM species_ecology WHERE species_id=?", (species_id,)).fetchone()
        if not row:
            protected = species_id in SPECIES_ORDER
            return {
                "species_id": species_id,
                "status": "active",
                "energy": BASE_ENERGY,
                "ecological_score": 0.62 if protected else 0.5,
                "protected": protected,
            }
        value = dict(row)
        value["protected"] = bool(value.get("protected"))
        return value

    def selection_weight(self, species_id: str) -> float:
        row = self.state_for(species_id)
        status = str(row.get("status") or "active")
        energy = _clamp(float(row.get("energy") or BASE_ENERGY), 0.0, 100.0)
        if bool(row.get("protected")):
            return _clamp(0.75 + 0.35 * energy / 100.0, 0.75, 1.10)
        if status == "extinct":
            return 0.0
        if status == "dormant":
            return _clamp(0.12 + 0.20 * energy / 100.0, 0.12, 0.32)
        return _clamp(0.55 + 0.70 * energy / 100.0, 0.55, 1.25)

    def niche_birth_allowed(self, niche_signature: str, primary_species: str = "", secondary_species: str = "") -> dict[str, Any]:
        signature = str(niche_signature or "").strip()
        if not signature:
            return {"allowed": True, "reason": "missing_niche_signature"}
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM species_ecology WHERE niche_signature=? AND protected=0 ORDER BY ecological_score DESC",
                (signature,),
            ).fetchall()
        active = [dict(row) for row in rows if str(row["status"]) == "active"]
        if active:
            best = active[0]
            if int(best.get("evidence_count") or 0) >= 3 and float(best.get("energy") or 0.0) >= 78.0:
                return {
                    "allowed": False,
                    "reason": "niche_saturated_by_healthy_species",
                    "species_id": str(best.get("species_id") or ""),
                    "energy": round(float(best.get("energy") or 0.0), 6),
                }
        return {"allowed": True, "reason": "niche_open_or_needs_improvement"}

    def revive(self, species_id: str) -> dict[str, Any]:
        species_id = str(species_id or "").strip().casefold()
        if not species_id:
            return {"revived": False, "reason": "missing_species_id"}
        row = self.state_for(species_id)
        if bool(row.get("protected")):
            return {"revived": True, "species_id": species_id, "reason": "base_species_already_protected"}
        with self._connection() as connection:
            current = connection.execute("SELECT * FROM species_ecology WHERE species_id=?", (species_id,)).fetchone()
            if not current:
                return {"revived": False, "reason": "species_not_known"}
            old = dict(current)
            energy = max(50.0, float(old.get("energy") or 0.0))
            connection.execute(
                "UPDATE species_ecology SET status='active',energy=?,reason='manual_revival',updated_at=? WHERE species_id=?",
                (energy, utc_now(), species_id),
            )
            connection.execute(
                "INSERT INTO ecological_transitions(species_id,from_status,to_status,energy,ecological_score,reason,created_at) VALUES(?,?,?,?,?,?,?)",
                (species_id, str(old.get("status") or "unknown"), "active", energy, float(old.get("ecological_score") or 0.5), "manual_revival", utc_now()),
            )
        return {"revived": True, "species_id": species_id, "energy": energy}

    def transitions(self, *, limit: int = 1) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM ecological_transitions ORDER BY row_id DESC LIMIT ?",
                (max(1, min(300, int(limit))),),
            ).fetchall()
        return [dict(row) for row in rows]

    def summary(self, *, limit: int = 1) -> dict[str, Any]:
        with self._connection() as connection:
            rows = [dict(row) for row in connection.execute(
                "SELECT * FROM species_ecology ORDER BY protected DESC, ecological_score DESC, species_id"
            ).fetchall()]
            cost_count = int(connection.execute("SELECT COUNT(*) FROM ecological_costs").fetchone()[0])
        for row in rows:
            row["protected"] = bool(row.get("protected"))
        return {
            "version": VERSION,
            "state": "active",
            "mode": MODE,
            "species_count": len(rows),
            "active_count": sum(str(row.get("status")) == "active" for row in rows),
            "dormant_count": sum(str(row.get("status")) == "dormant" for row in rows),
            "extinct_count": sum(str(row.get("status")) == "extinct" for row in rows),
            "protected_base_species": len(SPECIES_ORDER),
            "mean_energy": round(sum(float(row.get("energy") or 0.0) for row in rows) / max(1, len(rows)), 6),
            "cost_observations": cost_count,
            "species": rows[:max(1, min(300, int(limit)))],
            "transitions": self.transitions(limit=limit),
            "metabolic_budget": True,
            "population_pressure": True,
            "reversible_dormancy": True,
            "logical_extinction_only": True,
            "niche_saturation_control": True,
            "base_species_protected": True,
            "old_cost_evidence_decays": True,
            "stable_source_rewritten": False,
            "static_failure_rules": False,
        }


__all__ = ["VERSION", "MODE", "ResourceEcologicalSelection"]
