from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import json
import math
import re
import sqlite3
import time

from novelfinder.services.resource_module_runtime import (
    normalize_module_profile,
    load_active_module_profile,
    load_active_module_record,
    apply_module_profile,
    module_selection_bonus,
)

from novelfinder.services.resource_strategy_engine import (
    STRUCTURE_DEFAULTS,
    normalize_strategy,
    exploration_component,
    failure_decay_factor,
    installer_reliability,
    evidence_adjustments,
    decision_confidence as structural_decision_confidence,
    aggregate_score,
)

from novelfinder.services.resource_speciation_runtime import (
    route_species,
    load_active_species_profile,
    apply_species_profile,
)

from novelfinder.services.resource_species_council import ResourceSpeciesCouncil


VERSION = "1.0.1-resource-decision-engine-r2.1-ecosystem-council"

GENOME_DEFAULTS = {
    "verified_bonus": 10.0,
    "evidence_gap_penalty": 6.0,
    "capability_confidence_weight": 10.0,
    "capability_verified_weight": 5.0,
    "local_bonus": 3.0,
    "open_source_bonus": 3.0,
    "exploration_scale": 5.0,
    "installer_reliability_span": 16.0,
    "failure_occurrence_scale": 1.5,
    "recovery_scale": 1.5,
    "prefer_threshold": 65.0,
    "explore_threshold": 45.0,
    "recover_threshold": 8.0,
}



def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean(value: Any, maximum: int = 1000) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:maximum]


def _norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _clean(value).casefold()).strip()


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def normalize_genome(value: dict[str, Any] | None = None) -> dict[str, float]:
    genome = dict(GENOME_DEFAULTS)
    if isinstance(value, dict):
        for key in genome:
            try:
                genome[key] = float(value.get(key, genome[key]))
            except Exception:
                pass
    # Broad engineering bounds prevent numeric instability while keeping the
    # learning policy free to move materially between generations. These are
    # not provider/failure deny rules.
    genome["verified_bonus"] = _clamp(genome["verified_bonus"], 0.0, 30.0)
    genome["evidence_gap_penalty"] = _clamp(genome["evidence_gap_penalty"], 0.0, 25.0)
    genome["capability_confidence_weight"] = _clamp(genome["capability_confidence_weight"], 0.0, 30.0)
    genome["capability_verified_weight"] = _clamp(genome["capability_verified_weight"], 0.0, 20.0)
    genome["local_bonus"] = _clamp(genome["local_bonus"], 0.0, 15.0)
    genome["open_source_bonus"] = _clamp(genome["open_source_bonus"], 0.0, 15.0)
    genome["exploration_scale"] = _clamp(genome["exploration_scale"], 0.0, 20.0)
    genome["installer_reliability_span"] = _clamp(genome["installer_reliability_span"], 0.0, 40.0)
    genome["failure_occurrence_scale"] = _clamp(genome["failure_occurrence_scale"], 0.1, 6.0)
    genome["recovery_scale"] = _clamp(genome["recovery_scale"], 0.0, 6.0)
    genome["prefer_threshold"] = _clamp(genome["prefer_threshold"], 50.0, 85.0)
    genome["explore_threshold"] = _clamp(genome["explore_threshold"], 20.0, 70.0)
    genome["recover_threshold"] = _clamp(genome["recover_threshold"], 2.0, 20.0)
    if genome["explore_threshold"] > genome["prefer_threshold"] - 5.0:
        genome["explore_threshold"] = genome["prefer_threshold"] - 5.0
    return genome


def _parse_time(value: Any) -> float:
    text = _clean(value, 120)
    if not text:
        return 0.0
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone()
    return bool(row)


