from __future__ import annotations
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
import random
import sqlite3
import time
import uuid

from novelfinder.services.resource_decision_engine import (
    GENOME_DEFAULTS,
    ResourceDecisionEngine,
    normalize_genome,
)
from novelfinder.services.resource_strategy_engine import (
    STRUCTURE_DEFAULTS,
    normalize_strategy,
)


VERSION = "1.0.1-resource-evolution-chamber-r1.8-coevolution"
MODE = "policy_genome_mutation"

# Numeric stability envelope for evolutionary search. These are not provider
# rules and do not permanently block any resource; they only keep mutations
# numerically sane while the policy learns.
PARAM_SPECS: dict[str, tuple[float, float, float]] = {
    "verified_bonus": (0.0, 30.0, 1.5),
    "evidence_gap_penalty": (0.0, 25.0, 1.25),
    "capability_confidence_weight": (0.0, 30.0, 1.5),
    "capability_verified_weight": (0.0, 20.0, 1.0),
    "local_bonus": (0.0, 15.0, 0.75),
    "open_source_bonus": (0.0, 15.0, 0.75),
    "exploration_scale": (0.0, 20.0, 1.0),
    "installer_reliability_span": (0.0, 40.0, 2.0),
    "failure_occurrence_scale": (0.1, 6.0, 0.3),
    "recovery_scale": (0.0, 6.0, 0.3),
    "prefer_threshold": (50.0, 85.0, 1.75),
    "explore_threshold": (20.0, 70.0, 2.5),
    "recover_threshold": (2.0, 20.0, 0.9),
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def genome_fingerprint(genome: dict[str, Any]) -> str:
    raw = json.dumps(normalize_genome(genome), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


class ResourceEvolutionChamber:
    """Evolutionary policy laboratory for Resource Intelligence.

    Mutations happen in a policy genome, not in arbitrary production source
    code. Candidate genomes are evaluated in shadow mode, compared against the
    active ancestor, and only a better candidate can become active. Lineage is
    persistent and every promotion can be rolled back to its parent.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "resource_evolution.sqlite"
        self.engine = ResourceDecisionEngine(self.root)
        self._initialize()
        self._bootstrap()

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
                CREATE TABLE IF NOT EXISTS evolution_genomes(
                    genome_id TEXT PRIMARY KEY,
                    generation INTEGER NOT NULL,
                    parent_id TEXT,
                    fingerprint TEXT NOT NULL,
                    genome_json TEXT NOT NULL,
                    mutations_json TEXT NOT NULL DEFAULT '[]',
                    fitness REAL NOT NULL DEFAULT 0,
                    synthetic_fitness REAL NOT NULL DEFAULT 0,
                    real_fitness REAL NOT NULL DEFAULT 0,
                    evidence_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    promoted_at TEXT
                );

                CREATE TABLE IF NOT EXISTS evolution_runs(
                    run_id TEXT PRIMARY KEY,
                    generation INTEGER NOT NULL,
                    parent_id TEXT NOT NULL,
                    parent_fitness REAL NOT NULL,
                    best_candidate_id TEXT,
                    best_fitness REAL NOT NULL,
                    promoted INTEGER NOT NULL DEFAULT 0,
                    population INTEGER NOT NULL,
                    evidence_count INTEGER NOT NULL DEFAULT 0,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_evolution_genomes_status
                ON evolution_genomes(status,generation DESC);

                CREATE INDEX IF NOT EXISTS idx_evolution_genomes_generation
                ON evolution_genomes(generation DESC,fitness DESC);
                """
            )

    def _bootstrap(self) -> None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT genome_id FROM evolution_genomes WHERE status='active' LIMIT 1"
            ).fetchone()
            if row:
                return
            genome = normalize_genome(GENOME_DEFAULTS)
            fitness = self._fitness(genome)
            genome_id = "g0000_" + genome_fingerprint(genome)[:10]
            connection.execute(
                """
                INSERT OR REPLACE INTO evolution_genomes(
                    genome_id,generation,parent_id,fingerprint,genome_json,
                    mutations_json,fitness,synthetic_fitness,real_fitness,
                    evidence_count,status,created_at,promoted_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    genome_id,
                    0,
                    None,
                    genome_fingerprint(genome),
                    json.dumps(genome, sort_keys=True),
                    "[]",
                    float(fitness["fitness"]),
                    float(fitness["synthetic_fitness"]),
                    float(fitness["real_fitness"]),
                    int(fitness["evidence_count"]),
                    "active",
                    utc_now(),
                    utc_now(),
                ),
            )

    def _row_to_genome(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        value = dict(row)
        try:
            genome = json.loads(str(value.get("genome_json") or "{}"))
        except Exception:
            genome = {}
        try:
            mutations = json.loads(str(value.get("mutations_json") or "[]"))
        except Exception:
            mutations = []
        value["genome"] = normalize_genome(genome)
        value["mutations"] = mutations if isinstance(mutations, list) else []
        value["source_code_self_modification"] = False
        value["mode"] = MODE
        return value

    def active(self) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM evolution_genomes WHERE status='active' ORDER BY generation DESC LIMIT 1"
            ).fetchone()
        if row is None:
            self._bootstrap()
            return self.active()
        return self._row_to_genome(row)

    def active_genome(self) -> dict[str, float]:
        return dict(self.active()["genome"])

    def lineage(self, *, limit: int = 1) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM evolution_genomes
                WHERE status IN ('active','ancestor')
                ORDER BY generation DESC,created_at DESC LIMIT ?
                """,
                (max(1, min(200, int(limit))),),
            ).fetchall()
        return [self._row_to_genome(row) for row in rows]

    def _mutate(
        self,
        parent: dict[str, Any],
        rng: random.Random,
        *,
        intensity: float,
    ) -> tuple[dict[str, float], list[dict[str, Any]]]:
        child = normalize_genome(parent)
        intensity = _clamp(float(intensity), 0.01, 1.0)
        mutations: list[dict[str, Any]] = []
        keys = list(PARAM_SPECS)
        rng.shuffle(keys)
        minimum_changes = max(1, min(4, int(round(1 + intensity * 4))))
        selected = set(keys[:minimum_changes])
        for key in keys:
            if key not in selected and rng.random() > min(0.75, 0.20 + intensity * 0.65):
                continue
            low, high, step = PARAM_SPECS[key]
            before = float(child[key])
            delta = rng.gauss(0.0, step * max(0.15, intensity))
            after = _clamp(before + delta, low, high)
            if abs(after - before) < 1e-8:
                continue
            child[key] = after
            mutations.append(
                {
                    "gene": key,
                    "before": round(before, 6),
                    "after": round(after, 6),
                    "delta": round(after - before, 6),
                }
            )
        child = normalize_genome(child)
        # Record normalized threshold adjustment if it changed indirectly.
        for key in ("prefer_threshold", "explore_threshold", "recover_threshold"):
            before = float(parent.get(key, GENOME_DEFAULTS[key]))
            after = float(child[key])
            if abs(after - before) >= 1e-8 and not any(m["gene"] == key for m in mutations):
                mutations.append({"gene": key, "before": before, "after": after, "delta": after - before})
        return child, mutations

    def _synthetic_fitness(
        self,
        genome: dict[str, Any],
        strategy: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        genes = normalize_genome(genome)
        structure = normalize_strategy(strategy)
        now = utc_now()
        old = datetime.fromtimestamp(time.time() - 14 * 86400, timezone.utc).isoformat(timespec="seconds")

        def resource(resource_id: str, **updates: Any) -> dict[str, Any]:
            base = {
                "resource_id": resource_id,
                "name": resource_id,
                "provider": resource_id,
                "domain": resource_id + ".ai",
                "category": "llm",
                "free_type": "free_tier",
                "commercial_use": "allowed",
                "api_available": 1,
                "registration_required": 0,
                "local_capable": 0,
                "open_source": 0,
                "verification_status": "verified",
                "signup_state": "available",
                "score": 50.0,
                "last_verified_at": now,
                "last_used_at": None,
                "use_count": 0,
                "active": 1,
                "notes": "",
            }
            base.update(updates)
            return base

        def score(r: dict[str, Any], failures=None, recipe=None) -> dict[str, Any]:
            return self.engine._score_one(
                r,
                None,
                [],
                list(failures or []),
                dict(recipe or {}),
                failure_half_life_hours=24.0,
                exploration_weight=1.0,
                genome=genes,
                strategy=structure,
            )

        verified = score(resource("verified"))
        unverified = score(resource("unverified", verification_status="unverified"))
        success = score(resource("success"), recipe={"success_count": 8, "failure_count": 1})
        failed = score(resource("failed"), recipe={"success_count": 1, "failure_count": 8})
        fresh = score(resource("fresh", use_count=0))
        used = score(resource("used", use_count=100))
        recent_failure = score(
            resource("providerx", provider="ProviderX", domain="providerx.ai"),
            failures=[{
                "provider": "ProviderX",
                "stage": "signup",
                "error_type": "HTTPError",
                "occurrence_count": 6,
                "status": "investigating",
                "recovered_count": 0,
                "last_seen_at": now,
                "last_recovered_at": None,
            }],
        )
        old_failure = score(
            resource("providery", provider="ProviderY", domain="providery.ai"),
            failures=[{
                "provider": "ProviderY",
                "stage": "signup",
                "error_type": "HTTPError",
                "occurrence_count": 6,
                "status": "investigating",
                "recovered_count": 0,
                "last_seen_at": old,
                "last_recovered_at": None,
            }],
        )
        recovered = score(
            resource("providerz", provider="ProviderZ", domain="providerz.ai"),
            failures=[{
                "provider": "ProviderZ",
                "stage": "signup",
                "error_type": "HTTPError",
                "occurrence_count": 4,
                "status": "recovered",
                "recovered_count": 4,
                "last_seen_at": old,
                "last_recovered_at": now,
            }],
        )

        def margin(value: float, target: float, scale: float = 3.0) -> float:
            return _clamp(50.0 + (value - target) * scale, 0.0, 100.0)

        metrics = {
            "verification": margin(verified["adaptive_score"] - unverified["adaptive_score"], 10.0, 2.0),
            "installer_reliability": margin(success["adaptive_score"] - failed["adaptive_score"], 8.0, 2.5),
            "exploration": margin(
                fresh["components"].get("exploration", 0.0) - used["components"].get("exploration", 0.0),
                3.0,
                6.0,
            ),
            "recent_failure_response": margin(50.0 - recent_failure["adaptive_score"], -5.0, 1.4),
            "failure_decay": margin(old_failure["adaptive_score"] - recent_failure["adaptive_score"], 5.0, 2.0),
            "recovery": margin(recovered["adaptive_score"] - old_failure["adaptive_score"], 0.5, 4.0),
        }
        fitness = sum(metrics.values()) / max(1, len(metrics))
        return {
            "fitness": round(fitness, 6),
            "minimum_metric": round(min(metrics.values()), 6),
            "metrics": {key: round(value, 6) for key, value in metrics.items()},
        }

    def _real_fitness(
        self,
        genome: dict[str, Any],
        strategy: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        structure = normalize_strategy(strategy)
        preview = self.engine.preview(
            maximum=200,
            failure_half_life_hours=24.0,
            exploration_weight=1.0,
            genome=genome,
            strategy=structure,
            module_profile={"strength": 0.0},
        )
        rows = list(preview.get("top") or [])
        if not rows:
            return {"fitness": 50.0, "evidence_count": 0, "metrics": {"empty": 50.0}}

        points: list[float] = []
        evidence_count = 0
        installer_points: list[float] = []
        failure_points: list[float] = []
        verification_points: list[float] = []
        exploration_points: list[float] = []
        for item in rows:
            score = float(item.get("adaptive_score") or 0.0) / 100.0
            successes = int(item.get("installer_successes") or 0)
            failures = int(item.get("installer_failures") or 0)
            total = successes + failures
            if total:
                target = (successes + 1.0) / (total + 2.0)
                value = _clamp((1.0 - abs(score - target)) * 100.0, 0.0, 100.0)
                installer_points.append(value)
                points.append(value)
                evidence_count += min(5, total)
            if str(item.get("verification_status") or "") == "verified":
                value = _clamp(55.0 + max(0.0, score - 0.5) * 70.0, 0.0, 100.0)
                verification_points.append(value)
                points.append(value)
                evidence_count += 1
            recent = int(item.get("recent_failure_cases") or 0)
            if recent:
                penalty = float(item.get("failure_penalty") or 0.0)
                value = _clamp(45.0 + penalty * 3.0, 0.0, 100.0)
                failure_points.append(value)
                points.append(value)
                evidence_count += recent
            if int(item.get("use_count") or 0) == 0:
                exploration = float((item.get("components") or {}).get("exploration") or 0.0)
                value = _clamp(45.0 + exploration * 6.0, 0.0, 100.0)
                exploration_points.append(value)
                points.append(value)
                evidence_count += 1

        preferred = list(preview.get("preferred") or [])
        categories = {str(item.get("category") or "other") for item in preferred}
        diversity = 50.0 if not preferred else _clamp(40.0 + (len(categories) / len(preferred)) * 60.0, 0.0, 100.0)
        points.append(diversity)
        metrics = {
            "installer": sum(installer_points) / len(installer_points) if installer_points else 50.0,
            "failures": sum(failure_points) / len(failure_points) if failure_points else 50.0,
            "verification": sum(verification_points) / len(verification_points) if verification_points else 50.0,
            "exploration": sum(exploration_points) / len(exploration_points) if exploration_points else 50.0,
            "diversity": diversity,
        }
        return {
            "fitness": round(sum(points) / max(1, len(points)), 6),
            "evidence_count": int(evidence_count),
            "metrics": {key: round(float(value), 6) for key, value in metrics.items()},
        }

    def _fitness(
        self,
        genome: dict[str, Any],
        strategy: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        synthetic = self._synthetic_fitness(genome, strategy=strategy)
        real = self._real_fitness(genome, strategy=strategy)
        evidence = int(real["evidence_count"])
        real_weight = 0.45 if evidence >= 8 else (0.25 if evidence >= 3 else 0.10)
        synthetic_weight = 1.0 - real_weight
        # Small drift cost avoids pointless extreme genomes, but it does not
        # prevent exploration or create a permanent rule.
        normalized = normalize_genome(genome)
        drift_parts: list[float] = []
        for key, (low, high, _) in PARAM_SPECS.items():
            span = max(1e-9, high - low)
            drift_parts.append(abs(float(normalized[key]) - float(GENOME_DEFAULTS[key])) / span)
        drift = sum(drift_parts) / max(1, len(drift_parts))
        drift_cost = min(4.0, drift * 8.0)
        total = synthetic_weight * float(synthetic["fitness"]) + real_weight * float(real["fitness"]) - drift_cost
        return {
            "fitness": round(total, 6),
            "synthetic_fitness": float(synthetic["fitness"]),
            "synthetic_minimum_metric": float(synthetic["minimum_metric"]),
            "synthetic_metrics": synthetic["metrics"],
            "real_fitness": float(real["fitness"]),
            "real_metrics": real["metrics"],
            "evidence_count": evidence,
            "real_weight": real_weight,
            "drift_cost": round(drift_cost, 6),
        }

    def evolve(
        self,
        *,
        population: int = 10,
        mutation_intensity: float = 0.12,
        minimum_gain: float = 0.10,
        seed: int | None = None,
        strategy: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        started = utc_now()
        parent_row = self.active()
        parent = normalize_genome(parent_row["genome"])
        generation = int(parent_row.get("generation") or 0) + 1
        population = max(3, min(40, int(population)))
        mutation_intensity = _clamp(float(mutation_intensity), 0.01, 0.75)
        minimum_gain = _clamp(float(minimum_gain), 0.0, 20.0)
        rng = random.Random(seed if seed is not None else int(time.time_ns() ^ os_getpid_safe()))

        structure = normalize_strategy(strategy)
        parent_fitness = self._fitness(parent, strategy=structure)
        candidates: list[dict[str, Any]] = []
        seen = {genome_fingerprint(parent)}
        for index in range(population):
            for _attempt in range(12):
                child, mutations = self._mutate(parent, rng, intensity=mutation_intensity)
                fingerprint = genome_fingerprint(child)
                if fingerprint not in seen and mutations:
                    seen.add(fingerprint)
                    break
            else:
                continue
            fitness = self._fitness(child, strategy=structure)
            candidate_id = f"g{generation:04d}_{fingerprint[:10]}_{index:02d}"
            candidate = {
                "genome_id": candidate_id,
                "generation": generation,
                "parent_id": parent_row["genome_id"],
                "fingerprint": fingerprint,
                "genome": child,
                "mutations": mutations,
                **fitness,
            }
            candidates.append(candidate)

        candidates.sort(key=lambda item: (float(item["fitness"]), float(item["synthetic_minimum_metric"])), reverse=True)
        best = candidates[0] if candidates else None
        promoted = bool(
            best
            and float(best["fitness"]) >= float(parent_fitness["fitness"]) + minimum_gain
            and float(best["synthetic_minimum_metric"]) >= 35.0
        )
        run_id = uuid.uuid4().hex
        now = utc_now()
        with self._connection() as connection:
            for candidate in candidates:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO evolution_genomes(
                        genome_id,generation,parent_id,fingerprint,genome_json,
                        mutations_json,fitness,synthetic_fitness,real_fitness,
                        evidence_count,status,created_at,promoted_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        candidate["genome_id"],
                        generation,
                        candidate["parent_id"],
                        candidate["fingerprint"],
                        json.dumps(candidate["genome"], sort_keys=True),
                        json.dumps(candidate["mutations"], sort_keys=True),
                        float(candidate["fitness"]),
                        float(candidate["synthetic_fitness"]),
                        float(candidate["real_fitness"]),
                        int(candidate["evidence_count"]),
                        "active" if promoted and candidate is best else "shadow",
                        now,
                        now if promoted and candidate is best else None,
                    ),
                )
            if promoted and best:
                connection.execute(
                    "UPDATE evolution_genomes SET status='ancestor' WHERE genome_id=?",
                    (str(parent_row["genome_id"]),),
                )
                connection.execute(
                    "UPDATE evolution_genomes SET status='shadow' WHERE generation=? AND genome_id<>? AND status='active'",
                    (generation, str(best["genome_id"])),
                )
            detail = {
                "mode": MODE,
                "minimum_gain": minimum_gain,
                "mutation_intensity": mutation_intensity,
                "source_code_self_modification": False,
                "active_strategy": structure,
                "candidate_fitness": [
                    {"genome_id": c["genome_id"], "fitness": c["fitness"]}
                    for c in candidates[:10]
                ],
            }
            connection.execute(
                """
                INSERT INTO evolution_runs(
                    run_id,generation,parent_id,parent_fitness,best_candidate_id,
                    best_fitness,promoted,population,evidence_count,detail_json,
                    started_at,finished_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    run_id,
                    generation,
                    str(parent_row["genome_id"]),
                    float(parent_fitness["fitness"]),
                    str(best["genome_id"]) if best else None,
                    float(best["fitness"]) if best else float(parent_fitness["fitness"]),
                    int(promoted),
                    population,
                    int((best or parent_fitness).get("evidence_count") or 0),
                    json.dumps(detail, sort_keys=True),
                    started,
                    now,
                ),
            )

        active = self.active()
        return {
            "version": VERSION,
            "mode": MODE,
            "state": "promoted" if promoted else "shadow_complete",
            "generation": generation,
            "parent_id": parent_row["genome_id"],
            "parent_fitness": float(parent_fitness["fitness"]),
            "best_candidate_id": best["genome_id"] if best else None,
            "best_fitness": float(best["fitness"]) if best else float(parent_fitness["fitness"]),
            "fitness_gain": round((float(best["fitness"]) if best else float(parent_fitness["fitness"])) - float(parent_fitness["fitness"]), 6),
            "promoted": promoted,
            "active_genome_id": active["genome_id"],
            "active_generation": int(active["generation"]),
            "active_genome": active["genome"],
            "mutations": list(best.get("mutations") or []) if best else [],
            "population": len(candidates),
            "evidence_count": int((best or parent_fitness).get("evidence_count") or 0),
            "candidate_testing": "shadow",
            "strategy": structure,
            "source_code_self_modification": False,
            "static_failure_rules_added": False,
            "revisable": True,
        }

    def rollback_to_parent(self) -> dict[str, Any]:
        active = self.active()
        parent_id = str(active.get("parent_id") or "")
        if not parent_id:
            return {"state": "root_generation", "active_genome_id": active["genome_id"]}
        with self._connection() as connection:
            parent = connection.execute(
                "SELECT * FROM evolution_genomes WHERE genome_id=?",
                (parent_id,),
            ).fetchone()
            if parent is None:
                return {"state": "parent_missing", "active_genome_id": active["genome_id"]}
            connection.execute(
                "UPDATE evolution_genomes SET status='shadow' WHERE genome_id=?",
                (str(active["genome_id"]),),
            )
            connection.execute(
                "UPDATE evolution_genomes SET status='active',promoted_at=? WHERE genome_id=?",
                (utc_now(), parent_id),
            )
        restored = self.active()
        return {
            "state": "rolled_back",
            "active_genome_id": restored["genome_id"],
            "active_generation": int(restored["generation"]),
            "source_code_self_modification": False,
        }

    def summary(self, *, limit: int = 1) -> dict[str, Any]:
        active = self.active()
        with self._connection() as connection:
            runs = connection.execute(
                "SELECT * FROM evolution_runs ORDER BY finished_at DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            ).fetchall()
            mutation_count = connection.execute(
                "SELECT COUNT(*) FROM evolution_genomes WHERE status='ancestor'"
            ).fetchone()[0]
        run_items = []
        for row in runs:
            item = dict(row)
            try:
                item["detail"] = json.loads(item.pop("detail_json") or "{}")
            except Exception:
                item["detail"] = {}
            item["promoted"] = bool(item.get("promoted"))
            run_items.append(item)
        return {
            "version": VERSION,
            "mode": MODE,
            "active_genome_id": active["genome_id"],
            "generation": int(active["generation"]),
            "fitness": float(active["fitness"]),
            "synthetic_fitness": float(active["synthetic_fitness"]),
            "real_fitness": float(active["real_fitness"]),
            "evidence_count": int(active["evidence_count"]),
            "genome": active["genome"],
            "last_mutations": active["mutations"],
            "promoted_mutations": int(mutation_count),
            "lineage": self.lineage(limit=limit),
            "recent_runs": run_items,
            "candidate_testing": "shadow",
            "selection": "fitness_against_active_ancestor",
            "source_code_self_modification": False,
            "static_failure_rules_added": False,
            "revisable": True,
        }


def os_getpid_safe() -> int:
    try:
        import os
        return int(os.getpid())
    except Exception:
        return 0


__all__ = [
    "ResourceEvolutionChamber",
    "PARAM_SPECS",
    "VERSION",
    "MODE",
    "genome_fingerprint",
]
