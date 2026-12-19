from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from novelfinder.services.consistency_fabric import atomic_text_write
from novelfinder.services.consistency_fabric import write_state_json

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
import uuid


VERSION = "1.0.1-resource-intelligence-autopilot-r2.9-causal-experimentation+r2.8-predictive-evolution+r2.7-meta-fitness+r2.6-homeostasis+r2.5.1-runtime-state-schema-fix"
DEFAULT_ROOT = derive_project_root()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    write_state_json(
        path,
        value,
        domain="resource_intelligence_autopilot",
        critical=False,
    )


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}



def normalize_runtime_state(value: Any) -> dict[str, Any]:
    """Return a mapping for runtime state, tolerating legacy bool/None values.

    R2.5 briefly reused runtime keys as boolean capability flags. Existing
    state files may therefore contain True/False where the UI expects a dict.
    Keep this normalizer small and side-effect free so old state remains readable.
    """
    return value if isinstance(value, dict) else {}

def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # Do not use os.kill(pid, 0) on Windows: non-CTRL signals can be
        # treated as termination requests. Query the process handle instead.
        process_query_limited_information = 4096
        handle = ctypes.windll.kernel32.OpenProcess(
            process_query_limited_information,
            False,
            int(pid),
        )
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


@dataclass
class AutopilotConfig:
    enabled: bool = False
    start_with_novelfinder: bool = True
    cycle_seconds: int = 300
    automatic_resource_cycle: bool = False
    automatic_failure_research: bool = False
    failure_research_interval_seconds: int = 86400
    maximum_failure_cases_per_research: int = 1
    automatic_decision_engine: bool = False
    decision_failure_half_life_hours: int = 24
    decision_exploration_weight: float = 1.0
    apply_decision_scores: bool = True
    automatic_evolution: bool = False
    evolution_interval_seconds: int = 21600
    evolution_population: int = 10
    evolution_mutation_intensity: float = 0.12
    evolution_minimum_gain: float = 0.10
    automatic_structural_evolution: bool = False
    structural_evolution_interval_seconds: int = 43200
    structural_evolution_population: int = 12
    structural_evolution_mutation_intensity: float = 0.34
    structural_evolution_minimum_gain: float = 0.10
    automatic_module_forge: bool = False
    module_forge_interval_seconds: int = 86400
    module_forge_population: int = 8
    module_forge_mutation_intensity: float = 0.26
    module_forge_minimum_gain: float = 0.15
    automatic_speciation: bool = False
    speciation_interval_seconds: int = 86400
    speciation_population_per_species: int = 5
    speciation_mutation_intensity: float = 0.22
    speciation_minimum_gain: float = 0.10
    automatic_genetic_exchange: bool = False
    genetic_exchange_interval_seconds: int = 64800
    genetic_exchange_population_per_species: int = 6
    genetic_exchange_transfer_rate: float = 0.45
    genetic_exchange_minimum_gain: float = 0.08
    genetic_exchange_recombination_jitter: float = 0.04
    automatic_adaptive_speciation: bool = False
    adaptive_speciation_interval_seconds: int = 129600
    adaptive_speciation_maximum_niches: int = 2
    adaptive_speciation_population_per_niche: int = 6
    adaptive_speciation_mutation_intensity: float = 0.10
    adaptive_speciation_minimum_gain: float = 0.12
    automatic_ecological_selection: bool = False
    ecological_selection_interval_seconds: int = 21600
    ecological_maximum_active_emergent: int = 10
    ecological_dormancy_threshold: float = 0.5
    ecological_extinction_threshold: float = 0.1
    ecological_revival_threshold: float = 0.9
    ecological_minimum_evidence: int = 3
    automatic_metabolic_autonomy: bool = False
    metabolic_daily_budget_seconds: int = 60
    metabolic_history_half_life_hours: int = 72
    metabolic_minimum_observations: int = 2
    automatic_homeostasis: bool = False
    homeostasis_history_hours: int = 48
    homeostasis_minimum_observations: int = 6
    homeostasis_target_min_budget_ratio: float = 0.01
    homeostasis_target_max_budget_ratio: float = 0.06
    homeostasis_transition_streak: int = 2
    automatic_meta_fitness: bool = False
    meta_fitness_interval_seconds: int = 21600
    meta_fitness_history_hours: int = 96
    meta_fitness_minimum_observations: int = 8
    meta_fitness_learning_rate: float = 0.18
    meta_fitness_minimum_shift: float = 0.001
    automatic_predictive_evolution: bool = False
    predictive_refresh_interval_seconds: int = 3600
    predictive_history_hours: int = 168
    predictive_minimum_observations: int = 4
    predictive_exploration_weight: float = 0.25
    predictive_calibration_window: int = 40
    automatic_causal_evolution: bool = False
    causal_refresh_interval_seconds: int = 7200
    causal_history_hours: int = 336
    causal_minimum_trials: int = 6
    causal_maximum_adjustment: float = 0.20

    def normalized(self) -> "AutopilotConfig":
        return AutopilotConfig(
            enabled=bool(self.enabled),
            start_with_novelfinder=bool(self.start_with_novelfinder),
            cycle_seconds=max(60, min(86400, int(self.cycle_seconds))),
            automatic_resource_cycle=bool(self.automatic_resource_cycle),
            automatic_failure_research=bool(self.automatic_failure_research),
            failure_research_interval_seconds=max(
                300,
                min(7 * 86400, int(self.failure_research_interval_seconds)),
            ),
            maximum_failure_cases_per_research=max(
                1,
                min(10, int(self.maximum_failure_cases_per_research)),
            ),
            automatic_decision_engine=bool(self.automatic_decision_engine),
            decision_failure_half_life_hours=max(1, min(168, int(self.decision_failure_half_life_hours))),
            decision_exploration_weight=max(0.0, min(2.0, float(self.decision_exploration_weight))),
            apply_decision_scores=bool(self.apply_decision_scores),
            automatic_evolution=bool(self.automatic_evolution),
            evolution_interval_seconds=max(900, min(7 * 86400, int(self.evolution_interval_seconds))),
            evolution_population=max(3, min(40, int(self.evolution_population))),
            evolution_mutation_intensity=max(0.01, min(0.75, float(self.evolution_mutation_intensity))),
            evolution_minimum_gain=max(0.0, min(20.0, float(self.evolution_minimum_gain))),
            automatic_structural_evolution=bool(self.automatic_structural_evolution),
            structural_evolution_interval_seconds=max(1800, min(14 * 86400, int(self.structural_evolution_interval_seconds))),
            structural_evolution_population=max(4, min(50, int(self.structural_evolution_population))),
            structural_evolution_mutation_intensity=max(0.05, min(1.0, float(self.structural_evolution_mutation_intensity))),
            structural_evolution_minimum_gain=max(0.0, min(20.0, float(self.structural_evolution_minimum_gain))),
            automatic_module_forge=bool(self.automatic_module_forge),
            module_forge_interval_seconds=max(3600, min(30 * 86400, int(self.module_forge_interval_seconds))),
            module_forge_population=max(3, min(30, int(self.module_forge_population))),
            module_forge_mutation_intensity=max(0.02, min(1.0, float(self.module_forge_mutation_intensity))),
            module_forge_minimum_gain=max(0.0, min(20.0, float(self.module_forge_minimum_gain))),
            automatic_speciation=bool(self.automatic_speciation),
            speciation_interval_seconds=max(3600, min(30 * 86400, int(self.speciation_interval_seconds))),
            speciation_population_per_species=max(2, min(20, int(self.speciation_population_per_species))),
            speciation_mutation_intensity=max(0.02, min(1.0, float(self.speciation_mutation_intensity))),
            speciation_minimum_gain=max(0.0, min(20.0, float(self.speciation_minimum_gain))),
            automatic_genetic_exchange=bool(self.automatic_genetic_exchange),
            genetic_exchange_interval_seconds=max(3600, min(30 * 86400, int(self.genetic_exchange_interval_seconds))),
            genetic_exchange_population_per_species=max(2, min(24, int(self.genetic_exchange_population_per_species))),
            genetic_exchange_transfer_rate=max(0.05, min(0.95, float(self.genetic_exchange_transfer_rate))),
            genetic_exchange_minimum_gain=max(0.0, min(20.0, float(self.genetic_exchange_minimum_gain))),
            genetic_exchange_recombination_jitter=max(0.0, min(0.25, float(self.genetic_exchange_recombination_jitter))),
            automatic_adaptive_speciation=bool(self.automatic_adaptive_speciation),
            adaptive_speciation_interval_seconds=max(3600, min(60 * 86400, int(self.adaptive_speciation_interval_seconds))),
            adaptive_speciation_maximum_niches=max(1, min(12, int(self.adaptive_speciation_maximum_niches))),
            adaptive_speciation_population_per_niche=max(2, min(24, int(self.adaptive_speciation_population_per_niche))),
            adaptive_speciation_mutation_intensity=max(0.0, min(0.35, float(self.adaptive_speciation_mutation_intensity))),
            adaptive_speciation_minimum_gain=max(-20.0, min(20.0, float(self.adaptive_speciation_minimum_gain))),
            automatic_ecological_selection=bool(self.automatic_ecological_selection),
            ecological_selection_interval_seconds=max(1800, min(30 * 86400, int(self.ecological_selection_interval_seconds))),
            ecological_maximum_active_emergent=max(1, min(64, int(self.ecological_maximum_active_emergent))),
            ecological_dormancy_threshold=max(0.05, min(0.85, float(self.ecological_dormancy_threshold))),
            ecological_extinction_threshold=max(0.0, min(max(0.05, min(0.85, float(self.ecological_dormancy_threshold))), float(self.ecological_extinction_threshold))),
            ecological_revival_threshold=max(max(0.05, min(0.85, float(self.ecological_dormancy_threshold))), min(0.95, float(self.ecological_revival_threshold))),
            ecological_minimum_evidence=max(1, min(50, int(self.ecological_minimum_evidence))),
            automatic_metabolic_autonomy=bool(self.automatic_metabolic_autonomy),
            metabolic_daily_budget_seconds=max(60, min(86400, int(self.metabolic_daily_budget_seconds))),
            metabolic_history_half_life_hours=max(6, min(720, int(self.metabolic_history_half_life_hours))),
            metabolic_minimum_observations=max(1, min(100, int(self.metabolic_minimum_observations))),
            automatic_homeostasis=bool(self.automatic_homeostasis),
            homeostasis_history_hours=max(6, min(720, int(self.homeostasis_history_hours))),
            homeostasis_minimum_observations=max(1, min(500, int(self.homeostasis_minimum_observations))),
            homeostasis_target_min_budget_ratio=max(0.01, min(0.70, float(self.homeostasis_target_min_budget_ratio))),
            homeostasis_target_max_budget_ratio=max(
                max(0.01, min(0.70, float(self.homeostasis_target_min_budget_ratio))) + 0.05,
                min(1.50, float(self.homeostasis_target_max_budget_ratio)),
            ),
            homeostasis_transition_streak=max(1, min(10, int(self.homeostasis_transition_streak))),
            automatic_meta_fitness=bool(self.automatic_meta_fitness),
            meta_fitness_interval_seconds=max(1800, min(30 * 86400, int(self.meta_fitness_interval_seconds))),
            meta_fitness_history_hours=max(12, min(2160, int(self.meta_fitness_history_hours))),
            meta_fitness_minimum_observations=max(2, min(1000, int(self.meta_fitness_minimum_observations))),
            meta_fitness_learning_rate=max(0.01, min(0.60, float(self.meta_fitness_learning_rate))),
            meta_fitness_minimum_shift=max(0.0, min(0.20, float(self.meta_fitness_minimum_shift))),
            automatic_predictive_evolution=bool(self.automatic_predictive_evolution),
            predictive_refresh_interval_seconds=max(600, min(7 * 86400, int(self.predictive_refresh_interval_seconds))),
            predictive_history_hours=max(12, min(2160, int(self.predictive_history_hours))),
            predictive_minimum_observations=max(1, min(1000, int(self.predictive_minimum_observations))),
            predictive_exploration_weight=max(0.0, min(1.0, float(self.predictive_exploration_weight))),
            predictive_calibration_window=max(5, min(500, int(self.predictive_calibration_window))),
            automatic_causal_evolution=bool(self.automatic_causal_evolution),
            causal_refresh_interval_seconds=max(900, min(14 * 86400, int(self.causal_refresh_interval_seconds))),
            causal_history_hours=max(24, min(4320, int(self.causal_history_hours))),
            causal_minimum_trials=max(2, min(1000, int(self.causal_minimum_trials))),
            causal_maximum_adjustment=max(0.0, min(0.40, float(self.causal_maximum_adjustment))),
        )