def _provider_keys(resource: dict[str, Any]) -> set[str]:
    values = [
        resource.get("domain"),
        resource.get("provider"),
        resource.get("name"),
    ]
    keys: set[str] = set()
    ignored = {
        "www", "api", "app", "apps", "console", "platform", "cloud",
        "ai", "com", "net", "org", "io", "dev", "the", "service",
        "services", "provider", "pypi", "official",
    }
    for raw in values:
        normalized = _norm(raw)
        if not normalized:
            continue
        keys.add(normalized)
        for token in normalized.split():
            if len(token) >= 3 and token not in ignored:
                keys.add(token)
    domain = _clean(resource.get("domain"), 300).casefold().strip(".")
    parts = [part for part in domain.split(".") if part]
    if len(parts) >= 2:
        keys.add(_norm(" ".join(parts[-2:])))
        keys.add(_norm(parts[-2]))
    return {key for key in keys if key}


def _failure_matches(resource: dict[str, Any], failure: dict[str, Any]) -> bool:
    target = _norm(failure.get("provider"))
    if not target:
        return False
    for key in _provider_keys(resource):
        if key == target or key in target or target in key:
            return True
    return False


class ResourceDecisionEngine:
    """Adaptive resource ranking and decision memory.

    This engine never creates a permanent deny rule. It recomputes every score
    from current evidence, recent failures, recoveries, installer outcomes and
    exploration value. A resource can fall and later recover automatically.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.resource_db = policy_dynamic_value('dyn_e27f671021d8587eb1b17a0b', self.base / "resources.sqlite")
        self.learning_db = self.base / "signup_orchestrator.sqlite"
        self.installer_db = self.base / "resource_installer.sqlite"
        self.decision_db = self.base / "resource_decision_engine.sqlite"
        self.species_council = ResourceSpeciesCouncil(self.root)
        self._initialize()

    def _connect(self, path: Path) -> sqlite3.Connection:
        connection = sqlite3.connect(path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    @contextmanager
    def _connection(self, path: Path):
        """Open one SQLite handle and always release it before returning.

        sqlite3.Connection's native context manager commits/rolls back but does
        not close the handle. Windows keeps the database file locked until an
        explicit close, which is especially visible in TemporaryDirectory
        cleanup and atomic maintenance operations.
        """
        connection = self._connect(path)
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
        with self._connection(self.decision_db) as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS resource_decisions(
                    resource_id TEXT PRIMARY KEY,
                    base_score REAL NOT NULL DEFAULT 0,
                    last_applied_score REAL NOT NULL DEFAULT 0,
                    adaptive_score REAL NOT NULL DEFAULT 0,
                    decision_confidence REAL NOT NULL DEFAULT 0,
                    action TEXT NOT NULL DEFAULT 'observe',
                    preferred INTEGER NOT NULL DEFAULT 0,
                    category TEXT NOT NULL DEFAULT '',
                    provider TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL DEFAULT '',
                    reason_json TEXT NOT NULL DEFAULT '[]',
                    components_json TEXT NOT NULL DEFAULT '{}',
                    decided_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS resource_decision_events(
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    resource_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_resource_decisions_score
                ON resource_decisions(adaptive_score DESC);

                CREATE INDEX IF NOT EXISTS idx_resource_decision_events_resource
                ON resource_decision_events(resource_id, event_id DESC);
                """
            )

    def _saved(self) -> dict[str, dict[str, Any]]:
        with self._connection(self.decision_db) as connection:
            rows = connection.execute("SELECT * FROM resource_decisions").fetchall()
        return {str(row["resource_id"]): dict(row) for row in rows}

    def _resources(self) -> list[dict[str, Any]]:
        if not self.resource_db.is_file():
            return []
        with self._connection(self.resource_db) as connection:
            if not _table_exists(connection, "resources"):
                return []
            rows = connection.execute(
                """
                SELECT resource_id,name,provider,domain,category,free_type,
                       commercial_use,api_available,registration_required,
                       local_capable,open_source,verification_status,signup_state,
                       score,last_verified_at,last_used_at,use_count,active,notes
                FROM resources
                WHERE active=1
                ORDER BY score DESC,last_verified_at DESC
                LIMIT 500
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def _capabilities(self) -> dict[str, list[dict[str, Any]]]:
        output: dict[str, list[dict[str, Any]]] = {}
        if not self.resource_db.is_file():
            return output
        with self._connection(self.resource_db) as connection:
            if not _table_exists(connection, "resource_capabilities"):
                return output
            rows = connection.execute(
                "SELECT resource_id,capability,confidence,verified FROM resource_capabilities"
            ).fetchall()
        for row in rows:
            output.setdefault(str(row["resource_id"]), []).append(dict(row))
        return output

    def _failures(self) -> list[dict[str, Any]]:
        if not self.learning_db.is_file():
            return []
        with self._connection(self.learning_db) as connection:
            if not _table_exists(connection, "resource_failure_cases"):
                return []
            rows = connection.execute(
                """
                SELECT provider,stage,error_type,occurrence_count,status,
                       recovered_count,last_seen_at,last_recovered_at
                FROM resource_failure_cases
                ORDER BY last_seen_at DESC
                LIMIT 500
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def _recipe_stats(self) -> dict[str, dict[str, Any]]:
        output: dict[str, dict[str, Any]] = {}
        if not self.installer_db.is_file():
            return output
        with self._connection(self.installer_db) as connection:
            if not _table_exists(connection, "install_recipes"):
                return output
            rows = connection.execute(
                """
                SELECT resource_id,
                       SUM(success_count) AS success_count,
                       SUM(failure_count) AS failure_count,
                       COUNT(*) AS recipe_count,
                       MAX(updated_at) AS updated_at
                FROM install_recipes
                GROUP BY resource_id
                """
            ).fetchall()
        for row in rows:
            output[str(row["resource_id"])] = dict(row)
        return output

    def _base_score(self, resource: dict[str, Any], saved: dict[str, Any] | None) -> float:
        current = float(resource.get("score") or 0.0)
        if not saved:
            return current
        prior_applied = float(saved.get("last_applied_score") or 0.0)
        prior_base = float(saved.get("base_score") or 0.0)
        if abs(current - prior_applied) <= 0.02:
            return prior_base
        return current

    def _score_one(
        self,
        resource: dict[str, Any],
        saved: dict[str, Any] | None,
        capabilities: list[dict[str, Any]],
        failures: list[dict[str, Any]],
        recipe: dict[str, Any],
        *,
        failure_half_life_hours: float,
        exploration_weight: float,
        genome: dict[str, Any] | None = None,
        strategy: dict[str, Any] | None = None,
        module_profile: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        genes = normalize_genome(genome)
        structure = normalize_strategy(strategy)
        module = normalize_module_profile(module_profile if isinstance(module_profile, dict) else {"strength": 0.0})
        base = _clamp(self._base_score(resource, saved), 0.0, 100.0)
        components: dict[str, float] = {"base": base}

        verification = _clean(resource.get("verification_status"), 80).casefold()
        if verification == "verified":
            components["verified"] = genes["verified_bonus"]
        elif verification in {"review_required", "unverified"}:
            components["evidence_gap"] = -genes["evidence_gap_penalty"]

        cap_count = len(capabilities)
        if cap_count:
            average = sum(float(item.get("confidence") or 0.0) for item in capabilities) / cap_count
            verified_ratio = sum(int(item.get("verified") or 0) for item in capabilities) / cap_count
            components["capability_confidence"] = _clamp(average, 0, 1) * genes["capability_confidence_weight"]
            components["capability_verified"] = _clamp(verified_ratio, 0, 1) * genes["capability_verified_weight"]
        else:
            average = 0.0
            verified_ratio = 0.0

        if int(resource.get("local_capable") or 0):
            components["local"] = genes["local_bonus"]
        if int(resource.get("open_source") or 0):
            components["open_source"] = genes["open_source_bonus"]
        free_type = _clean(resource.get("free_type"), 80).casefold()
        if free_type and free_type != "unknown":
            components["known_free_model"] = 2.0
        if _clean(resource.get("commercial_use"), 80).casefold() == "allowed":
            components["commercial_evidence"] = 3.0
        if int(resource.get("api_available") or 0):
            components["api_available"] = 2.0

        use_count = max(0, int(resource.get("use_count") or 0))
        components["usage_experience"] = min(5.0, math.log1p(use_count) * 1.5)
        components["exploration"] = exploration_component(
            genes["exploration_scale"], use_count, exploration_weight, structure
        )

        successes = int(recipe.get("success_count") or 0)
        recipe_failures = int(recipe.get("failure_count") or 0)
        recipe_total = successes + recipe_failures
        reliability = installer_reliability(successes, recipe_failures, structure)
        if recipe_total:
            components["installer_reliability"] = (reliability - 0.5) * genes["installer_reliability_span"]

        now = time.time()
        matched_failures = [item for item in failures if _failure_matches(resource, item)]
        failure_penalty = 0.0
        recovery_bonus = 0.0
        recent_failure_count = 0
        occurrence_total = 0
        for item in matched_failures:
            seen = _parse_time(item.get("last_seen_at"))
            age_hours = max(0.0, (now - seen) / 3600.0) if seen else failure_half_life_hours
            decay = failure_decay_factor(age_hours, failure_half_life_hours, structure)
            occurrences = max(1, int(item.get("occurrence_count") or 1))
            occurrence_total += occurrences
            severity = min(18.0, genes["failure_occurrence_scale"] * occurrences)
            if _clean(item.get("status"), 80).casefold() == "regressed":
                severity += 3.0
            failure_penalty += severity * decay
            recovered = max(0, int(item.get("recovered_count") or 0))
            recovery_bonus += min(6.0, recovered * genes["recovery_scale"]) * decay
            if age_hours <= failure_half_life_hours:
                recent_failure_count += 1
        failure_penalty = min(30.0, failure_penalty)
        recovery_bonus = min(8.0, recovery_bonus)
        if failure_penalty:
            components["recent_failure_penalty"] = -failure_penalty
        if recovery_bonus:
            components["recovery_evidence"] = recovery_bonus

        components = evidence_adjustments(
            components, verification, average, verified_ratio, structure
        )
        evidence_points = 0.0
        evidence_points += 1.0 if verification == "verified" else 0.0
        evidence_points += min(1.0, cap_count / 2.0)
        evidence_points += min(1.0, recipe_total / 3.0)
        evidence_points += min(1.0, occurrence_total / 3.0)
        decision_confidence = structural_decision_confidence(evidence_points, structure)
        adaptive_before_module = aggregate_score(base, components, decision_confidence, structure)
        exploration_component_value = max(0.0, float(components.get("exploration") or 0.0))
        exploration_signal = _clamp(
            exploration_component_value / max(1.0, float(genes.get("exploration_scale") or 1.0)),
            0.0,
            1.0,
        )
        adaptive, module_adjustment = apply_module_profile(
            adaptive_before_module,
            verified=1.0 if verification == "verified" else 0.0,
            capability=_clamp((average + verified_ratio) / 2.0, 0.0, 1.0),
            reliability=reliability,
            exploration=exploration_signal,
            failure=_clamp(failure_penalty / 30.0, 0.0, 1.0),
            recovery=_clamp(recovery_bonus / 8.0, 0.0, 1.0),
            confidence=decision_confidence,
            novelty=1.0 / (1.0 + use_count),
            profile=module,
        )
        if abs(module_adjustment) >= 0.01:
            components["module_forge_adjustment"] = module_adjustment

        species_context = {
            "installer_successes": successes,
            "installer_failures": recipe_failures,
            "reliability_signal": reliability,
            "novelty_signal": 1.0 / (1.0 + use_count),
            "matched_failure_cases": len(matched_failures),
            "failure_signal": _clamp(failure_penalty / 30.0, 0.0, 1.0),
            "recovery_signal": _clamp(recovery_bonus / 8.0, 0.0, 1.0),
            "decision_confidence": decision_confidence,
            "evidence_signal": _clamp(evidence_points / 4.0, 0.0, 1.0),
            "use_count": use_count,
        }
        species_route = route_species(resource, species_context)
        species_id = str(species_route.get("species_id") or "discovery_search")
        species_profile = load_active_species_profile(self.root, species_id)
        council_result: dict[str, Any]
        try:
            council_result = self.species_council.evaluate(
                adaptive,
                resource,
                species_context,
                maximum_members=3,
            )
            adaptive = float(council_result.get("score") or adaptive)
            species_adjustment = float(council_result.get("adjustment") or 0.0)
        except Exception as exc:
            adaptive, species_adjustment = apply_species_profile(
                adaptive,
                resource,
                species_context,
                species_id=species_id,
                profile=species_profile,
                specialization_confidence=float(species_route.get("confidence") or 0.0),
            )
            council_result = {
                "mode": "fallback_single_specialist",
                "primary_species_id": species_id,
                "winner_species_id": species_id,
                "winner_label": str(species_route.get("label") or species_id),
                "route_confidence": float(species_route.get("confidence") or 0.0),
                "council_confidence": float(species_route.get("confidence") or 0.0),
                "disagreement": 0.0,
                "adjustment": species_adjustment,
                "coalition": [{
                    "species_id": species_id,
                    "label": str(species_route.get("label") or species_id),
                    "council_weight": 1.0,
                    "trust": 0.5,
                }],
                "error_type": type(exc).__name__,
                "static_failure_rules": False,
            }
        if abs(species_adjustment) >= 0.01:
            components["species_ecosystem_adjustment"] = species_adjustment

        selection_bonus = module_selection_bonus(
            {
                "use_count": use_count,
                "installer_successes": successes,
                "installer_failures": recipe_failures,
                "decision_confidence": decision_confidence,
            },
            module,
        )
        selection_score = _clamp(adaptive + selection_bonus, 0.0, 104.0)

        if failure_penalty >= genes["recover_threshold"]:
            action = "recover_then_retry"
        elif verification != "verified":
            action = "research_evidence"
        elif adaptive >= genes["prefer_threshold"]:
            action = "prefer"
        elif adaptive >= genes["explore_threshold"]:
            action = "explore"
        else:
            action = "observe"

        contributions = [
            (name, value)
            for name, value in components.items()
            if name != "base" and abs(float(value)) >= 0.25
        ]
        contributions.sort(key=lambda item: abs(float(item[1])), reverse=True)
        reasons = [
            {"factor": name, "delta": round(float(value), 3)}
            for name, value in contributions[:8]
        ]

        return {
            "resource_id": str(resource.get("resource_id") or ""),
            "name": _clean(resource.get("name"), 300),
            "provider": _clean(resource.get("provider") or resource.get("domain"), 300),
            "domain": _clean(resource.get("domain"), 300),
            "category": _clean(resource.get("category"), 200) or "other",
            "verification_status": verification,
            "base_score": round(base, 4),
            "adaptive_score_before_module": round(adaptive_before_module, 4),
            "adaptive_score": round(adaptive, 4),
            "module_forge_adjustment": round(module_adjustment, 4),
            "module_selection_bonus": round(selection_bonus, 4),
            "species_id": species_id,
            "species_label": str(species_route.get("label") or species_id),
            "species_confidence": round(float(species_route.get("confidence") or 0.0), 4),
            "species_adjustment": round(species_adjustment, 4),
            "species_reasons": list(species_route.get("reasons") or []),
            "species_profile": species_profile,
            "council_mode": str(council_result.get("mode") or "specialist"),
            "council_winner_species": str(council_result.get("winner_species_id") or species_id),
            "council_winner_label": str(council_result.get("winner_label") or species_route.get("label") or species_id),
            "council_confidence": round(float(council_result.get("council_confidence") or 0.0), 4),
            "council_disagreement": round(float(council_result.get("disagreement") or 0.0), 4),
            "council_coalition": list(council_result.get("coalition") or []),
            "council_competition": bool(council_result.get("competition", False)),
            "council_cooperation": bool(council_result.get("cooperation", False)),
            "selection_score": round(selection_score, 4),
            "decision_confidence": round(decision_confidence, 4),
            "action": action,
            "preferred": False,
            "components": {key: round(float(value), 4) for key, value in components.items()},
            "reasons": reasons,
            "capabilities": [
                {
                    "capability": _clean(item.get("capability"), 200),
                    "confidence": round(float(item.get("confidence") or 0.0), 4),
                    "verified": bool(item.get("verified")),
                }
                for item in capabilities
            ],
            "installer_successes": successes,
            "installer_failures": recipe_failures,
            "reliability_signal": reliability,
            "novelty_signal": 1.0 / (1.0 + use_count),
            "matched_failure_cases": len(matched_failures),
            "recent_failure_cases": recent_failure_count,
            "failure_penalty": round(failure_penalty, 4),
            "recovery_bonus": round(recovery_bonus, 4),
            "use_count": use_count,
            "revisable": True,
            "genome": genes,
            "strategy": structure,
            "module_profile": module,
        }

    def _select_preferred(self, decisions: list[dict[str, Any]], strategy: dict[str, Any] | None) -> None:
        structure = normalize_strategy(strategy)
        mode = structure["selection_mode"]
        eligible = [item for item in decisions if item.get("action") in {"prefer", "explore"}]
        if mode == "score_top":
            for item in eligible[:12]:
                item["preferred"] = True
            return
        if mode == "exploration_mix":
            exploratory = [item for item in eligible if int(item.get("use_count") or 0) == 0]
            established = [item for item in eligible if int(item.get("use_count") or 0) > 0]
            selected = exploratory[:4] + established[:8]
            seen = {str(item.get("resource_id") or "") for item in selected}
            for item in eligible:
                if len(selected) >= 12:
                    break
                rid = str(item.get("resource_id") or "")
                if rid not in seen:
                    selected.append(item)
                    seen.add(rid)
            for item in selected:
                item["preferred"] = True
            return
        selected_categories: set[str] = set()
        selected_capabilities: set[str] = set()
        for item in eligible:
            category = str(item.get("category") or "other")
            cap_names = [str(cap.get("capability") or "") for cap in item.get("capabilities") or []]
            useful = category not in selected_categories or any(name and name not in selected_capabilities for name in cap_names)
            if useful:
                item["preferred"] = True
                selected_categories.add(category)
                selected_capabilities.update(name for name in cap_names if name)
            if sum(1 for row in decisions if row.get("preferred")) >= 12:
                break

    def preview(
        self,
        *,
        maximum: int = 100,
        failure_half_life_hours: float = 24.0,
        exploration_weight: float = 1.0,
        genome: dict[str, Any] | None = None,
        strategy: dict[str, Any] | None = None,
        module_profile: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Compute ranking without persisting decisions or changing resource scores."""
        resources = policy_dynamic_value('dyn_c053924a27c53af243dfcdd5', self._resources())
        genes = normalize_genome(genome)
        module = normalize_module_profile(module_profile if isinstance(module_profile, dict) else load_active_module_profile(self.root))
        if not resources:
            return {
                "version": VERSION,
                "state": "idle",
                "reason": "resource_database_empty_or_uninitialized",
                "decisions": 0,
                "preferred": [],
                "top": [],
                "genome": genes,
                "strategy": normalize_strategy(strategy),
                "module_profile": module,
                "static_failure_rules": False,
                "revisable": True,
            }
        saved = self._saved()
        capabilities = self._capabilities()
        failures = self._failures()
        recipes = self._recipe_stats()
        decisions = [
            self._score_one(
                resource,
                saved.get(str(resource.get("resource_id") or "")),
                capabilities.get(str(resource.get("resource_id") or ""), []),
                failures,
                recipes.get(str(resource.get("resource_id") or ""), {}),
                failure_half_life_hours=max(1.0, float(failure_half_life_hours)),
                exploration_weight=float(exploration_weight),
                genome=genes,
                strategy=strategy,
                module_profile=module,
            )
            for resource in resources[: max(1, min(500, int(maximum)))]
        ]
        decisions.sort(key=lambda item: (item.get("selection_score", item["adaptive_score"]), item["adaptive_score"], item["decision_confidence"]), reverse=True)
        self._select_preferred(decisions, strategy)
        preferred = [item for item in decisions if item.get("preferred")]
        return {
            "version": VERSION,
            "state": "completed",
            "decisions": len(decisions),
            "preferred_count": len(preferred),
            "preferred": preferred[:12],
            "research_focus": [
                item for item in decisions
                if item.get("action") in {"research_evidence", "recover_then_retry"}
            ][:12],
            "top": decisions[:20],
            "learning_inputs": {
                "failure_cases": len(failures),
                "recipes": len(recipes),
                "resources": len(resources),
            },
            "genome": genes,
            "strategy": normalize_strategy(strategy),
            "module_profile": module,
            "static_failure_rules": False,
            "revisable": True,
            "decision_mode": "coevolutionary_genome_topology_modules_species_plus_ecosystem_council",
        }

    def refresh(
        self,
        *,
        maximum: int = 100,
        failure_half_life_hours: float = 24.0,
        exploration_weight: float = 1.0,
        apply_scores: bool = True,
        genome: dict[str, Any] | None = None,
        strategy: dict[str, Any] | None = None,
        module_profile: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        resources = policy_dynamic_value('dyn_a379e1fc55cd9f79e09e7cce', self._resources())
        genes = normalize_genome(genome)
        module = normalize_module_profile(module_profile if isinstance(module_profile, dict) else load_active_module_profile(self.root))
        if not resources:
            return {
                "version": VERSION,
                "state": "idle",
                "reason": "resource_database_empty_or_uninitialized",
                "decisions": 0,
                "preferred": [],
                "module_profile": module,
                "static_failure_rules": False,
                "revisable": True,
            }

        saved = self._saved()
        capabilities = self._capabilities()
        failures = self._failures()
        recipes = self._recipe_stats()
        decisions = [
            self._score_one(
                resource,
                saved.get(str(resource.get("resource_id") or "")),
                capabilities.get(str(resource.get("resource_id") or ""), []),
                failures,
                recipes.get(str(resource.get("resource_id") or ""), {}),
                failure_half_life_hours=max(1.0, float(failure_half_life_hours)),
                exploration_weight=float(exploration_weight),
                genome=genes,
                strategy=strategy,
                module_profile=module,
            )
            for resource in resources[: max(1, min(500, int(maximum)))]
        ]
        decisions.sort(key=lambda item: (item.get("selection_score", item["adaptive_score"]), item["adaptive_score"], item["decision_confidence"]), reverse=True)
        self._select_preferred(decisions, strategy)
        try:
            council_learning = self.species_council.observe_decisions(decisions)
        except Exception as exc:
            council_learning = {"learned": 0, "state": "unavailable", "error_type": type(exc).__name__, "revisable": True}

        now = utc_now()
        with self._connection(self.decision_db) as connection:
            for item in decisions:
                resource_id = policy_dynamic_value('dyn_2bf1dca361886f0c174108e3', str(item["resource_id"]))
                connection.execute(
                    """
                    INSERT INTO resource_decisions(
                        resource_id,base_score,last_applied_score,adaptive_score,
                        decision_confidence,action,preferred,category,provider,name,
                        reason_json,components_json,decided_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(resource_id) DO UPDATE SET
                        base_score=excluded.base_score,
                        last_applied_score=excluded.last_applied_score,
                        adaptive_score=excluded.adaptive_score,
                        decision_confidence=excluded.decision_confidence,
                        action=excluded.action,
                        preferred=excluded.preferred,
                        category=excluded.category,
                        provider=excluded.provider,
                        name=excluded.name,
                        reason_json=excluded.reason_json,
                        components_json=excluded.components_json,
                        decided_at=excluded.decided_at
                    """,
                    (
                        resource_id,
                        item["base_score"],
                        item["adaptive_score"] if apply_scores else float(saved.get(resource_id, {}).get("last_applied_score") or item["base_score"]),
                        item["adaptive_score"],
                        item["decision_confidence"],
                        item["action"],
                        int(bool(item["preferred"])),
                        item["category"],
                        item["provider"],
                        item["name"],
                        json.dumps(item["reasons"], ensure_ascii=False, sort_keys=True),
                        json.dumps(item["components"], ensure_ascii=False, sort_keys=True),
                        now,
                    ),
                )
            connection.execute(
                "INSERT INTO resource_decision_events(resource_id,event_type,detail_json,created_at) VALUES(?,?,?,?)",
                (
                    "",
                    "refresh",
                    json.dumps(
                        {
                            "decisions": len(decisions),
                            "preferred": sum(1 for item in decisions if item.get("preferred")),
                            "apply_scores": bool(apply_scores),
                            "genome": genes,
                            "strategy": normalize_strategy(strategy),
                            "module_profile": module,
                        },
                        sort_keys=True,
                    ),
                    now,
                ),
            )

        if apply_scores and self.resource_db.is_file():
            with self._connection(self.resource_db) as connection:
                if _table_exists(connection, "resources"):
                    for item in decisions:
                        connection.execute(
                            "UPDATE resources SET score=? WHERE resource_id=? AND active=1",
                            (float(item["adaptive_score"]), str(item["resource_id"])),
                        )

        preferred = [item for item in decisions if item.get("preferred")]
        research_focus = policy_dynamic_value('dyn_17a6b983b711919ef1f47908', [
            item for item in decisions
            if item.get("action") in {"research_evidence", "recover_then_retry"}
        ][:12])
        return {
            "version": VERSION,
            "state": "completed",
            "decisions": len(decisions),
            "preferred_count": len(preferred),
            "preferred": preferred[:12],
            "research_focus": research_focus,
            "top": decisions[:20],
            "scores_applied_to_resource_order": bool(apply_scores),
            "learning_inputs": {
                "failure_cases": len(failures),
                "recipes": len(recipes),
                "resources": len(resources),
            },
            "static_failure_rules": False,
            "revisable": True,
            "decision_mode": "coevolutionary_genome_topology_modules_species_plus_ecosystem_council",
            "genome": genes,
            "strategy": normalize_strategy(strategy),
            "module_profile": module,
            "module_record": load_active_module_record(self.root) if module_profile is None else {"profile": module, "compiled_semantics": True},
            "speciation": True,
            "species_council": True,
            "council_learning": council_learning,
            "updated_at": now,
        }

    def summary(self, *, limit: int = 1) -> dict[str, Any]:
        with self._connection(self.decision_db) as connection:
            rows = connection.execute(
                "SELECT * FROM resource_decisions ORDER BY adaptive_score DESC,decided_at DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["reasons"] = json.loads(item.pop("reason_json") or "[]")
            except Exception:
                item["reasons"] = []
            try:
                item["components"] = json.loads(item.pop("components_json") or "{}")
            except Exception:
                item["components"] = {}
            item["preferred"] = bool(item.get("preferred"))
            item["revisable"] = True
            items.append(item)
        try:
            council_summary = self.species_council.summary(limit=limit)
        except Exception as exc:
            council_summary = {"state": "unavailable", "error_type": type(exc).__name__, "reputations": [], "alliances": []}
        return {
            "version": VERSION,
            "count": len(items),
            "preferred": [item for item in items if item.get("preferred")],
            "top": items,
            "active_module": load_active_module_record(self.root),
            "speciation": True,
            "species_council": council_summary,
            "decision_mode": "coevolutionary_genome_topology_modules_species_plus_ecosystem_council",
            "static_failure_rules": False,
            "revisable": True,
        }


__all__ = ["ResourceDecisionEngine", "GENOME_DEFAULTS", "normalize_genome", "STRUCTURE_DEFAULTS", "normalize_strategy"]
