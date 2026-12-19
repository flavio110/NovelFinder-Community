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
import sqlite3
import time
import uuid

from novelfinder.services.resource_speciation_runtime import (
    SPECIES_ORDER,
    SPECIES_LABELS,
    apply_species_profile,
    load_active_species_profile,
    load_active_species_registry,
    normalize_species_id,
    route_species,
)


VERSION = "1.0.1-resource-species-council-r2.3-adaptive-speciation"
MODE = "cooperative_competitive_species_council"
NEUTRAL_ALPHA = 2.0
NEUTRAL_BETA = 2.0
TRUST_HALF_LIFE_HOURS = 14.0 * 24.0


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


def _canonical_species_id(value: Any) -> str:
    raw = str(value or "").strip().casefold()
    if raw.startswith("emergent_"):
        return raw
    return normalize_species_id(raw)


def _species_sort_key(value: str) -> tuple[int, int, str]:
    sid = _canonical_species_id(value)
    if sid in SPECIES_ORDER:
        return (0, SPECIES_ORDER.index(sid), sid)
    return (1, 999, sid)


def _pair(left: str, right: str) -> tuple[str, str]:
    a = _canonical_species_id(left)
    b = _canonical_species_id(right)
    return tuple(sorted((a, b), key=_species_sort_key))  # type: ignore[return-value]


def _decay_evidence(alpha: float, beta: float, updated_at: Any) -> tuple[float, float]:
    when = _parse_time(updated_at)
    if not when:
        return max(NEUTRAL_ALPHA, float(alpha)), max(NEUTRAL_BETA, float(beta))
    age_hours = max(0.0, (time.time() - when) / 3600.0)
    factor = math.pow(0.5, age_hours / TRUST_HALF_LIFE_HOURS)
    evidence_alpha = max(0.0, float(alpha) - NEUTRAL_ALPHA) * factor
    evidence_beta = max(0.0, float(beta) - NEUTRAL_BETA) * factor
    return NEUTRAL_ALPHA + evidence_alpha, NEUTRAL_BETA + evidence_beta


def _trust(alpha: float, beta: float) -> float:
    total = max(1e-9, float(alpha) + float(beta))
    return _clamp(float(alpha) / total, 0.0, 1.0)


