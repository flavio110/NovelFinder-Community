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
import os
import random
import shutil
import sqlite3
import time
import uuid

from novelfinder.services.resource_speciation_runtime import (
    SPECIES_ORDER,
    SPECIES_LABELS,
    PROFILE_BOUNDS,
    normalize_species_id,
    normalize_species_profile,
    load_active_species_profile,
)
from novelfinder.services.resource_speciation_ecosystem import (
    ResourceSpeciationEcosystem,
    render_species_source,
    validate_species_source,
)

VERSION = "1.0.1-resource-genetic-exchange-r2.2"
MODE = "horizontal_genetic_exchange_between_specialist_species"

GENE_FAMILIES: dict[str, tuple[str, ...]] = {
    "discovery": ("novelty_weight", "diversity_weight", "open_source_weight"),
    "provider": ("api_weight", "verification_weight", "reliability_weight"),
    "compute": ("local_weight", "open_source_weight", "reliability_weight"),
    "recovery": ("failure_weight", "recovery_weight", "reliability_weight"),
    "validation": ("confidence_weight", "evidence_weight", "verification_weight"),
    "control": ("strength", "specialization_weight"),
}

DONOR_FAMILY_PREFERENCE = {
    "discovery_search": ("discovery", "control"),
    "provider_api": ("provider", "validation", "control"),
    "local_compute": ("compute", "discovery", "control"),
    "failure_recovery": ("recovery", "validation", "control"),
    "quality_validation": ("validation", "provider", "control"),
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


from novelfinder.services.universal_supersession_ops_a112045 import file_sha256 as _a112045_file_sha256
# A1.12.0.4.5 compatibility delegate; intentional MathIR supersession.
def _sha_file(path: Path) -> str: return _a112045_file_sha256(path)


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def _atomic_json(path: Path, value: Any) -> None:
    _atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def crossover_profile(
    receiver_species: str,
    receiver_profile: dict[str, Any],
    donor_species: str,
    donor_profile: dict[str, Any],
    *,
    family: str,
    transfer_rate: float = 0.45,
    jitter: float = 0.0,
    rng: random.Random | None = None,
) -> tuple[dict[str, float], list[dict[str, Any]]]:
    receiver_species = normalize_species_id(receiver_species)
    donor_species = normalize_species_id(donor_species)
    if receiver_species == donor_species:
        raise ValueError("donor_and_receiver_must_differ")
    if family not in GENE_FAMILIES:
        raise ValueError("unknown_gene_family")
    rate = _clamp(transfer_rate, 0.05, 0.95)
    jitter = _clamp(jitter, 0.0, 0.25)
    randomizer = rng or random.Random(0)
    receiver = normalize_species_profile(receiver_species, receiver_profile)
    donor = normalize_species_profile(donor_species, donor_profile)
    child = dict(receiver)
    changes: list[dict[str, Any]] = []
    for gene in GENE_FAMILIES[family]:
        before = float(child[gene])
        target = float(donor[gene])
        value = before + rate * (target - before)
        if jitter > 0:
            low, high = PROFILE_BOUNDS[gene]
            value += randomizer.uniform(-1.0, 1.0) * (high - low) * jitter * 0.08
        low, high = PROFILE_BOUNDS[gene]
        value = _clamp(value, low, high)
        child[gene] = value
        if abs(value - before) >= 1e-9:
            changes.append({
                "gene": gene,
                "before": round(before, 6),
                "donor": round(target, 6),
                "after": round(value, 6),
            })
    return normalize_species_profile(receiver_species, child), changes


class ResourceGeneticExchange:
    """Horizontal strategy transfer between R2.0 specialist species.

    Transfer candidates are rendered by the Stable renderer, validated through
    the existing AST contract, executed in isolated shadow subprocesses and
    promoted only when the receiver's fitness improves. The generated Python
    is never imported into the Stable core; only the validated profile is read
    by the Stable runtime.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "resource_genetic_exchange.sqlite"
        self.active_path = self.base / "resource_genetic_exchange_active.json"
        self.quarantine_dir = self.base / "genetic_exchange" / "quarantine"
        self.active_dir = self.base / "genetic_exchange" / "active"
        self.archive_dir = self.base / "genetic_exchange" / "archive"
        self.ecosystem = ResourceSpeciationEcosystem(self.root)
        self._initialize()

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
                CREATE TABLE IF NOT EXISTS exchange_candidates(
                    candidate_id TEXT PRIMARY KEY,
                    receiver_species TEXT NOT NULL,
                    donor_species TEXT NOT NULL,
                    parent_id TEXT NOT NULL DEFAULT '',
                    generation INTEGER NOT NULL,
                    gene_family TEXT NOT NULL,
                    transfer_rate REAL NOT NULL,
                    profile_json TEXT NOT NULL,
                    fitness REAL NOT NULL,
                    parent_fitness REAL NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    validation_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS exchange_lineage(
                    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    receiver_species TEXT NOT NULL,
                    exchange_id TEXT NOT NULL,
                    parent_id TEXT NOT NULL DEFAULT '',
                    donor_species TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    gene_family TEXT NOT NULL,
                    profile_json TEXT NOT NULL,
                    fitness REAL NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_exchange_lineage_receiver
                ON exchange_lineage(receiver_species,generation DESC,row_id DESC);
                CREATE TABLE IF NOT EXISTS exchange_runs(
                    run_id TEXT PRIMARY KEY,
                    receiver_species TEXT NOT NULL,
                    candidates INTEGER NOT NULL,
                    valid_candidates INTEGER NOT NULL,
                    promoted INTEGER NOT NULL,
                    detail_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _registry(self) -> dict[str, Any]:
        if not self.active_path.is_file():
            return {"version": VERSION, "species": {}}
        try:
            value = json.loads(self.active_path.read_text(encoding="utf-8-sig"))
        except Exception:
            value = {}
        if not isinstance(value, dict):
            value = {}
        species = value.get("species") if isinstance(value.get("species"), dict) else {}
        return {"version": VERSION, "species": dict(species)}

    def _write_registry(self, registry: dict[str, Any]) -> None:
        value = dict(registry)
        value["version"] = VERSION
        value["updated_at"] = utc_now()
        _atomic_json(self.active_path, value)

    def active_transfers(self) -> dict[str, dict[str, Any]]:
        registry = self._registry()
        result: dict[str, dict[str, Any]] = {}
        for species_id, raw in (registry.get("species") or {}).items():
            sid = normalize_species_id(species_id)
            if not isinstance(raw, dict):
                continue
            row = dict(raw)
            row["receiver_species"] = sid
            row["receiver_label"] = SPECIES_LABELS[sid]
            row["profile"] = normalize_species_profile(sid, row.get("profile") if isinstance(row.get("profile"), dict) else None)
            result[sid] = row
        return result

    def _parent_state(self, receiver_species: str) -> tuple[str, int, dict[str, float]]:
        receiver_species = normalize_species_id(receiver_species)
        active = self.active_transfers().get(receiver_species) or {}
        return (
            str(active.get("exchange_id") or ""),
            max(0, int(active.get("generation") or 0)),
            load_active_species_profile(self.root, receiver_species),
        )

    def _donor_order(self, receiver_species: str) -> list[str]:
        receiver_species = normalize_species_id(receiver_species)
        active = self.ecosystem.active_species()
        scored: list[tuple[float, int, str]] = []
        for species_id in SPECIES_ORDER:
            if species_id == receiver_species:
                continue
            fit = float((active.get(species_id) or {}).get("fitness") or 0.0)
            trust = 0.5
            try:
                from novelfinder.services.resource_species_council import ResourceSpeciesCouncil
                trust = float(ResourceSpeciesCouncil(self.root).reputation(species_id).get("trust") or 0.5)
            except Exception:
                pass
            scored.append((fit + 6.0 * (trust - 0.5), -SPECIES_ORDER.index(species_id), species_id))
        scored.sort(reverse=True)
        return [row[2] for row in scored]

    def exchange_species(
        self,
        receiver_species: str,
        *,
        population: int = 6,
        transfer_rate: float = 0.45,
        minimum_gain: float = 0.08,
        recombination_jitter: float = 0.04,
        seed: int | None = None,
    ) -> dict[str, Any]:
        receiver_species = normalize_species_id(receiver_species)
        population = max(2, min(24, int(population)))
        rate = _clamp(transfer_rate, 0.05, 0.95)
        jitter = _clamp(recombination_jitter, 0.0, 0.25)
        parent_id, parent_generation, parent_profile = self._parent_state(receiver_species)
        parent_fit = self.ecosystem._fitness(receiver_species, parent_profile)
        donors = self._donor_order(receiver_species)
        rng = random.Random(seed if seed is not None else int(time.time_ns() ^ hash((receiver_species, "exchange"))))
        candidates: list[dict[str, Any]] = []
        for index in range(population):
            donor_species = donors[index % len(donors)]
            donor_profile = load_active_species_profile(self.root, donor_species)
            preferred = DONOR_FAMILY_PREFERENCE[donor_species]
            family = preferred[index % len(preferred)] if index < len(preferred) else rng.choice(tuple(GENE_FAMILIES))
            child, changes = crossover_profile(
                receiver_species,
                parent_profile,
                donor_species,
                donor_profile,
                family=family,
                transfer_rate=rate,
                jitter=jitter,
                rng=rng,
            )
            generation = parent_generation + 1
            fingerprint = hashlib.sha256(json.dumps(child, sort_keys=True).encode("utf-8")).hexdigest()[:10]
            candidate_id = f"xgene-{receiver_species}-g{generation:04d}-{donor_species}-{family}-{fingerprint}-{index:02d}"
            source = render_species_source(receiver_species, candidate_id, generation, child)
            validation = validate_species_source(source, species_id=receiver_species, module_id=candidate_id, generation=generation, profile=child)
            path = self.quarantine_dir / receiver_species / f"{candidate_id}.py"
            _atomic_text(path, source)
            shadow = self.ecosystem._shadow_execute(path, self.ecosystem._synthetic_cases(receiver_species)) if validation.get("ok") else {"ok": False, "outputs": []}
            fit = self.ecosystem._fitness(receiver_species, child, shadow_outputs=shadow.get("outputs") if shadow.get("ok") else None)
            valid = bool(validation.get("ok") and shadow.get("ok") and changes)
            row = {
                "candidate_id": candidate_id,
                "receiver_species": receiver_species,
                "donor_species": donor_species,
                "generation": generation,
                "gene_family": family,
                "transfer_rate": rate,
                "changes": changes,
                "profile": child,
                "fitness": float(fit["fitness"]),
                "parent_fitness": float(parent_fit["fitness"]),
                "source_path": str(path),
                "source_sha256": _sha_file(path),
                "validation": validation,
                "shadow": {"ok": bool(shadow.get("ok")), "error_type": shadow.get("error_type", "")},
                "valid": valid,
            }
            candidates.append(row)
            with self._connection() as connection:
                connection.execute(
                    "INSERT OR REPLACE INTO exchange_candidates(candidate_id,receiver_species,donor_species,parent_id,generation,gene_family,transfer_rate,profile_json,fitness,parent_fitness,source_sha256,validation_json,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        candidate_id, receiver_species, donor_species, parent_id, generation, family, rate,
                        json.dumps(child, sort_keys=True), fit["fitness"], parent_fit["fitness"], row["source_sha256"],
                        json.dumps(validation, sort_keys=True), "shadow" if valid else "rejected", utc_now(),
                    ),
                )
        valid_candidates = [row for row in candidates if row["valid"]]
        valid_candidates.sort(key=lambda row: (-float(row["fitness"]), row["candidate_id"]))
        best = valid_candidates[0] if valid_candidates else None
        gain = (float(best["fitness"]) - float(parent_fit["fitness"])) if best else float("-inf")
        promoted = bool(best and gain >= float(minimum_gain))
        if promoted and best is not None:
            registry = self._registry()
            current = (registry.get("species") or {}).get(receiver_species) or {}
            current_source = Path(str(current.get("source_path") or ""))
            if current_source.is_file():
                archive = self.archive_dir / receiver_species / f"{current.get('exchange_id') or 'previous'}.py"
                archive.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(current_source, archive)
            active_source = self.active_dir / f"{receiver_species}.py"
            active_source.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(best["source_path"]), active_source)
            row = {
                "exchange_id": best["candidate_id"],
                "parent_id": parent_id,
                "receiver_species": receiver_species,
                "receiver_label": SPECIES_LABELS[receiver_species],
                "donor_species": best["donor_species"],
                "donor_label": SPECIES_LABELS[best["donor_species"]],
                "gene_family": best["gene_family"],
                "generation": best["generation"],
                "profile": best["profile"],
                "fitness": best["fitness"],
                "source_path": str(active_source),
                "source_sha256": _sha_file(active_source),
                "promoted_at": utc_now(),
            }
            species_rows = dict(registry.get("species") or {})
            species_rows[receiver_species] = row
            registry["species"] = species_rows
            self._write_registry(registry)
            with self._connection() as connection:
                connection.execute("UPDATE exchange_lineage SET status='ancestor' WHERE receiver_species=? AND status='active'", (receiver_species,))
                connection.execute(
                    "INSERT INTO exchange_lineage(receiver_species,exchange_id,parent_id,donor_species,generation,gene_family,profile_json,fitness,source_sha256,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        receiver_species, best["candidate_id"], parent_id, best["donor_species"], best["generation"], best["gene_family"],
                        json.dumps(best["profile"], sort_keys=True), best["fitness"], row["source_sha256"], "active", utc_now(),
                    ),
                )
                connection.execute("UPDATE exchange_candidates SET status='promoted' WHERE candidate_id=?", (best["candidate_id"],))
        run_id = f"xgene-run-{receiver_species}-{uuid.uuid4().hex[:12]}"
        detail = {
            "parent_id": parent_id,
            "parent_fitness": float(parent_fit["fitness"]),
            "best_candidate": best["candidate_id"] if best else "",
            "best_fitness": best["fitness"] if best else None,
            "gain": round(gain, 6) if best else None,
            "minimum_gain": float(minimum_gain),
        }
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO exchange_runs(run_id,receiver_species,candidates,valid_candidates,promoted,detail_json,created_at) VALUES(?,?,?,?,?,?,?)",
                (run_id, receiver_species, len(candidates), len(valid_candidates), int(promoted), json.dumps(detail, sort_keys=True), utc_now()),
            )
        self._trim_quarantine(receiver_species)
        return {
            "state": "completed",
            "receiver_species": receiver_species,
            "receiver_label": SPECIES_LABELS[receiver_species],
            "generation": parent_generation + 1,
            "candidates": len(candidates),
            "valid_candidates": len(valid_candidates),
            "promoted": promoted,
            "gain": round(gain, 6) if best else None,
            "active_exchange_id": (self.active_transfers().get(receiver_species) or {}).get("exchange_id", parent_id),
            "detail": detail,
        }

    def evolve(
        self,
        *,
        population_per_species: int = 6,
        transfer_rate: float = 0.45,
        minimum_gain: float = 0.08,
        recombination_jitter: float = 0.04,
        seed: int | None = None,
        receivers: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        selected = [normalize_species_id(item) for item in (receivers or SPECIES_ORDER)]
        selected = list(dict.fromkeys(selected))
        results = []
        for index, species_id in enumerate(selected):
            child_seed = None if seed is None else int(seed) + index * 2017
            results.append(self.exchange_species(
                species_id,
                population=population_per_species,
                transfer_rate=transfer_rate,
                minimum_gain=minimum_gain,
                recombination_jitter=recombination_jitter,
                seed=child_seed,
            ))
        promoted = [row for row in results if row.get("promoted")]
        return {
            "state": "completed",
            "receiver_count": len(selected),
            "promoted_receivers": len(promoted),
            "promoted": bool(promoted),
            "results": results,
            "horizontal_transfer": True,
            "cross_species_inheritance": True,
        }

    def _trim_quarantine(self, species_id: str, *, maximum: int = 70) -> None:
        folder = self.quarantine_dir / normalize_species_id(species_id)
        if not folder.is_dir():
            return
        files = sorted(folder.glob("*.py"), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in files[max(12, int(maximum)):]:
            try:
                path.unlink()
            except OSError:
                pass

    def lineage(self, receiver_species: str | None = None, *, limit: int = 1) -> list[dict[str, Any]]:
        limit = policy_dynamic_value('dyn_7c57b2ac0127ad9744b612a6', max(1, min(200, int(limit))))
        with self._connection() as connection:
            if receiver_species:
                rows = connection.execute(
                    "SELECT * FROM exchange_lineage WHERE receiver_species=? ORDER BY row_id DESC LIMIT ?",
                    (normalize_species_id(receiver_species), limit),
                ).fetchall()
            else:
                rows = connection.execute("SELECT * FROM exchange_lineage ORDER BY row_id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def rollback_receiver_to_parent(self, receiver_species: str) -> dict[str, Any]:
        receiver_species = normalize_species_id(receiver_species)
        active = self.active_transfers().get(receiver_species)
        if not active:
            return {"rolled_back": False, "reason": "no_active_exchange", "receiver_species": receiver_species}
        parent_id = str(active.get("parent_id") or "")
        registry = self._registry()
        species_rows = dict(registry.get("species") or {})
        if not parent_id:
            species_rows.pop(receiver_species, None)
            registry["species"] = species_rows
            self._write_registry(registry)
            try:
                (self.active_dir / f"{receiver_species}.py").unlink(missing_ok=True)
            except OSError:
                pass
            with self._connection() as connection:
                connection.execute("UPDATE exchange_lineage SET status='ancestor' WHERE receiver_species=? AND status='active'", (receiver_species,))
            return {"rolled_back": True, "receiver_species": receiver_species, "exchange_id": "", "restored_base_species": True}
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM exchange_lineage WHERE receiver_species=? AND exchange_id=? ORDER BY row_id DESC LIMIT 1",
                (receiver_species, parent_id),
            ).fetchone()
        if not row:
            return {"rolled_back": False, "reason": "parent_not_found", "receiver_species": receiver_species}
        parent = dict(row)
        profile = normalize_species_profile(receiver_species, json.loads(parent["profile_json"]))
        source = render_species_source(receiver_species, parent_id, int(parent["generation"]), profile)
        active_source = self.active_dir / f"{receiver_species}.py"
        _atomic_text(active_source, source)
        species_rows[receiver_species] = {
            "exchange_id": parent_id,
            "parent_id": str(parent.get("parent_id") or ""),
            "receiver_species": receiver_species,
            "receiver_label": SPECIES_LABELS[receiver_species],
            "donor_species": str(parent.get("donor_species") or ""),
            "donor_label": SPECIES_LABELS.get(str(parent.get("donor_species") or ""), str(parent.get("donor_species") or "")),
            "gene_family": str(parent.get("gene_family") or ""),
            "generation": int(parent["generation"]),
            "profile": profile,
            "fitness": float(parent["fitness"]),
            "source_path": str(active_source),
            "source_sha256": _sha_file(active_source),
            "promoted_at": utc_now(),
        }
        registry["species"] = species_rows
        self._write_registry(registry)
        with self._connection() as connection:
            connection.execute("UPDATE exchange_lineage SET status='ancestor' WHERE receiver_species=? AND status='active'", (receiver_species,))
            connection.execute("UPDATE exchange_lineage SET status='active' WHERE receiver_species=? AND exchange_id=?", (receiver_species, parent_id))
        return {"rolled_back": True, "receiver_species": receiver_species, "exchange_id": parent_id, "restored_base_species": False}

    def summary(self, *, limit: int = 1) -> dict[str, Any]:
        active = self.active_transfers()
        with self._connection() as connection:
            candidates = int(connection.execute("SELECT COUNT(*) FROM exchange_candidates").fetchone()[0])
            promoted = int(connection.execute("SELECT COUNT(*) FROM exchange_candidates WHERE status='promoted'").fetchone()[0])
            rejected = int(connection.execute("SELECT COUNT(*) FROM exchange_candidates WHERE status='rejected'").fetchone()[0])
            run_rows = connection.execute("SELECT * FROM exchange_runs ORDER BY created_at DESC LIMIT ?", (max(1, min(50, int(limit))),)).fetchall()
        return {
            "version": VERSION,
            "state": "active",
            "mode": MODE,
            "active_transfer_count": len(active),
            "active_transfers": [active[key] for key in SPECIES_ORDER if key in active],
            "candidate_transfers": candidates,
            "promoted_transfers": promoted,
            "rejected_transfers": rejected,
            "gene_families": {key: list(value) for key, value in GENE_FAMILIES.items()},
            "horizontal_transfer": True,
            "cross_species_inheritance": True,
            "receiver_fitness_gate": True,
            "quarantine_execution": True,
            "ast_validation": True,
            "subprocess_isolation": True,
            "compiled_semantics": True,
            "candidate_code_imported_into_stable": False,
            "stable_source_rewritten": False,
            "revisable": True,
            "lineage": self.lineage(limit=limit),
            "recent_runs": [dict(row) for row in run_rows],
        }


__all__ = [
    "VERSION",
    "MODE",
    "GENE_FAMILIES",
    "crossover_profile",
    "ResourceGeneticExchange",
]