class ResourceIntelligenceAutopilot:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.config_path = self.base / "resource_autopilot_config.json"
        self.state_path = self.base / "resource_autopilot_state.json"
        self.lock_path = self.base / "resource_autopilot_worker.lock.json"
        self.stop_path = self.base / "resource_autopilot_stop.request"
        self.log_path = self.base / "resource_autopilot.log"
        self._ensure_config()

    def _ensure_config(self) -> None:
        if self.config_path.is_file():
            return
        _atomic_json(self.config_path, asdict(AutopilotConfig()))

    def config(self) -> AutopilotConfig:
        # Every automatic_* field (and a handful of numeric ones normalized()
        # still computes even while its automatic_* gate is off) defaults to
        # an unresolved policy id; a fresh install with no override file must
        # still get a real AutopilotConfig. Unresolved always means off/most
        # conservative here; a real settings file's values still win per key.
        safe_when_unresolved = {
            "enabled": False, "automatic_resource_cycle": False, "automatic_failure_research": False,
            "failure_research_interval_seconds": 86400, "maximum_failure_cases_per_research": 1,
            "automatic_decision_engine": False, "automatic_evolution": False,
            "automatic_structural_evolution": False, "automatic_module_forge": False,
            "automatic_speciation": False, "automatic_genetic_exchange": False,
            "automatic_adaptive_speciation": False, "automatic_ecological_selection": False,
            "ecological_dormancy_threshold": 0.5, "ecological_extinction_threshold": 0.1,
            "ecological_revival_threshold": 0.9, "automatic_metabolic_autonomy": False,
            "metabolic_daily_budget_seconds": 60, "automatic_homeostasis": False,
            "homeostasis_target_min_budget_ratio": 0.01, "homeostasis_target_max_budget_ratio": 0.06,
            "automatic_meta_fitness": False, "automatic_predictive_evolution": False,
            "automatic_causal_evolution": False,
        }
        raw = _read_json(self.config_path)
        defaults = asdict(AutopilotConfig())
        defaults.update(safe_when_unresolved)
        defaults.update({key: value for key, value in raw.items() if key in defaults})
        try:
            return AutopilotConfig(**defaults).normalized()
        except (TypeError, ValueError):
            return AutopilotConfig(**{**defaults, **safe_when_unresolved}).normalized()

    def save_config(self, **values: Any) -> dict[str, Any]:
        current = asdict(self.config())
        for key, value in values.items():
            if key in current:
                current[key] = value
        selected = AutopilotConfig(**current).normalized()
        _atomic_json(self.config_path, asdict(selected))
        return asdict(selected)

    def _lock_owner(self) -> int:
        raw = _read_json(self.lock_path)
        try:
            return int(raw.get("pid") or 0)
        except Exception:
            return 0

    def _acquire_worker_lock(self) -> bool:
        pid = self._lock_owner()
        if pid and _pid_alive(pid):
            return pid == os.getpid()
        try:
            self.lock_path.unlink(missing_ok=True)
        except OSError:
            return False
        try:
            descriptor = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump({"pid": os.getpid(), "created_at": utc_now()}, stream)
        return True

    def _release_worker_lock(self) -> None:
        if self._lock_owner() == os.getpid():
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _write_state(self, **updates: Any) -> dict[str, Any]:
        state = _read_json(self.state_path)
        state.update(updates)
        state["version"] = VERSION
        state["updated_at"] = utc_now()
        _atomic_json(self.state_path, state)
        return state

    def local_summary(self) -> dict[str, Any]:
        from novelfinder.services.resource_failure_learning import ResourceFailureLearning
        from novelfinder.services.human_intervention_gateway import HumanInterventionGateway

        learning = ResourceFailureLearning(self.root).summary()
        pending_decisions = HumanInterventionGateway(self.root).pending()
        try:
            from novelfinder.services.resource_decision_engine import ResourceDecisionEngine
            decision_engine = ResourceDecisionEngine(self.root).summary(limit=20)
        except Exception as exc:
            decision_engine = {"state": "unavailable", "error_type": type(exc).__name__, "preferred": [], "top": []}
        try:
            from novelfinder.services.resource_evolution_chamber import ResourceEvolutionChamber
            evolution = ResourceEvolutionChamber(self.root).summary(limit=20)
        except Exception as exc:
            evolution = {"state": "unavailable", "error_type": type(exc).__name__, "generation": 0, "lineage": []}
        try:
            from novelfinder.services.resource_structural_evolution import ResourceStructuralEvolutionChamber
            structural_evolution = ResourceStructuralEvolutionChamber(self.root).summary(limit=20)
        except Exception as exc:
            structural_evolution = {"state": "unavailable", "error_type": type(exc).__name__, "generation": 0, "lineage": []}
        try:
            from novelfinder.services.resource_module_forge import ResourceModuleForge
            module_forge = ResourceModuleForge(self.root).summary(limit=20)
        except Exception as exc:
            module_forge = {"state": "unavailable", "error_type": type(exc).__name__, "generation": 0, "lineage": []}
        try:
            from novelfinder.services.resource_speciation_ecosystem import ResourceSpeciationEcosystem
            speciation = ResourceSpeciationEcosystem(self.root).summary(limit=30)
        except Exception as exc:
            speciation = {"state": "unavailable", "error_type": type(exc).__name__, "species": [], "lineage": []}
        try:
            from novelfinder.services.resource_species_council import ResourceSpeciesCouncil
            species_council = ResourceSpeciesCouncil(self.root).summary(limit=30)
        except Exception as exc:
            species_council = {"state": "unavailable", "error_type": type(exc).__name__, "reputations": [], "alliances": []}
        try:
            from novelfinder.services.resource_genetic_exchange import ResourceGeneticExchange
            genetic_exchange = ResourceGeneticExchange(self.root).summary(limit=30)
        except Exception as exc:
            genetic_exchange = {"state": "unavailable", "error_type": type(exc).__name__, "active_transfers": [], "lineage": []}
        try:
            from novelfinder.services.resource_adaptive_speciation import ResourceAdaptiveSpeciation
            adaptive_speciation = ResourceAdaptiveSpeciation(self.root).summary(limit=40)
        except Exception as exc:
            adaptive_speciation = {"state": "unavailable", "error_type": type(exc).__name__, "active_species": [], "lineage": []}
        try:
            from novelfinder.services.resource_ecological_selection import ResourceEcologicalSelection
            ecological_selection = ResourceEcologicalSelection(self.root).summary(limit=60)
        except Exception as exc:
            ecological_selection = {"state": "unavailable", "error_type": type(exc).__name__, "species": [], "transitions": []}
        try:
            from novelfinder.services.resource_metabolic_autonomy import ResourceMetabolicAutonomy
            metabolic_autonomy = ResourceMetabolicAutonomy(self.root).summary(limit=60)
        except Exception as exc:
            metabolic_autonomy = {"state": "unavailable", "error_type": type(exc).__name__, "lanes": [], "events": []}
        try:
            from novelfinder.services.resource_homeostasis import ResourceHomeostasis
            homeostasis = ResourceHomeostasis(self.root).summary(limit=60)
        except Exception as exc:
            homeostasis = {"state": "unavailable", "error_type": type(exc).__name__, "regime": "neutral", "lanes": [], "events": []}
        try:
            from novelfinder.services.resource_meta_fitness import ResourceMetaFitness
            meta_fitness = ResourceMetaFitness(self.root).summary(limit=60)
        except Exception as exc:
            meta_fitness = {"state": "unavailable", "error_type": type(exc).__name__, "generation": 0, "weights": {}, "metrics": [], "events": []}
        try:
            from novelfinder.services.resource_predictive_evolution import ResourcePredictiveEvolution
            predictive_evolution = ResourcePredictiveEvolution(self.root).summary(limit=60)
        except Exception as exc:
            predictive_evolution = {"state": "unavailable", "error_type": type(exc).__name__, "lanes": [], "forecast_count": 0, "outcome_count": 0}
        try:
            from novelfinder.services.resource_causal_evolution import ResourceCausalEvolution
            causal_evolution = ResourceCausalEvolution(self.root).summary(limit=60)
        except Exception as exc:
            causal_evolution = {"state": "unavailable", "error_type": type(exc).__name__, "lanes": [], "trial_count": 0, "outcome_count": 0}
        return {
            "learning": learning,
            "pending_decisions": len(pending_decisions),
            "pending_decision_items": pending_decisions[:20],
            "decision_engine": decision_engine,
            "evolution": evolution,
            "structural_evolution": structural_evolution,
            "module_forge": module_forge,
            "speciation": speciation,
            "species_council": species_council,
            "genetic_exchange": genetic_exchange,
            "adaptive_speciation": adaptive_speciation,
            "ecological_selection": ecological_selection,
            "metabolic_autonomy": metabolic_autonomy,
            "homeostasis": homeostasis,
            "meta_fitness": meta_fitness,
            "predictive_evolution": predictive_evolution,
            "causal_evolution": causal_evolution,
        }

    def run_cycle(self, *, force_resource_cycle: bool = False) -> dict[str, Any]:
        config = self.config()
        started = time.time()
        if not config.enabled:
            return self._write_state(
                worker_pid=os.getpid(),
                running=True,
                enabled=False,
                last_cycle_state="disabled",
                last_cycle_started_at=utc_now(),
                last_cycle_finished_at=utc_now(),
            )

        from novelfinder.services.autonomous_resource_installer import AutonomousResourceInstaller
        from novelfinder.services.resource_failure_learning import ResourceFailureLearning

        installer_result: dict[str, Any] = {"state": "disabled_by_config", "network": False}
        research_result: dict[str, Any] = {'cases': 0, 'network': False, 'state': 'idle'}
        decision_before: dict[str, Any] = {"state": "disabled_by_config", "preferred": []}
        decision_after: dict[str, Any] = {"state": "disabled_by_config", "preferred": []}
        evolution_result: dict[str, Any] = {"state": "not_due", "promoted": False}
        structural_result: dict[str, Any] = {"state": "not_due", "promoted": False}
        module_forge_result: dict[str, Any] = {"state": "not_due", "promoted": False}
        speciation_result: dict[str, Any] = {"state": "not_due", "promoted": False, "promoted_species": 0}
        genetic_exchange_result: dict[str, Any] = {"state": "not_due", "promoted": False, "promoted_receivers": 0}
        adaptive_speciation_result: dict[str, Any] = {"state": "not_due", "promoted": False, "new_or_evolved_species": 0}
        ecological_selection_result: dict[str, Any] = {"state": "not_due", "active_count": 0, "dormant_count": 0, "extinct_count": 0}
        network_used = False
        active_genome: dict[str, Any] | None = None
        active_strategy: dict[str, Any] | None = None
        chamber = None
        structural_chamber = None
        speciation_ecosystem = None
        metabolic = None
        homeostasis = None
        meta_fitness = None
        predictive = None
        causal = None
        metabolic_plan: dict[str, Any] = {"state": "disabled_by_config", "lanes": []}
        homeostasis_plan: dict[str, Any] = {"state": "disabled_by_config", "regime": "neutral", "lanes": []}
        meta_fitness_plan: dict[str, Any] = {"state": "disabled_by_config", "generation": 0, "weights": {}}
        predictive_plan: dict[str, Any] = {"state": "disabled_by_config", "lanes": [], "forecast_count": 0, "outcome_count": 0}
        causal_plan: dict[str, Any] = {"state": "disabled_by_config", "lanes": [], "trial_count": 0, "outcome_count": 0}
        autonomous_code_result: dict[str, Any] = {"state": "not_due", "network_used": False, "code_modified": False}
        state_at_cycle_start = _read_json(self.state_path)
        last_meta_fitness_epoch = float(state_at_cycle_start.get("last_meta_fitness_epoch") or 0.0)
        last_predictive_evolution_epoch = float(state_at_cycle_start.get("last_predictive_evolution_epoch") or 0.0)
        last_causal_evolution_epoch = float(state_at_cycle_start.get("last_causal_evolution_epoch") or 0.0)
        if config.automatic_metabolic_autonomy:
            try:
                from novelfinder.services.resource_metabolic_autonomy import ResourceMetabolicAutonomy
                metabolic = ResourceMetabolicAutonomy(self.root)
                metabolic_plan = metabolic.refresh(
                    daily_budget_seconds=config.metabolic_daily_budget_seconds,
                    half_life_hours=config.metabolic_history_half_life_hours,
                    minimum_observations=config.metabolic_minimum_observations,
                )
            except Exception as exc:
                metabolic_plan = {"state": "unavailable", "error_type": type(exc).__name__, "error": str(exc)[:1200], "lanes": []}
                metabolic = None

        if config.automatic_homeostasis:
            try:
                from novelfinder.services.resource_homeostasis import ResourceHomeostasis
                homeostasis = ResourceHomeostasis(self.root)
                homeostasis_plan = homeostasis.refresh(
                    daily_budget_seconds=config.metabolic_daily_budget_seconds,
                    history_hours=config.homeostasis_history_hours,
                    minimum_observations=config.homeostasis_minimum_observations,
                    target_min_budget_ratio=config.homeostasis_target_min_budget_ratio,
                    target_max_budget_ratio=config.homeostasis_target_max_budget_ratio,
                    transition_streak=config.homeostasis_transition_streak,
                )
            except Exception as exc:
                homeostasis_plan = {"state": "unavailable", "error_type": type(exc).__name__, "error": str(exc)[:1200], "regime": "neutral", "lanes": []}
                homeostasis = None

        if config.automatic_meta_fitness:
            try:
                from novelfinder.services.resource_meta_fitness import ResourceMetaFitness
                meta_fitness = ResourceMetaFitness(self.root)
                due_meta_fitness = (time.time() - last_meta_fitness_epoch) >= config.meta_fitness_interval_seconds
                if due_meta_fitness:
                    meta_fitness_plan = meta_fitness.refresh(
                        history_hours=config.meta_fitness_history_hours,
                        minimum_observations=config.meta_fitness_minimum_observations,
                        learning_rate=config.meta_fitness_learning_rate,
                        minimum_shift=config.meta_fitness_minimum_shift,
                    )
                    last_meta_fitness_epoch = time.time()
                else:
                    meta_fitness_plan = meta_fitness.summary(limit=60)
                    meta_fitness_plan["state"] = "not_due"
            except Exception as exc:
                meta_fitness_plan = {"state": "unavailable", "error_type": type(exc).__name__, "error": str(exc)[:1200], "generation": 0, "weights": {}}
                meta_fitness = None

        if config.automatic_predictive_evolution:
            try:
                from novelfinder.services.resource_predictive_evolution import ResourcePredictiveEvolution
                predictive = ResourcePredictiveEvolution(self.root)
                due_predictive = (time.time() - last_predictive_evolution_epoch) >= config.predictive_refresh_interval_seconds
                if due_predictive:
                    predictive_plan = predictive.refresh(
                        history_hours=config.predictive_history_hours,
                        minimum_observations=config.predictive_minimum_observations,
                        exploration_weight=config.predictive_exploration_weight,
                        calibration_window=config.predictive_calibration_window,
                    )
                    last_predictive_evolution_epoch = time.time()
                else:
                    predictive_plan = predictive.summary(limit=60)
                    predictive_plan["state"] = "not_due"
            except Exception as exc:
                predictive_plan = {"state": "unavailable", "error_type": type(exc).__name__, "error": str(exc)[:1200], "lanes": []}
                predictive = None

        if config.automatic_causal_evolution:
            try:
                from novelfinder.services.resource_causal_evolution import ResourceCausalEvolution
                causal = ResourceCausalEvolution(self.root)
                due_causal = (time.time() - last_causal_evolution_epoch) >= config.causal_refresh_interval_seconds
                if due_causal:
                    causal_plan = causal.refresh(
                        history_hours=config.causal_history_hours,
                        minimum_trials=config.causal_minimum_trials,
                        maximum_adjustment=config.causal_maximum_adjustment,
                    )
                    last_causal_evolution_epoch = time.time()
                else:
                    causal_plan = causal.summary(limit=60)
                    causal_plan["state"] = "not_due"
            except Exception as exc:
                causal_plan = {"state": "unavailable", "error_type": type(exc).__name__, "error": str(exc)[:1200], "lanes": []}
                causal = None

        def _interval(lane: str, base: int) -> int:
            value = metabolic.interval_for(lane, base) if metabolic is not None else int(base)
            value = homeostasis.interval_for(lane, value) if homeostasis is not None else int(value)
            value = predictive.interval_for(lane, value) if predictive is not None else int(value)
            return causal.interval_for(lane, value) if causal is not None else int(value)

        def _population(lane: str, base: int) -> int:
            value = metabolic.population_for(lane, base) if metabolic is not None else int(base)
            value = homeostasis.population_for(lane, value) if homeostasis is not None else int(value)
            value = predictive.population_for(lane, value) if predictive is not None else int(value)
            return causal.population_for(lane, value) if causal is not None else int(value)

        def _intensity(lane: str, base: float) -> float:
            value = metabolic.intensity_for(lane, base) if metabolic is not None else float(base)
            value = homeostasis.intensity_for(lane, value) if homeostasis is not None else float(value)
            value = predictive.intensity_for(lane, value) if predictive is not None else float(value)
            return causal.intensity_for(lane, value) if causal is not None else float(value)

        def _minimum_gain(lane: str, base: float) -> float:
            if meta_fitness is None:
                return float(base)
            try:
                return float(meta_fitness.minimum_gain_for(lane, base))
            except Exception:
                return float(base)

        def _budget_allows(lane: str) -> bool:
            if metabolic is None:
                return True
            try:
                return bool(metabolic.should_run(
                    lane,
                    daily_budget_seconds=config.metabolic_daily_budget_seconds,
                    half_life_hours=config.metabolic_history_half_life_hours,
                    minimum_observations=config.metabolic_minimum_observations,
                ).get("allowed"))
            except Exception:
                return True

        def _run_lane(lane: str, function, /, *args, **kwargs):
            started_lane = time.time()
            success = False
            result_lane: Any = None
            forecast: dict[str, Any] | None = None
            causal_trial: dict[str, Any] | None = None
            if predictive is not None:
                try:
                    forecast = predictive.prepare_forecast(lane)
                except Exception:
                    forecast = None
            if causal is not None:
                try:
                    causal_trial = causal.prepare_trial(lane, forecast=forecast)
                except Exception:
                    causal_trial = None
            try:
                result_lane = function(*args, **kwargs)
                success = not (isinstance(result_lane, dict) and str(result_lane.get("state") or "").casefold() in {"failed", "error", "unavailable"})
                return result_lane
            finally:
                promoted = bool(isinstance(result_lane, dict) and result_lane.get("promoted"))
                gain = 0.0
                if isinstance(result_lane, dict):
                    for key in ("gain", "fitness_gain", "best_gain", "improvement"):
                        try:
                            if result_lane.get(key) is not None:
                                gain = float(result_lane.get(key) or 0.0)
                                break
                        except Exception:
                            pass
                wall_seconds = max(0.0, time.time() - started_lane)
                if metabolic is not None:
                    try:
                        metabolic.observe(
                            lane,
                            wall_seconds=max(0.0, time.time() - started_lane),
                            success=success,
                            promoted=promoted,
                            gain=gain,
                        )
                    except Exception:
                        pass
                if predictive is not None and forecast is not None:
                    try:
                        predictive.observe_outcome(
                            int(forecast.get("forecast_id") or 0),
                            success=success,
                            promoted=promoted,
                            gain=gain,
                            wall_seconds=wall_seconds,
                        )
                    except Exception:
                        pass
                if causal is not None and causal_trial is not None:
                    try:
                        causal.observe_trial(
                            int(causal_trial.get("trial_id") or 0),
                            success=success,
                            promoted=promoted,
                            gain=gain,
                            wall_seconds=wall_seconds,
                        )
                    except Exception:
                        pass

        try:
            from novelfinder.services.resource_evolution_chamber import ResourceEvolutionChamber
            chamber = ResourceEvolutionChamber(self.root)
            active_genome = chamber.active_genome()
        except Exception as exc:
            evolution_result = {
                "state": "unavailable",
                "error_type": type(exc).__name__,
                "error": str(exc)[:1200],
                "promoted": False,
            }
        try:
            from novelfinder.services.resource_structural_evolution import ResourceStructuralEvolutionChamber
            structural_chamber = ResourceStructuralEvolutionChamber(self.root)
            active_strategy = structural_chamber.active_strategy()
        except Exception as exc:
            structural_result = {
                "state": "unavailable",
                "error_type": type(exc).__name__,
                "error": str(exc)[:1200],
                "promoted": False,
            }
        try:
            from novelfinder.services.resource_speciation_ecosystem import ResourceSpeciationEcosystem
            speciation_ecosystem = ResourceSpeciationEcosystem(self.root)
        except Exception as exc:
            speciation_result = {
                "state": "unavailable",
                "error_type": type(exc).__name__,
                "error": str(exc)[:1200],
                "promoted": False,
                "promoted_species": 0,
            }

        if config.automatic_decision_engine:
            try:
                from novelfinder.services.resource_decision_engine import ResourceDecisionEngine
                decision_before = ResourceDecisionEngine(self.root).refresh(
                    maximum=100,
                    failure_half_life_hours=config.decision_failure_half_life_hours,
                    exploration_weight=config.decision_exploration_weight,
                    apply_scores=config.apply_decision_scores,
                    genome=active_genome,
                    strategy=active_strategy,
                )
            except Exception as exc:
                decision_before = {
                    "state": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1200],
                    "preferred": [],
                }

        if config.automatic_resource_cycle:
            try:
                installer_result = AutonomousResourceInstaller(self.root).scheduled_run(
                    force=bool(force_resource_cycle)
                )
                network_used = policy_dynamic_value('dyn_7eea3235d7c73846d2479458', network_used or bool(installer_result.get("network")))
            except Exception as exc:
                installer_result = {
                    "state": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1200],
                    "network": False,
                }

        learner = ResourceFailureLearning(self.root)
        state_before = _read_json(self.state_path)
        last_research_epoch = policy_dynamic_value('dyn_8f4e2a8f927e83e03765bd1c', float(state_before.get("last_failure_research_epoch") or 0.0))
        due_research = (
            policy_dynamic_value('dyn_e709c44988431bf448868e06', config.automatic_failure_research
            and learner.pending_research_count() > 0
            and (time.time() - last_research_epoch) >= config.failure_research_interval_seconds)
        )
        installer_learning = installer_result.get("failure_learning")
        installer_already_researched = policy_dynamic_value('dyn_a342ce3c4f6ad98d03d5eaa0', bool(
            isinstance(installer_learning, dict)
            and int(installer_learning.get("cases") or 0) > 0
        ))
        if due_research and not installer_already_researched:
            try:
                research_result = policy_dynamic_value('dyn_e862c78b88398f55a0f5d29f', learner.research_pending(
                    maximum=config.maximum_failure_cases_per_research
                ))
                network_used = policy_dynamic_value('dyn_c408679ad1340d487465767c', network_used or bool(research_result.get("network")))
                last_research_epoch = policy_dynamic_value('dyn_f3e5b656546640ba0c74efeb', time.time())
            except Exception as exc:
                research_result = policy_dynamic_value('dyn_be83188035f16ed2b803699a', {
                    "state": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1200],
                    "network": False,
                })
        elif installer_already_researched:
            research_result = policy_dynamic_value('dyn_c0d83d34443e9d6a1c5a66f2', dict(installer_learning))
            last_research_epoch = policy_dynamic_value('dyn_82d78b2509a8b28600bd874f', time.time())

        if config.automatic_decision_engine:
            try:
                from novelfinder.services.resource_decision_engine import ResourceDecisionEngine
                decision_after = ResourceDecisionEngine(self.root).refresh(
                    maximum=100,
                    failure_half_life_hours=config.decision_failure_half_life_hours,
                    exploration_weight=config.decision_exploration_weight,
                    apply_scores=config.apply_decision_scores,
                    genome=active_genome,
                    strategy=active_strategy,
                )
            except Exception as exc:
                decision_after = {
                    "state": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1200],
                    "preferred": [],
                }

        state_before_evolution = _read_json(self.state_path)
        last_evolution_epoch = float(state_before_evolution.get("last_evolution_epoch") or 0.0)
        due_evolution = bool(
            config.automatic_evolution
            and chamber is not None
            and (time.time() - last_evolution_epoch) >= _interval("policy_evolution", config.evolution_interval_seconds)
            and _budget_allows("policy_evolution")
        )
        if due_evolution and chamber is not None:
            try:
                evolution_result = _run_lane(
                    "policy_evolution",
                    chamber.evolve,
                    population=_population("policy_evolution", config.evolution_population),
                    mutation_intensity=_intensity("policy_evolution", config.evolution_mutation_intensity),
                    minimum_gain=_minimum_gain("policy_evolution", config.evolution_minimum_gain),
                    strategy=active_strategy,
                )
                last_evolution_epoch = time.time()
                if evolution_result.get("promoted") and config.automatic_decision_engine:
                    active_genome = chamber.active_genome()
                    from novelfinder.services.resource_decision_engine import ResourceDecisionEngine
                    decision_after = ResourceDecisionEngine(self.root).refresh(
                        maximum=100,
                        failure_half_life_hours=config.decision_failure_half_life_hours,
                        exploration_weight=config.decision_exploration_weight,
                        apply_scores=config.apply_decision_scores,
                        genome=active_genome,
                    )
            except Exception as exc:
                evolution_result = {
                    "state": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1200],
                    "promoted": False,
                }

        state_before_structural = _read_json(self.state_path)
        last_structural_epoch = float(state_before_structural.get("last_structural_evolution_epoch") or 0.0)
        due_structural = bool(
            config.automatic_structural_evolution
            and structural_chamber is not None
            and (time.time() - last_structural_epoch) >= _interval("structural_evolution", config.structural_evolution_interval_seconds)
            and _budget_allows("structural_evolution")
        )
        if due_structural and structural_chamber is not None:
            try:
                structural_result = _run_lane(
                    "structural_evolution",
                    structural_chamber.evolve,
                    population=_population("structural_evolution", config.structural_evolution_population),
                    mutation_intensity=_intensity("structural_evolution", config.structural_evolution_mutation_intensity),
                    minimum_gain=_minimum_gain("structural_evolution", config.structural_evolution_minimum_gain),
                )
                last_structural_epoch = time.time()
                if structural_result.get("promoted"):
                    active_strategy = structural_chamber.active_strategy()
                    if config.automatic_decision_engine:
                        from novelfinder.services.resource_decision_engine import ResourceDecisionEngine
                        decision_after = ResourceDecisionEngine(self.root).refresh(
                            maximum=100,
                            failure_half_life_hours=config.decision_failure_half_life_hours,
                            exploration_weight=config.decision_exploration_weight,
                            apply_scores=config.apply_decision_scores,
                            genome=active_genome,
                            strategy=active_strategy,
                        )
            except Exception as exc:
                structural_result = {
                    "state": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1200],
                    "promoted": False,
                }

        state_before_forge = _read_json(self.state_path)
        last_module_forge_epoch = float(state_before_forge.get("last_module_forge_epoch") or 0.0)
        due_module_forge = bool(
            config.automatic_module_forge
            and (time.time() - last_module_forge_epoch) >= _interval("module_forge", config.module_forge_interval_seconds)
            and _budget_allows("module_forge")
        )
        if due_module_forge:
            try:
                from novelfinder.services.resource_module_forge import ResourceModuleForge
                forge = ResourceModuleForge(self.root)
                module_forge_result = _run_lane(
                    "module_forge",
                    forge.evolve,
                    population=_population("module_forge", config.module_forge_population),
                    mutation_intensity=_intensity("module_forge", config.module_forge_mutation_intensity),
                    minimum_gain=_minimum_gain("module_forge", config.module_forge_minimum_gain),
                )
                last_module_forge_epoch = time.time()
                if module_forge_result.get("promoted") and config.automatic_decision_engine:
                    from novelfinder.services.resource_decision_engine import ResourceDecisionEngine
                    decision_after = ResourceDecisionEngine(self.root).refresh(
                        maximum=100,
                        failure_half_life_hours=config.decision_failure_half_life_hours,
                        exploration_weight=config.decision_exploration_weight,
                        apply_scores=config.apply_decision_scores,
                        genome=active_genome,
                        strategy=active_strategy,
                    )
            except Exception as exc:
                module_forge_result = {
                    "state": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1200],
                    "promoted": False,
                }
        else:
            last_module_forge_epoch = float(state_before_forge.get("last_module_forge_epoch") or 0.0)

        state_before_speciation = _read_json(self.state_path)
        last_speciation_epoch = float(state_before_speciation.get("last_speciation_epoch") or 0.0)
        due_speciation = bool(
            config.automatic_speciation
            and speciation_ecosystem is not None
            and (time.time() - last_speciation_epoch) >= _interval("speciation", config.speciation_interval_seconds)
            and _budget_allows("speciation")
        )
        if due_speciation and speciation_ecosystem is not None:
            try:
                speciation_result = _run_lane(
                    "speciation",
                    speciation_ecosystem.evolve,
                    population_per_species=_population("speciation", config.speciation_population_per_species),
                    mutation_intensity=_intensity("speciation", config.speciation_mutation_intensity),
                    minimum_gain=_minimum_gain("speciation", config.speciation_minimum_gain),
                )
                last_speciation_epoch = time.time()
                if speciation_result.get("promoted") and config.automatic_decision_engine:
                    from novelfinder.services.resource_decision_engine import ResourceDecisionEngine
                    decision_after = ResourceDecisionEngine(self.root).refresh(
                        maximum=100,
                        failure_half_life_hours=config.decision_failure_half_life_hours,
                        exploration_weight=config.decision_exploration_weight,
                        apply_scores=config.apply_decision_scores,
                        genome=active_genome,
                        strategy=active_strategy,
                    )
            except Exception as exc:
                speciation_result = {
                    "state": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1200],
                    "promoted": False,
                    "promoted_species": 0,
                }
        else:
            last_speciation_epoch = float(state_before_speciation.get("last_speciation_epoch") or 0.0)

        state_before_exchange = _read_json(self.state_path)
        last_genetic_exchange_epoch = float(state_before_exchange.get("last_genetic_exchange_epoch") or 0.0)
        due_exchange = bool(
            config.automatic_genetic_exchange
            and config.automatic_speciation
            and (time.time() - last_genetic_exchange_epoch) >= _interval("genetic_exchange", config.genetic_exchange_interval_seconds)
            and _budget_allows("genetic_exchange")
        )
        if due_exchange:
            try:
                from novelfinder.services.resource_genetic_exchange import ResourceGeneticExchange
                exchange = ResourceGeneticExchange(self.root)
                genetic_exchange_result = _run_lane(
                    "genetic_exchange",
                    exchange.evolve,
                    population_per_species=_population("genetic_exchange", config.genetic_exchange_population_per_species),
                    transfer_rate=config.genetic_exchange_transfer_rate,
                    minimum_gain=_minimum_gain("genetic_exchange", config.genetic_exchange_minimum_gain),
                    recombination_jitter=config.genetic_exchange_recombination_jitter,
                )
                last_genetic_exchange_epoch = time.time()
                if genetic_exchange_result.get("promoted") and config.automatic_decision_engine:
                    from novelfinder.services.resource_decision_engine import ResourceDecisionEngine
                    decision_after = ResourceDecisionEngine(self.root).refresh(
                        maximum=100,
                        failure_half_life_hours=config.decision_failure_half_life_hours,
                        exploration_weight=config.decision_exploration_weight,
                        apply_scores=config.apply_decision_scores,
                        genome=active_genome,
                        strategy=active_strategy,
                    )
            except Exception as exc:
                genetic_exchange_result = {
                    "state": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1200],
                    "promoted": False,
                    "promoted_receivers": 0,
                }
        else:
            last_genetic_exchange_epoch = float(state_before_exchange.get("last_genetic_exchange_epoch") or 0.0)

        state_before_adaptive_speciation = _read_json(self.state_path)
        last_adaptive_speciation_epoch = float(state_before_adaptive_speciation.get("last_adaptive_speciation_epoch") or 0.0)
        due_adaptive_speciation = bool(
            config.automatic_adaptive_speciation
            and config.automatic_speciation
            and (time.time() - last_adaptive_speciation_epoch) >= _interval("adaptive_speciation", config.adaptive_speciation_interval_seconds)
            and _budget_allows("adaptive_speciation")
        )
        if due_adaptive_speciation:
            try:
                from novelfinder.services.resource_adaptive_speciation import ResourceAdaptiveSpeciation
                adaptive = ResourceAdaptiveSpeciation(self.root)
                adaptive_speciation_result = _run_lane(
                    "adaptive_speciation",
                    adaptive.evolve,
                    maximum_niches=max(1, _population("adaptive_speciation", config.adaptive_speciation_maximum_niches)),
                    population_per_niche=_population("adaptive_speciation", config.adaptive_speciation_population_per_niche),
                    mutation_intensity=_intensity("adaptive_speciation", config.adaptive_speciation_mutation_intensity),
                    minimum_gain=_minimum_gain("adaptive_speciation", config.adaptive_speciation_minimum_gain),
                )
                last_adaptive_speciation_epoch = time.time()
                if adaptive_speciation_result.get("promoted") and config.automatic_decision_engine:
                    from novelfinder.services.resource_decision_engine import ResourceDecisionEngine
                    decision_after = ResourceDecisionEngine(self.root).refresh(
                        maximum=100,
                        failure_half_life_hours=config.decision_failure_half_life_hours,
                        exploration_weight=config.decision_exploration_weight,
                        apply_scores=config.apply_decision_scores,
                        genome=active_genome,
                        strategy=active_strategy,
                    )
            except Exception as exc:
                adaptive_speciation_result = {
                    "state": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1200],
                    "promoted": False,
                    "new_or_evolved_species": 0,
                }
        else:
            last_adaptive_speciation_epoch = float(state_before_adaptive_speciation.get("last_adaptive_speciation_epoch") or 0.0)

        state_before_ecology = _read_json(self.state_path)
        last_ecological_selection_epoch = float(state_before_ecology.get("last_ecological_selection_epoch") or 0.0)
        due_ecology = bool(
            config.automatic_ecological_selection
            and config.automatic_speciation
            and _budget_allows("ecological_selection")
            and (
                adaptive_speciation_result.get("promoted")
                or (time.time() - last_ecological_selection_epoch) >= _interval("ecological_selection", config.ecological_selection_interval_seconds)
            )
        )
        if due_ecology:
            try:
                from novelfinder.services.resource_ecological_selection import ResourceEcologicalSelection
                ecological_selection_result = _run_lane(
                    "ecological_selection",
                    ResourceEcologicalSelection(self.root).refresh,
                    maximum_active_emergent=config.ecological_maximum_active_emergent,
                    dormancy_threshold=config.ecological_dormancy_threshold,
                    extinction_threshold=config.ecological_extinction_threshold,
                    revival_threshold=config.ecological_revival_threshold,
                    minimum_evidence_for_pressure=config.ecological_minimum_evidence,
                )
                last_ecological_selection_epoch = time.time()
            except Exception as exc:
                ecological_selection_result = {
                    "state": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1200],
                    "active_count": 0,
                    "dormant_count": 0,
                    "extinct_count": 0,
                }
        else:
            last_ecological_selection_epoch = float(state_before_ecology.get("last_ecological_selection_epoch") or 0.0)

        # FULL_AUTONOMY_A1_CODE_WORKER
        # PERFORMANCE_A13_RESOURCE_AWARE_CODE_WORKER
        try:
            from novelfinder.services.full_autonomy_mode import enabled as full_autonomy_enabled
            if full_autonomy_enabled(self.root):
                from novelfinder.services.performance_mode_a13 import should_run_background_code_worker
                allow_background, performance_status = should_run_background_code_worker(self.root)
                if allow_background:
                    from novelfinder.services.autonomous_code_worker import AutonomousCodeWorker
                    autonomous_code_result = AutonomousCodeWorker(self.root).scheduled_run(force=False)
                    autonomous_code_result["performance"] = performance_status.get("decision") or performance_status
                    network_used = policy_dynamic_value('dyn_b6523b9e9d2beeaf6b18ed6c', network_used or bool(autonomous_code_result.get("network_used")))
                else:
                    autonomous_code_result = {
                        "state": "deferred_system_busy",
                        "network_used": False,
                        "code_modified": False,
                        "performance": performance_status.get("decision") or performance_status,
                    }
        except Exception as exc:
            autonomous_code_result = {
                "state": "failed",
                "error_type": type(exc).__name__,
                "error": str(exc)[:1200],
                "network_used": False,
                "code_modified": False,
            }

        local = self.local_summary()
        result = {
            "worker_pid": os.getpid(),
            "running": True,
            "enabled": True,
            "last_cycle_state": "completed",
            "last_cycle_started_at": datetime.fromtimestamp(started, timezone.utc).isoformat(timespec="seconds"),
            "last_cycle_finished_at": utc_now(),
            "last_cycle_seconds": round(time.time() - started, 3),
            "last_failure_research_epoch": last_research_epoch,
            "last_evolution_epoch": last_evolution_epoch,
            "last_structural_evolution_epoch": last_structural_epoch,
            "last_module_forge_epoch": last_module_forge_epoch,
            "last_speciation_epoch": last_speciation_epoch,
            "last_genetic_exchange_epoch": last_genetic_exchange_epoch,
            "last_adaptive_speciation_epoch": last_adaptive_speciation_epoch,
            "last_ecological_selection_epoch": last_ecological_selection_epoch,
            "last_meta_fitness_epoch": last_meta_fitness_epoch,
            "last_predictive_evolution_epoch": last_predictive_evolution_epoch,
            "last_causal_evolution_epoch": last_causal_evolution_epoch,
            "network_used_last_cycle": network_used,
            "installer": installer_result,
            "failure_research": research_result,
            "autonomous_code_worker": autonomous_code_result,
            "decision_before": decision_before,
            "decision_engine": decision_after,
            "evolution": evolution_result,
            "evolution_summary": local.get("evolution") or {},
            "structural_evolution": structural_result,
            "structural_evolution_summary": local.get("structural_evolution") or {},
            "module_forge": module_forge_result,
            "module_forge_summary": local.get("module_forge") or {},
            "speciation": speciation_result,
            "speciation_summary": local.get("speciation") or {},
            "species_council_summary": local.get("species_council") or {},
            "genetic_exchange": genetic_exchange_result,
            "genetic_exchange_summary": local.get("genetic_exchange") or {},
            "adaptive_speciation": adaptive_speciation_result,
            "adaptive_speciation_summary": local.get("adaptive_speciation") or {},
            "ecological_selection": ecological_selection_result,
            "ecological_selection_summary": local.get("ecological_selection") or {},
            "metabolic_autonomy": metabolic_plan,
            "metabolic_autonomy_summary": local.get("metabolic_autonomy") or {},
            "homeostasis": homeostasis_plan,
            "homeostasis_summary": local.get("homeostasis") or {},
            "meta_fitness": meta_fitness_plan,
            "meta_fitness_summary": local.get("meta_fitness") or {},
            "predictive_evolution": predictive_plan,
            "predictive_evolution_summary": local.get("predictive_evolution") or {},
            "causal_evolution": causal_plan,
            "causal_evolution_summary": local.get("causal_evolution") or {},
            "learning": local["learning"],
            "pending_decisions": local["pending_decisions"],
            "technical_decision_mode": "coevolutionary_genome_topology_modules_species_plus_ecosystem_council",
            "homeostasis_decision_layer": "r2.6-homeostasis",
            "meta_fitness_decision_layer": "r2.7-adaptive-objective-weights",
            "predictive_evolution_layer": "r2.8-counterfactual-forecast-calibration",
            "causal_evolution_layer": "r2.9-paired-experimental-attribution",
            "static_failure_rules_added": False,
            "generated_strategy_modules": True,
            "specialist_species": True,
            "independent_species_evolution": True,
            "context_species_routing": True,
            "species_cooperation": True,
            "species_competition": True,
            "temporary_species_coalitions": True,
            "species_trust_learning": True,
            "genetic_exchange_enabled": True,
            "cross_species_inheritance": True,
            "adaptive_speciation_enabled": True,
            "niche_driven_species_birth": True,
            "open_ended_species_taxonomy": True,
            "ecological_selection_enabled": True,
            "metabolic_budget": True,
            "metabolic_autonomy_enabled": True,
            "homeostasis_enabled": True,
            "meta_fitness_enabled": True,
            "predictive_evolution_enabled": True,
            "causal_evolution_enabled": True,
            "paired_experimentation": True,
            "correlation_alone_can_promote": False,
            "counterfactual_lab": True,
            "forecast_calibration": True,
            "prediction_can_promote": False,
            "real_outcome_required_for_promotion": True,
            "adaptive_fitness_objectives": True,
            "objective_weight_lineage": True,
            "stagnation_detection": True,
            "overdrive_detection": True,
            "thrashing_detection": True,
            "homeostatic_hysteresis": True,
            "global_regime_self_correction": True,
            "adaptive_compute_allocation": True,
            "adaptive_evolution_intervals": True,
            "adaptive_evolution_populations": True,
            "adaptive_mutation_intensity": True,
            "population_pressure": True,
            "reversible_dormancy": True,
            "source_code_self_modification": False,
            "stable_code_self_modification": False,
        }
        return self._write_state(**result)

    def status(self) -> dict[str, Any]:
        state = _read_json(self.state_path)
        pid = self._lock_owner() or int(state.get("worker_pid") or 0)
        running = bool(pid and _pid_alive(pid))
        try:
            local = self.local_summary()
        except Exception as exc:
            local = {
                "learning": {"error": type(exc).__name__},
                "pending_decisions": 0,
                "pending_decision_items": [],
                "evolution": {"state": "unavailable", "generation": 0},
                "structural_evolution": {"state": "unavailable", "generation": 0},
                "module_forge": {"state": "unavailable", "generation": 0},
                "speciation": {"state": "unavailable", "species": []},
                "species_council": {"state": "unavailable", "reputations": [], "alliances": []},
                "genetic_exchange": {"state": "unavailable", "active_transfers": [], "lineage": []},
                "adaptive_speciation": {"state": "unavailable", "active_species": [], "lineage": []},
                "ecological_selection": {"state": "unavailable", "species": [], "transitions": []},
                "metabolic_autonomy": {"state": "unavailable", "lanes": [], "events": []},
                "homeostasis": {"state": "unavailable", "regime": "neutral", "lanes": [], "events": []},
                "meta_fitness": {"state": "unavailable", "generation": 0, "weights": {}, "metrics": {}, "events": []},
                "predictive_evolution": {"state": "unavailable", "lanes": [], "forecast_count": 0, "outcome_count": 0},
                "causal_evolution": {"state": "unavailable", "lanes": [], "trial_count": 0, "outcome_count": 0},
            }
        return {
            "version": VERSION,
            "running": running,
            "worker_pid": pid if running else 0,
            "config": asdict(self.config()),
            "state": state,
            "learning": local["learning"],
            "pending_decisions": local["pending_decisions"],
            "pending_decision_items": local["pending_decision_items"],
            "decision_engine": local.get("decision_engine") or {},
            "evolution": local.get("evolution") or {},
            "structural_evolution": local.get("structural_evolution") or {},
            "module_forge": local.get("module_forge") or {},
            "speciation": local.get("speciation") or {},
            "species_council": local.get("species_council") or {},
            "genetic_exchange": local.get("genetic_exchange") or {},
            "adaptive_speciation": local.get("adaptive_speciation") or {},
            "ecological_selection": local.get("ecological_selection") or {},
            "metabolic_autonomy": local.get("metabolic_autonomy") or {},
            "homeostasis": local.get("homeostasis") or {},
            "meta_fitness": local.get("meta_fitness") or {},
            "predictive_evolution": local.get("predictive_evolution") or {},
            "causal_evolution": local.get("causal_evolution") or {},
            "technical_decision_mode": "coevolutionary_genome_topology_modules_species_plus_ecosystem_council",
            "homeostasis_decision_layer": "r2.6-homeostasis",
            "meta_fitness_decision_layer": "r2.7-adaptive-objective-weights",
            "predictive_evolution_layer": "r2.8-counterfactual-forecast-calibration",
            "causal_evolution_layer": "r2.9-paired-experimental-attribution",
            "static_failure_rules_added": False,
            "generated_strategy_modules": True,
            "specialist_species": True,
            "independent_species_evolution": True,
            "context_species_routing": True,
            "species_cooperation": True,
            "species_competition": True,
            "temporary_species_coalitions": True,
            "species_trust_learning": True,
            "genetic_exchange_enabled": True,
            "cross_species_inheritance": True,
            "adaptive_speciation_enabled": True,
            "niche_driven_species_birth": True,
            "open_ended_species_taxonomy": True,
            "ecological_selection_enabled": True,
            "metabolic_budget": True,
            "metabolic_autonomy_enabled": True,
            "homeostasis_enabled": True,
            "meta_fitness_enabled": True,
            "predictive_evolution_enabled": True,
            "causal_evolution_enabled": True,
            "paired_experimentation": True,
            "correlation_alone_can_promote": False,
            "counterfactual_lab": True,
            "forecast_calibration": True,
            "prediction_can_promote": False,
            "real_outcome_required_for_promotion": True,
            "adaptive_fitness_objectives": True,
            "objective_weight_lineage": True,
            "stagnation_detection": True,
            "overdrive_detection": True,
            "thrashing_detection": True,
            "homeostatic_hysteresis": True,
            "global_regime_self_correction": True,
            "adaptive_compute_allocation": True,
            "adaptive_evolution_intervals": True,
            "adaptive_evolution_populations": True,
            "adaptive_mutation_intensity": True,
            "population_pressure": True,
            "reversible_dormancy": True,
            "source_code_self_modification": False,
            "stable_code_self_modification": False,
        }

    def ensure_background(self, *, wait_seconds: float = 5.0) -> dict[str, Any]:
        config = self.config()
        if not config.enabled or not config.start_with_novelfinder:
            return {"state": "disabled", "running": False, "version": VERSION}
        current = self.status()
        if current.get("running"):
            return {"state": "already_running", **current}

        command = [
            sys.executable,
            "-m",
            "novelfinder.services.resource_intelligence_autopilot",
            "--root",
            str(self.root),
            "--worker",
        ]
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        log_stream = self.log_path.open("a", encoding="utf-8")
        kwargs: dict[str, Any] = {
            "cwd": str(self.root),
            "stdin": subprocess.DEVNULL,
            "stdout": log_stream,
            "stderr": subprocess.STDOUT,
            "close_fds": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = (
                getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            )
        try:
            process = subprocess.Popen(command, **kwargs)
        finally:
            log_stream.close()

        deadline = time.time() + max(0.2, float(wait_seconds))
        while time.time() < deadline:
            time.sleep(0.15)
            current = self.status()
            if current.get("running"):
                return {"state": "started", "spawn_pid": process.pid, **current}
            if process.poll() is not None:
                break
        return {
            "state": "start_not_confirmed",
            "spawn_pid": process.pid,
            "running": False,
            "version": VERSION,
        }

    def request_stop(self, *, wait_seconds: float = 0.0) -> dict[str, Any]:
        atomic_text_write(
            self.stop_path,
            utc_now() + "\n",
            domain='resource_intelligence_stop_signal',
            critical=True,
        )
        self.save_config(enabled=False)
        deadline = time.time() + max(0.0, float(wait_seconds))
        while wait_seconds and time.time() < deadline:
            pid = self._lock_owner()
            if not pid or not _pid_alive(pid):
                return {"state": "stopped", "running": False, "version": VERSION}
            time.sleep(0.2)
        pid = self._lock_owner()
        return {
            "state": "stop_requested",
            "running": bool(pid and _pid_alive(pid)),
            "version": VERSION,
        }

    def resume(self) -> dict[str, Any]:
        try:
            self.stop_path.unlink(missing_ok=True)
        except OSError:
            pass
        self.save_config(enabled=True, start_with_novelfinder=True)
        return self.ensure_background()

    def worker_loop(self) -> int:
        if not self._acquire_worker_lock():
            return 0
        try:
            try:
                self.stop_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._write_state(
                worker_pid=os.getpid(),
                running=True,
                enabled=self.config().enabled,
                worker_started_at=utc_now(),
                heartbeat_at=utc_now(),
            )
            next_cycle = 0.0
            while True:
                config = self.config()
                if self.stop_path.exists() or not config.enabled:
                    break
                now = time.time()
                if now >= next_cycle:
                    try:
                        self.run_cycle(force_resource_cycle=False)
                    except Exception as exc:
                        self._write_state(
                            worker_pid=os.getpid(),
                            running=True,
                            last_cycle_state="failed",
                            last_error_type=type(exc).__name__,
                            last_error=str(exc)[:1200],
                        )
                    next_cycle = time.time() + config.cycle_seconds
                self._write_state(
                    worker_pid=os.getpid(),
                    running=True,
                    enabled=True,
                    heartbeat_at=utc_now(),
                    next_cycle_epoch=next_cycle,
                )
                time.sleep(min(10.0, max(1.0, next_cycle - time.time())))
            self._write_state(
                worker_pid=os.getpid(),
                running=False,
                enabled=False,
                worker_stopped_at=utc_now(),
            )
            return 0
        finally:
            self._release_worker_lock()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--ensure-background", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--run-once", action="store_true")
    parser.add_argument("--pause", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    controller = ResourceIntelligenceAutopilot(args.root)
    if args.worker:
        return controller.worker_loop()
    if args.ensure_background:
        result = controller.ensure_background()
    elif args.run_once:
        result = controller.run_cycle(force_resource_cycle=False)
    elif args.pause:
        result = controller.request_stop()
    elif args.resume:
        result = controller.resume()
    else:
        result = controller.status()
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["AutopilotConfig", "ResourceIntelligenceAutopilot"]