class ResourceSpeciesCouncil:
    """Cooperation and competition layer above R2.0 specialist species.

    The council never creates a permanent provider/failure deny rule. Species
    accumulate revisable trust from real installer outcomes, old evidence
    decays toward neutral, and ambiguous cases can form temporary coalitions.
    Mutable generated modules remain quarantined; this class consumes only the
    Stable-compiled species profiles exposed by the R2.0 runtime.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "resource_species_council.sqlite"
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
                CREATE TABLE IF NOT EXISTS species_reputation(
                    species_id TEXT PRIMARY KEY,
                    alpha REAL NOT NULL DEFAULT 2,
                    beta REAL NOT NULL DEFAULT 2,
                    participations INTEGER NOT NULL DEFAULT 0,
                    competitions_won INTEGER NOT NULL DEFAULT 0,
                    positive_outcomes INTEGER NOT NULL DEFAULT 0,
                    negative_outcomes INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS species_alliances(
                    species_a TEXT NOT NULL,
                    species_b TEXT NOT NULL,
                    alpha REAL NOT NULL DEFAULT 2,
                    beta REAL NOT NULL DEFAULT 2,
                    participations INTEGER NOT NULL DEFAULT 0,
                    positive_outcomes INTEGER NOT NULL DEFAULT 0,
                    negative_outcomes INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(species_a,species_b)
                );
                CREATE TABLE IF NOT EXISTS council_observations(
                    signature TEXT PRIMARY KEY,
                    resource_id TEXT NOT NULL,
                    coalition_json TEXT NOT NULL,
                    winner_species TEXT NOT NULL,
                    reward REAL NOT NULL,
                    evidence_weight REAL NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS council_events(
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    resource_id TEXT NOT NULL DEFAULT '',
                    detail_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _bootstrap(self) -> None:
        now = utc_now()
        with self._connection() as connection:
            for species_id in SPECIES_ORDER:
                connection.execute(
                    "INSERT OR IGNORE INTO species_reputation(species_id,alpha,beta,updated_at) VALUES(?,?,?,?)",
                    (species_id, NEUTRAL_ALPHA, NEUTRAL_BETA, now),
                )

    def _label(self, species_id: str) -> str:
        sid = _canonical_species_id(species_id)
        if sid in SPECIES_LABELS:
            return SPECIES_LABELS[sid]
        try:
            from novelfinder.services.resource_adaptive_speciation import ResourceAdaptiveSpeciation
            return ResourceAdaptiveSpeciation(self.root).label(sid)
        except Exception:
            return "Emergent " + sid[-8:]

    def reputation(self, species_id: str) -> dict[str, Any]:
        species_id = _canonical_species_id(species_id)
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM species_reputation WHERE species_id=?",
                (species_id,),
            ).fetchone()
        if not row:
            alpha, beta = NEUTRAL_ALPHA, NEUTRAL_BETA
            raw: dict[str, Any] = {}
        else:
            raw = dict(row)
            alpha, beta = _decay_evidence(raw.get("alpha") or NEUTRAL_ALPHA, raw.get("beta") or NEUTRAL_BETA, raw.get("updated_at"))
        return {
            "species_id": species_id,
            "label": self._label(species_id),
            "trust": round(_trust(alpha, beta), 6),
            "alpha": round(alpha, 6),
            "beta": round(beta, 6),
            "participations": int(raw.get("participations") or 0),
            "competitions_won": int(raw.get("competitions_won") or 0),
            "positive_outcomes": int(raw.get("positive_outcomes") or 0),
            "negative_outcomes": int(raw.get("negative_outcomes") or 0),
            "evidence_decays_to_neutral": True,
        }

    def alliance(self, left: str, right: str) -> dict[str, Any]:
        a, b = _pair(left, right)
        if a == b:
            return {"species_a": a, "species_b": b, "affinity": 1.0, "participations": 0}
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM species_alliances WHERE species_a=? AND species_b=?",
                (a, b),
            ).fetchone()
        if not row:
            alpha, beta = NEUTRAL_ALPHA, NEUTRAL_BETA
            raw: dict[str, Any] = {}
        else:
            raw = dict(row)
            alpha, beta = _decay_evidence(raw.get("alpha") or NEUTRAL_ALPHA, raw.get("beta") or NEUTRAL_BETA, raw.get("updated_at"))
        return {
            "species_a": a,
            "species_b": b,
            "affinity": round(_trust(alpha, beta), 6),
            "alpha": round(alpha, 6),
            "beta": round(beta, 6),
            "participations": int(raw.get("participations") or 0),
            "positive_outcomes": int(raw.get("positive_outcomes") or 0),
            "negative_outcomes": int(raw.get("negative_outcomes") or 0),
        }

    def evaluate(
        self,
        adaptive_score: float,
        resource: dict[str, Any],
        context: dict[str, Any] | None = None,
        *,
        maximum_members: int = 3,
    ) -> dict[str, Any]:
        context = dict(context or {})
        maximum_members = max(1, min(8, int(maximum_members)))
        route = route_species(resource, context)
        route_scores = {species: max(0.0, float((route.get("scores") or {}).get(species) or 0.0)) for species in SPECIES_ORDER}
        max_route = max(route_scores.values()) if route_scores else 0.0
        registry = load_active_species_registry(self.root)
        active = registry.get("species") if isinstance(registry, dict) else {}
        active = active if isinstance(active, dict) else {}
        candidates: list[dict[str, Any]] = []
        for species_id in SPECIES_ORDER:
            route_relevance = route_scores[species_id] / max(1.0, max_route)
            rep = self.reputation(species_id)
            participation = max(0, int(rep.get("participations") or 0))
            exploration = 1.0 / math.sqrt(1.0 + participation)
            row = active.get(species_id) if isinstance(active.get(species_id), dict) else {}
            profile = load_active_species_profile(self.root, species_id)
            specialist_score, specialist_adjustment = apply_species_profile(
                adaptive_score,
                resource,
                context,
                species_id=species_id,
                profile=profile,
                specialization_confidence=route_relevance,
            )
            trust = float(rep.get("trust") or 0.5)
            bid = 0.62 * route_relevance + 0.28 * trust + 0.10 * exploration
            candidates.append(
                {
                    "species_id": species_id,
                    "label": SPECIES_LABELS[species_id],
                    "route_score": round(route_scores[species_id], 6),
                    "route_relevance": round(route_relevance, 6),
                    "trust": round(trust, 6),
                    "exploration": round(exploration, 6),
                    "bid": round(bid, 6),
                    "specialist_score": round(float(specialist_score), 6),
                    "specialist_adjustment": round(float(specialist_adjustment), 6),
                    "generation": int((row or {}).get("generation") or 0),
                    "module_id": str((row or {}).get("module_id") or ""),
                }
            )

        try:
            from novelfinder.services.resource_adaptive_speciation import ResourceAdaptiveSpeciation
            emergent_rows = ResourceAdaptiveSpeciation(self.root).council_candidates(adaptive_score, resource, context)
        except Exception:
            emergent_rows = []
        for emergent in emergent_rows:
            species_id = str(emergent.get("species_id") or "")
            if not species_id:
                continue
            rep = self.reputation(species_id)
            participation = max(0, int(rep.get("participations") or 0))
            exploration = 1.0 / math.sqrt(1.0 + participation)
            route_relevance = _clamp(float(emergent.get("route_relevance") or 0.0), 0.0, 1.0)
            trust = float(rep.get("trust") or 0.5)
            bid = 0.62 * route_relevance + 0.28 * trust + 0.10 * exploration
            candidates.append({
                **emergent,
                "trust": round(trust, 6),
                "exploration": round(exploration, 6),
                "bid": round(bid, 6),
            })

        candidates.sort(key=lambda row: (-float(row["bid"]), _species_sort_key(str(row["species_id"]))))
        primary_species = normalize_species_id(route.get("species_id"))
        winner_species = str(candidates[0]["species_id"]) if candidates else primary_species
        runner_relevance = float(candidates[1]["route_relevance"]) if len(candidates) > 1 else 0.0
        positive_routes = sum(1 for value in route_scores.values() if value > 0.0)
        ambiguous = bool(
            float(route.get("confidence") or 0.0) < 0.76
            or runner_relevance >= 0.48
            or positive_routes >= 2
        )

        if ambiguous:
            selected = [row for row in candidates if float(row["route_relevance"]) >= 0.20 or float(row["trust"]) >= 0.62][:maximum_members]
            if not selected:
                selected = candidates[:1]
            if primary_species not in {str(row["species_id"]) for row in selected}:
                primary = next((row for row in candidates if row["species_id"] == primary_species), None)
                if primary is not None:
                    selected = ([primary] + selected)[:maximum_members]
        else:
            selected = candidates[:1]

        if winner_species not in {str(row["species_id"]) for row in selected}:
            winner = next((row for row in candidates if row["species_id"] == winner_species), None)
            if winner is not None:
                selected = ([winner] + selected)[:maximum_members]

        weights: list[float] = []
        for row in selected:
            affinity = 1.0 if row["species_id"] == winner_species else float(self.alliance(winner_species, str(row["species_id"])).get("affinity") or 0.5)
            weight = max(0.01, float(row["bid"])) * (0.75 + 0.50 * float(row["trust"])) * (0.80 + 0.40 * affinity)
            weights.append(weight)
        total_weight = sum(weights) or 1.0
        for row, weight in zip(selected, weights):
            row["council_weight"] = round(weight / total_weight, 6)

        consensus_score = sum(float(row["specialist_score"]) * float(row["council_weight"]) for row in selected) if selected else float(adaptive_score)
        member_scores = [float(row["specialist_score"]) for row in selected]
        if len(member_scores) > 1:
            mean = sum(member_scores) / len(member_scores)
            variance = sum((value - mean) ** 2 for value in member_scores) / len(member_scores)
            disagreement = _clamp(math.sqrt(variance) / 12.0, 0.0, 1.0)
        else:
            disagreement = 0.0
        mean_trust = sum(float(row["trust"]) * float(row["council_weight"]) for row in selected) if selected else 0.5
        council_confidence = _clamp(
            float(route.get("confidence") or 0.45) * (0.65 + 0.55 * mean_trust) * (1.0 - 0.35 * disagreement),
            0.0,
            1.0,
        )
        raw_adjustment = consensus_score - float(adaptive_score)
        council_adjustment = _clamp(raw_adjustment * (0.65 + 0.35 * council_confidence), -10.0, 10.0)
        final_score = _clamp(float(adaptive_score) + council_adjustment, 0.0, 100.0)

        return {
            "version": VERSION,
            "mode": "coalition" if len(selected) > 1 else "specialist",
            "primary_species_id": primary_species,
            "winner_species_id": winner_species,
            "winner_label": self._label(winner_species),
            "route_confidence": round(float(route.get("confidence") or 0.0), 6),
            "council_confidence": round(council_confidence, 6),
            "disagreement": round(disagreement, 6),
            "score": round(final_score, 6),
            "adjustment": round(council_adjustment, 6),
            "coalition": selected,
            "candidates": candidates,
            "route": route,
            "competition": True,
            "cooperation": len(selected) > 1,
            "trust_revisable": True,
            "old_evidence_decays": True,
            "adaptive_speciation": True,
            "open_ended_taxonomy": True,
            "static_failure_rules": False,
        }

    def _observation_signature(self, decision: dict[str, Any]) -> str:
        raw = {
            "resource_id": str(decision.get("resource_id") or ""),
            "installer_successes": int(decision.get("installer_successes") or 0),
            "installer_failures": int(decision.get("installer_failures") or 0),
            "matched_failure_cases": int(decision.get("matched_failure_cases") or 0),
            "recent_failure_cases": int(decision.get("recent_failure_cases") or 0),
            "recovery_bonus": round(float(decision.get("recovery_bonus") or 0.0), 4),
            "coalition": [str(row.get("species_id") or "") for row in decision.get("council_coalition") or []],
        }
        return hashlib.sha256(json.dumps(raw, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def observe_decision(self, decision: dict[str, Any]) -> dict[str, Any]:
        successes = max(0, int(decision.get("installer_successes") or 0))
        failures = max(0, int(decision.get("installer_failures") or 0))
        recovery_bonus = max(0.0, float(decision.get("recovery_bonus") or 0.0))
        if successes + failures <= 0 and recovery_bonus <= 0.0:
            return {"learned": False, "reason": "no_real_outcome_evidence"}
        coalition = [row for row in decision.get("council_coalition") or [] if isinstance(row, dict)]
        if not coalition:
            return {"learned": False, "reason": "no_coalition"}
        signature = self._observation_signature(decision)
        with self._connection() as connection:
            if connection.execute("SELECT 1 FROM council_observations WHERE signature=?", (signature,)).fetchone():
                return {"learned": False, "reason": "already_observed", "signature": signature}

        total = successes + failures
        reward = (successes + 1.0) / (total + 2.0) if total > 0 else 0.5
        if recovery_bonus > 0.0 and int(decision.get("matched_failure_cases") or 0) > 0:
            reward = max(reward, _clamp(0.55 + recovery_bonus / 20.0, 0.55, 0.85))
        evidence_weight = _clamp(math.log1p(max(1, total)) / math.log(5.0), 0.35, 2.0)
        winner_species = _canonical_species_id(decision.get("council_winner_species") or decision.get("species_id"))
        now = utc_now()

        normalized_members: list[dict[str, Any]] = []
        raw_weights = [max(0.0, float(row.get("council_weight") or 0.0)) for row in coalition]
        total_weight = sum(raw_weights) or float(len(coalition))
        for row, raw_weight in zip(coalition, raw_weights):
            species_id = _canonical_species_id(row.get("species_id"))
            normalized_members.append({
                "species_id": species_id,
                "weight": (raw_weight / total_weight) if sum(raw_weights) > 0 else (1.0 / len(coalition)),
            })

        with self._connection() as connection:
            for member in normalized_members:
                species_id = member["species_id"]
                weight = float(member["weight"])
                row = connection.execute("SELECT * FROM species_reputation WHERE species_id=?", (species_id,)).fetchone()
                current = dict(row) if row else {"alpha": NEUTRAL_ALPHA, "beta": NEUTRAL_BETA, "updated_at": now}
                alpha, beta = _decay_evidence(current.get("alpha") or NEUTRAL_ALPHA, current.get("beta") or NEUTRAL_BETA, current.get("updated_at"))
                species_reward = reward
                if species_id == "failure_recovery" and recovery_bonus > 0.0:
                    species_reward = max(species_reward, 0.72)
                increment = evidence_weight * max(0.10, weight)
                alpha += species_reward * increment
                beta += (1.0 - species_reward) * increment
                connection.execute(
                    """
                    INSERT INTO species_reputation(species_id,alpha,beta,participations,competitions_won,positive_outcomes,negative_outcomes,updated_at)
                    VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(species_id) DO UPDATE SET
                        alpha=excluded.alpha,beta=excluded.beta,
                        participations=species_reputation.participations+1,
                        competitions_won=species_reputation.competitions_won+excluded.competitions_won,
                        positive_outcomes=species_reputation.positive_outcomes+excluded.positive_outcomes,
                        negative_outcomes=species_reputation.negative_outcomes+excluded.negative_outcomes,
                        updated_at=excluded.updated_at
                    """,
                    (
                        species_id, alpha, beta, 1, int(species_id == winner_species),
                        int(species_reward >= 0.5), int(species_reward < 0.5), now,
                    ),
                )

            for i, left in enumerate(normalized_members):
                for right in normalized_members[i + 1:]:
                    a, b = _pair(left["species_id"], right["species_id"])
                    if a == b:
                        continue
                    row = connection.execute("SELECT * FROM species_alliances WHERE species_a=? AND species_b=?", (a, b)).fetchone()
                    current = dict(row) if row else {"alpha": NEUTRAL_ALPHA, "beta": NEUTRAL_BETA, "updated_at": now}
                    alpha, beta = _decay_evidence(current.get("alpha") or NEUTRAL_ALPHA, current.get("beta") or NEUTRAL_BETA, current.get("updated_at"))
                    pair_weight = evidence_weight * max(0.10, min(float(left["weight"]), float(right["weight"])))
                    alpha += reward * pair_weight
                    beta += (1.0 - reward) * pair_weight
                    connection.execute(
                        """
                        INSERT INTO species_alliances(species_a,species_b,alpha,beta,participations,positive_outcomes,negative_outcomes,updated_at)
                        VALUES(?,?,?,?,?,?,?,?)
                        ON CONFLICT(species_a,species_b) DO UPDATE SET
                            alpha=excluded.alpha,beta=excluded.beta,
                            participations=species_alliances.participations+1,
                            positive_outcomes=species_alliances.positive_outcomes+excluded.positive_outcomes,
                            negative_outcomes=species_alliances.negative_outcomes+excluded.negative_outcomes,
                            updated_at=excluded.updated_at
                        """,
                        (a, b, alpha, beta, 1, int(reward >= 0.5), int(reward < 0.5), now),
                    )

            connection.execute(
                "INSERT INTO council_observations(signature,resource_id,coalition_json,winner_species,reward,evidence_weight,created_at) VALUES(?,?,?,?,?,?,?)",
                (
                    signature,
                    str(decision.get("resource_id") or ""),
                    json.dumps(normalized_members, sort_keys=True),
                    winner_species,
                    float(reward),
                    float(evidence_weight),
                    now,
                ),
            )
            connection.execute(
                "INSERT INTO council_events(event_id,event_type,resource_id,detail_json,created_at) VALUES(?,?,?,?,?)",
                (
                    f"council-{uuid.uuid4().hex}",
                    "outcome_observed",
                    str(decision.get("resource_id") or ""),
                    json.dumps({"winner_species": winner_species, "reward": reward, "coalition": normalized_members}, sort_keys=True),
                    now,
                ),
            )
        return {"learned": True, "signature": signature, "reward": round(reward, 6), "winner_species": winner_species}

    def observe_decisions(self, decisions: list[dict[str, Any]]) -> dict[str, Any]:
        learned = 0
        duplicates = 0
        skipped = 0
        for decision in decisions:
            result = self.observe_decision(decision)
            if result.get("learned"):
                learned += 1
            elif result.get("reason") == "already_observed":
                duplicates += 1
            else:
                skipped += 1
        return {"learned": learned, "duplicates": duplicates, "skipped": skipped, "revisable": True}

    def summary(self, *, limit: int = 1) -> dict[str, Any]:
        species_ids = list(SPECIES_ORDER)
        try:
            from novelfinder.services.resource_adaptive_speciation import ResourceAdaptiveSpeciation
            species_ids.extend(sorted(ResourceAdaptiveSpeciation(self.root).active_species()))
        except Exception:
            pass
        reputations = [self.reputation(species_id) for species_id in species_ids]
        alliances: list[dict[str, Any]] = []
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM species_alliances ORDER BY participations DESC,updated_at DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            ).fetchall()
            observations = int(connection.execute("SELECT COUNT(*) FROM council_observations").fetchone()[0])
            event_rows = connection.execute(
                "SELECT * FROM council_events ORDER BY created_at DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            ).fetchall()
        for row in rows:
            item = dict(row)
            alpha, beta = _decay_evidence(item.get("alpha") or NEUTRAL_ALPHA, item.get("beta") or NEUTRAL_BETA, item.get("updated_at"))
            alliances.append({
                "species_a": item["species_a"],
                "species_b": item["species_b"],
                "affinity": round(_trust(alpha, beta), 6),
                "participations": int(item.get("participations") or 0),
                "positive_outcomes": int(item.get("positive_outcomes") or 0),
                "negative_outcomes": int(item.get("negative_outcomes") or 0),
            })
        return {
            "version": VERSION,
            "state": "active",
            "mode": MODE,
            "species_count": len(reputations),
            "base_species_count": len(SPECIES_ORDER),
            "emergent_species_count": max(0, len(reputations) - len(SPECIES_ORDER)),
            "reputations": reputations,
            "alliances": alliances,
            "observations": observations,
            "recent_events": [dict(row) for row in event_rows],
            "cooperation": True,
            "competition": True,
            "temporary_coalitions": True,
            "trust_learning": True,
            "alliance_learning": True,
            "old_evidence_decays": True,
            "trust_revisable": True,
            "generated_code_imported_into_core": False,
            "stable_source_rewritten": False,
            "static_failure_rules": False,
        }


__all__ = ["VERSION", "MODE", "ResourceSpeciesCouncil"]
