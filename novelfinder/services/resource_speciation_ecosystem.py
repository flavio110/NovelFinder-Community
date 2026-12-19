from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import ast
import hashlib
import json
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid

from novelfinder.services.resource_speciation_runtime import (
    SPECIES_ORDER,
    SPECIES_LABELS,
    PROFILE_DEFAULTS,
    normalize_species_id,
    normalize_species_profile,
    species_profile_fingerprint,
    route_species,
    apply_species_profile,
)


VERSION = "1.0.1-resource-speciation-ecosystem-r2.0"
MODE = "independent_specialist_species_with_quarantined_modules"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


from novelfinder.services.universal_supersession_ops_a112045 import file_sha256 as _a112045_file_sha256
# A1.12.0.4.5 compatibility delegate; intentional MathIR supersession.
def _sha_file(path: Path) -> str: return _a112045_file_sha256(path)


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _atomic_json(path: Path, value: Any) -> None:
    _atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def render_species_source(species_id: str, module_id: str, generation: int, profile: dict[str, Any]) -> str:
    species_id = normalize_species_id(species_id)
    p = normalize_species_profile(species_id, profile)
    source = f'''SPECIES_ID = {species_id!r}\nMODULE_ID = {module_id!r}\nGENERATION = {int(generation)}\nPROFILE = {p!r}\n\ndef transform(base, signals, specialization):\n    p = PROFILE\n    verified = max(0.0, min(1.0, float(signals.get("verified", 0.0))))\n    api = max(0.0, min(1.0, float(signals.get("api", 0.0))))\n    local = max(0.0, min(1.0, float(signals.get("local", 0.0))))\n    open_source = max(0.0, min(1.0, float(signals.get("open_source", 0.0))))\n    novelty = max(0.0, min(1.0, float(signals.get("novelty", 0.0))))\n    reliability = max(0.0, min(1.0, float(signals.get("reliability", 0.5))))\n    failure = max(0.0, min(1.0, float(signals.get("failure", 0.0))))\n    recovery = max(0.0, min(1.0, float(signals.get("recovery", 0.0))))\n    confidence = max(0.0, min(1.0, float(signals.get("confidence", 0.0))))\n    evidence = max(0.0, min(1.0, float(signals.get("evidence", confidence))))\n    specialization = max(0.0, min(1.0, float(specialization)))\n    diversity = novelty * (1.0 - 0.35 * failure)\n    positive = (\n        p["verification_weight"] * verified\n        + p["api_weight"] * api\n        + p["local_weight"] * local\n        + p["open_source_weight"] * open_source\n        + p["novelty_weight"] * novelty\n        + p["reliability_weight"] * (reliability - 0.5) * 2.0\n        + p["recovery_weight"] * recovery\n        + p["confidence_weight"] * (confidence - 0.5) * 2.0\n        + p["evidence_weight"] * (evidence - 0.5) * 2.0\n        + p["specialization_weight"] * specialization\n        + p["diversity_weight"] * diversity\n    )\n    negative = p["failure_weight"] * failure\n    delta = (positive - negative) * p["strength"]\n    delta = max(-12.0, min(12.0, delta))\n    return max(0.0, min(100.0, float(base) + delta))\n'''
    return source


def validate_species_source(
    source: str,
    *,
    species_id: str,
    module_id: str,
    generation: int,
    profile: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        return {"ok": False, "errors": [f"syntax:{exc.msg}"], "imports": 0, "file_io": 0, "network": 0}
    imports = sum(isinstance(node, (ast.Import, ast.ImportFrom)) for node in ast.walk(tree))
    if imports:
        errors.append("imports_not_allowed")
    blocked_names = {
        "open", "exec", "eval", "compile", "__import__", "input", "globals", "locals",
        "getattr", "setattr", "delattr", "breakpoint", "help", "exit", "quit",
    }
    blocked_attrs = {"system", "popen", "spawn", "socket", "connect", "unlink", "remove", "rmdir", "write_text", "write_bytes"}
    file_io = 0
    network = 0
    function_names = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
    if function_names != ["transform"]:
        errors.append("exact_transform_contract_required")
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in blocked_names:
                file_io += 1
                errors.append(f"blocked_call:{node.func.id}")
            if isinstance(node.func, ast.Attribute) and node.func.attr in blocked_attrs:
                file_io += 1
                errors.append(f"blocked_attr:{node.func.attr}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            errors.append("dunder_attribute_not_allowed")
        if isinstance(node, (ast.While, ast.AsyncFunctionDef, ast.ClassDef, ast.With, ast.AsyncWith, ast.Try, ast.Raise, ast.Yield, ast.YieldFrom, ast.Await, ast.Global, ast.Nonlocal)):
            errors.append(f"node_not_allowed:{type(node).__name__}")
    expected_source = render_species_source(species_id, module_id, generation, profile)
    if source != expected_source:
        errors.append("source_not_equal_to_stable_renderer")
    return {
        "ok": not errors,
        "errors": sorted(set(errors)),
        "imports": int(imports),
        "file_io": int(file_io),
        "network": int(network),
        "source_sha256": _sha_bytes(source.encode("utf-8")),
    }


class ResourceSpeciationEcosystem:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.species_dir = self.base / "speciation"
        self.quarantine_dir = self.species_dir / "quarantine"
        self.active_dir = self.species_dir / "active"
        self.archive_dir = self.species_dir / "archive"
        for path in (self.quarantine_dir, self.active_dir, self.archive_dir):
            path.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "resource_speciation.sqlite"
        self.active_path = self.base / "resource_species_active.json"
        self.resources_db = policy_dynamic_value('dyn_8e82e0d67170ee87bcceb4fb', self.base / "resources.sqlite")
        self.installer_db = self.base / "resource_installer.sqlite"
        self.learning_db = self.base / "signup_orchestrator.sqlite"
        self._initialize()
        self._bootstrap_all()

    def _connect(self, path: Path | None = None) -> sqlite3.Connection:
        connection = sqlite3.connect(path or self.database_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    @contextmanager
    def _connection(self, path: Path | None = None):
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
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS species_lineage(
                    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    species_id TEXT NOT NULL,
                    module_id TEXT NOT NULL,
                    parent_id TEXT NOT NULL DEFAULT '',
                    generation INTEGER NOT NULL,
                    profile_json TEXT NOT NULL,
                    fitness REAL NOT NULL DEFAULT 0,
                    source_sha256 TEXT NOT NULL DEFAULT '',
                    source_path TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_species_lineage
                ON species_lineage(species_id,generation DESC,row_id DESC);

                CREATE TABLE IF NOT EXISTS species_candidates(
                    candidate_id TEXT PRIMARY KEY,
                    species_id TEXT NOT NULL,
                    parent_id TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    profile_json TEXT NOT NULL,
                    fitness REAL NOT NULL,
                    synthetic_fitness REAL NOT NULL,
                    real_fitness REAL NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    validation_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS species_runs(
                    run_id TEXT PRIMARY KEY,
                    species_id TEXT NOT NULL,
                    generation INTEGER NOT NULL,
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
        registry = dict(registry)
        registry["version"] = VERSION
        registry["updated_at"] = utc_now()
        _atomic_json(self.active_path, registry)

    def _bootstrap_all(self) -> None:
        registry = self._registry()
        changed = False
        for species_id in SPECIES_ORDER:
            if species_id in registry["species"]:
                continue
            profile = normalize_species_profile(species_id)
            module_id = f"species-{species_id}-g0000-baseline"
            source = render_species_source(species_id, module_id, 0, profile)
            validation = validate_species_source(source, species_id=species_id, module_id=module_id, generation=0, profile=profile)
            if not validation["ok"]:
                raise RuntimeError(f"baseline species source invalid: {species_id}")
            active_source = self.active_dir / f"{species_id}.py"
            _atomic_text(active_source, source)
            fitness = self._fitness(species_id, profile)["fitness"]
            row = {
                "species_id": species_id,
                "label": SPECIES_LABELS[species_id],
                "module_id": module_id,
                "parent_id": "",
                "generation": 0,
                "profile": profile,
                "fitness": fitness,
                "source_path": str(active_source),
                "source_sha256": _sha_file(active_source),
                "promoted_at": utc_now(),
            }
            registry["species"][species_id] = row
            with self._connection() as connection:
                connection.execute(
                    "INSERT INTO species_lineage(species_id,module_id,parent_id,generation,profile_json,fitness,source_sha256,source_path,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (species_id, module_id, "", 0, json.dumps(profile, sort_keys=True), fitness, row["source_sha256"], str(active_source), "active", utc_now()),
                )
            changed = True
        if changed or not self.active_path.is_file():
            self._write_registry(registry)

    def active_species(self) -> dict[str, dict[str, Any]]:
        registry = self._registry()
        result: dict[str, dict[str, Any]] = {}
        for species_id in SPECIES_ORDER:
            row = dict((registry.get("species") or {}).get(species_id) or {})
            row["species_id"] = species_id
            row["label"] = SPECIES_LABELS[species_id]
            row["generation"] = max(0, int(row.get("generation") or 0))
            row["profile"] = normalize_species_profile(species_id, row.get("profile") if isinstance(row.get("profile"), dict) else None)
            row["fitness"] = float(row.get("fitness") or 0.0)
            result[species_id] = row
        return result

    def _mutate_profile(self, species_id: str, parent: dict[str, Any], *, rng: random.Random, intensity: float) -> tuple[dict[str, float], list[dict[str, Any]]]:
        species_id = normalize_species_id(species_id)
        child = normalize_species_profile(species_id, parent)
        keys = list(child)
        mutation_count = max(1, min(len(keys), int(round(1 + _clamp(intensity, 0.02, 1.0) * 6))))
        changes: list[dict[str, Any]] = []
        for key in rng.sample(keys, mutation_count):
            before = float(child[key])
            span = 0.05 if key == "strength" else 1.1
            delta = rng.uniform(-span, span) * (0.35 + 1.65 * intensity)
            child[key] = before + delta
        child = normalize_species_profile(species_id, child)
        for key in keys:
            if abs(float(child[key]) - float(parent[key])) >= 1e-9:
                changes.append({"field": key, "before": round(float(parent[key]), 6), "after": round(float(child[key]), 6)})
        return child, changes

    def _synthetic_cases(self, species_id: str) -> list[dict[str, Any]]:
        base_cases = [
            {"base": 50.0, "signals": {"verified": 0, "api": 0, "local": 0, "open_source": 0, "novelty": 1.0, "reliability": 0.5, "failure": 0, "recovery": 0, "confidence": 0.4, "evidence": 0.3}, "specialization": 0.95},
            {"base": 50.0, "signals": {"verified": 1, "api": 1, "local": 0, "open_source": 0, "novelty": 0.4, "reliability": 0.85, "failure": 0, "recovery": 0, "confidence": 0.8, "evidence": 0.9}, "specialization": 0.95},
            {"base": 50.0, "signals": {"verified": 1, "api": 0, "local": 1, "open_source": 1, "novelty": 0.5, "reliability": 0.75, "failure": 0, "recovery": 0, "confidence": 0.7, "evidence": 0.7}, "specialization": 0.95},
            {"base": 50.0, "signals": {"verified": 0, "api": 1, "local": 0, "open_source": 0, "novelty": 0.2, "reliability": 0.35, "failure": 0.9, "recovery": 0.7, "confidence": 0.45, "evidence": 0.5}, "specialization": 0.95},
            {"base": 50.0, "signals": {"verified": 1, "api": 0, "local": 0, "open_source": 0, "novelty": 0.1, "reliability": 0.9, "failure": 0.1, "recovery": 0.1, "confidence": 0.95, "evidence": 1.0}, "specialization": 0.95},
        ]
        return base_cases

    def _target_index(self, species_id: str) -> int:
        return {
            "discovery_search": 0,
            "provider_api": 1,
            "local_compute": 2,
            "failure_recovery": 3,
            "quality_validation": 4,
        }[normalize_species_id(species_id)]

    def _shadow_execute(self, path: Path, cases: list[dict[str, Any]], *, timeout_seconds: float = 1.0) -> dict[str, Any]:
        payload = json.dumps(cases, separators=(",", ":"))
        runner = (
            "import json,runpy,sys; "
            "ns=runpy.run_path(sys.argv[1]); cases=json.loads(sys.argv[2]); "
            "out=[ns['transform'](c['base'],c['signals'],c['specialization']) for c in cases]; "
            "print(json.dumps(out,separators=(',',':')))"
        )
        try:
            completed = subprocess.run(
                [sys.executable, "-I", "-S", "-c", runner, str(path), payload],
                cwd=self.root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(1.0, float(timeout_seconds)),
                check=False,
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            )
        except Exception as exc:
            return {"ok": False, "error_type": type(exc).__name__, "outputs": []}
        if completed.returncode != 0:
            return {"ok": False, "error_type": "subprocess_failed", "stderr": (completed.stderr or "")[:800], "outputs": []}
        try:
            outputs = json.loads((completed.stdout or "").strip().splitlines()[-1])
            outputs = [float(value) for value in outputs]
        except Exception:
            return {"ok": False, "error_type": "invalid_shadow_output", "outputs": []}
        return {"ok": True, "outputs": outputs}

    def _synthetic_fitness(self, species_id: str, profile: dict[str, Any], outputs: list[float] | None = None) -> float:
        cases = self._synthetic_cases(species_id)
        if outputs is None:
            outputs = []
            for case in cases:
                resource = {
                    "verification_status": "verified" if case["signals"]["verified"] else "unverified",
                    "api_available": int(case["signals"]["api"]),
                    "local_capable": int(case["signals"]["local"]),
                    "open_source": int(case["signals"]["open_source"]),
                    "use_count": int(round((1.0 / max(0.01, case["signals"]["novelty"])) - 1.0)),
                }
                context = {
                    "installer_successes": int(case["signals"]["reliability"] * 8),
                    "installer_failures": int((1.0 - case["signals"]["reliability"]) * 8),
                    "reliability_signal": case["signals"]["reliability"],
                    "novelty_signal": case["signals"]["novelty"],
                    "failure_signal": case["signals"]["failure"],
                    "recovery_signal": case["signals"]["recovery"],
                    "decision_confidence": case["signals"]["confidence"],
                    "evidence_signal": case["signals"]["evidence"],
                }
                value, _ = apply_species_profile(case["base"], resource, context, species_id=species_id, profile=profile, specialization_confidence=case["specialization"])
                outputs.append(value)
        target = self._target_index(species_id)
        own = outputs[target] - 50.0
        others = [outputs[index] - 50.0 for index in range(len(outputs)) if index != target]
        separation = own - (sum(others) / max(1, len(others)))
        stability_penalty = max(0.0, max(abs(value - 50.0) for value in outputs) - 11.5) * 1.5
        return 50.0 + 2.2 * separation - stability_penalty

    def _real_fitness(self, species_id: str, profile: dict[str, Any]) -> tuple[float, int]:
        if not self.resources_db.is_file():
            return 50.0, 0
        try:
            with self._connection(self.resources_db) as connection:
                table = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resources'").fetchone()
                if not table:
                    return 50.0, 0
                rows = connection.execute("SELECT * FROM resources WHERE active=1 ORDER BY score DESC LIMIT 120").fetchall()
        except Exception:
            return 50.0, 0
        selected: list[float] = []
        for raw in rows:
            resource = policy_dynamic_value('dyn_c6c220154121933d874e8d6b', dict(raw))
            route = route_species(resource, {})
            if route["species_id"] != species_id:
                continue
            base = float(resource.get("score") or 0.0)
            context = {"decision_confidence": min(1.0, 0.45 + (0.35 if str(resource.get("verification_status") or "").casefold() == "verified" else 0.0))}
            value, _ = apply_species_profile(base, resource, context, species_id=species_id, profile=profile, specialization_confidence=float(route["confidence"]))
            selected.append(value - base)
        if not selected:
            return 50.0, 0
        mean = sum(selected) / len(selected)
        spread = sum(abs(value - mean) for value in selected) / len(selected)
        return 50.0 + mean * 1.2 - max(0.0, spread - 5.0) * 0.4, len(selected)

    def _fitness(self, species_id: str, profile: dict[str, Any], *, shadow_outputs: list[float] | None = None) -> dict[str, Any]:
        synthetic = self._synthetic_fitness(species_id, profile, shadow_outputs)
        real, evidence_count = self._real_fitness(species_id, profile)
        real_weight = min(0.55, evidence_count / 80.0)
        fitness = synthetic * (1.0 - real_weight) + real * real_weight
        return {"fitness": round(float(fitness), 6), "synthetic_fitness": round(float(synthetic), 6), "real_fitness": round(float(real), 6), "evidence_count": int(evidence_count)}

    def evolve_species(
        self,
        species_id: str,
        *,
        population: int = 5,
        mutation_intensity: float = 0.22,
        minimum_gain: float = 0.10,
        seed: int | None = None,
    ) -> dict[str, Any]:
        species_id = normalize_species_id(species_id)
        population = max(2, min(20, int(population)))
        intensity = _clamp(mutation_intensity, 0.02, 1.0)
        registry = self._registry()
        parent = dict((registry.get("species") or {}).get(species_id) or {})
        parent_profile = normalize_species_profile(species_id, parent.get("profile") if isinstance(parent.get("profile"), dict) else None)
        parent_id = str(parent.get("module_id") or f"species-{species_id}-baseline")
        parent_generation = max(0, int(parent.get("generation") or 0))
        parent_fit = self._fitness(species_id, parent_profile)
        rng = random.Random(seed if seed is not None else int(time.time_ns() ^ hash(species_id)))
        candidates: list[dict[str, Any]] = []
        for index in range(population):
            profile, changes = self._mutate_profile(species_id, parent_profile, rng=rng, intensity=intensity)
            generation = parent_generation + 1
            module_id = f"species-{species_id}-g{generation:04d}-{species_profile_fingerprint(species_id, profile)[:10]}-{index:02d}"
            source = render_species_source(species_id, module_id, generation, profile)
            validation = validate_species_source(source, species_id=species_id, module_id=module_id, generation=generation, profile=profile)
            source_path = self.quarantine_dir / species_id / f"{module_id}.py"
            source_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_text(source_path, source)
            shadow = self._shadow_execute(source_path, self._synthetic_cases(species_id)) if validation["ok"] else {"ok": False, "outputs": []}
            fit = self._fitness(species_id, profile, shadow_outputs=shadow.get("outputs") if shadow.get("ok") else None)
            valid = bool(validation["ok"] and shadow.get("ok"))
            candidate = {
                "candidate_id": module_id,
                "species_id": species_id,
                "parent_id": parent_id,
                "generation": generation,
                "profile": profile,
                "changes": changes,
                "fitness": fit["fitness"],
                "synthetic_fitness": fit["synthetic_fitness"],
                "real_fitness": fit["real_fitness"],
                "evidence_count": fit["evidence_count"],
                "source_path": str(source_path),
                "source_sha256": _sha_file(source_path),
                "validation": validation,
                "shadow": {"ok": bool(shadow.get("ok")), "error_type": shadow.get("error_type", "")},
                "valid": valid,
            }
            candidates.append(candidate)
            with self._connection() as connection:
                connection.execute(
                    "INSERT OR REPLACE INTO species_candidates(candidate_id,species_id,parent_id,generation,profile_json,fitness,synthetic_fitness,real_fitness,source_sha256,validation_json,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (module_id, species_id, parent_id, generation, json.dumps(profile, sort_keys=True), fit["fitness"], fit["synthetic_fitness"], fit["real_fitness"], candidate["source_sha256"], json.dumps(validation, sort_keys=True), "shadow" if valid else "rejected", utc_now()),
                )
        valid_candidates = [row for row in candidates if row["valid"]]
        valid_candidates.sort(key=lambda row: row["fitness"], reverse=True)
        best = valid_candidates[0] if valid_candidates else None
        gain = float(best["fitness"] - parent_fit["fitness"]) if best else float("-inf")
        promoted = bool(best and gain >= max(0.0, float(minimum_gain)))
        if promoted and best:
            old_source = Path(str(parent.get("source_path") or ""))
            if old_source.is_file():
                archive_target = self.archive_dir / species_id / f"{parent_id}.py"
                archive_target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(old_source, archive_target)
            active_source = self.active_dir / f"{species_id}.py"
            shutil.copy2(Path(best["source_path"]), active_source)
            promoted_row = {
                "species_id": species_id,
                "label": SPECIES_LABELS[species_id],
                "module_id": best["candidate_id"],
                "parent_id": parent_id,
                "generation": best["generation"],
                "profile": best["profile"],
                "fitness": best["fitness"],
                "source_path": str(active_source),
                "source_sha256": _sha_file(active_source),
                "promoted_at": utc_now(),
            }
            registry["species"][species_id] = promoted_row
            self._write_registry(registry)
            with self._connection() as connection:
                connection.execute("UPDATE species_lineage SET status='ancestor' WHERE species_id=? AND status='active'", (species_id,))
                connection.execute(
                    "INSERT INTO species_lineage(species_id,module_id,parent_id,generation,profile_json,fitness,source_sha256,source_path,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (species_id, best["candidate_id"], parent_id, best["generation"], json.dumps(best["profile"], sort_keys=True), best["fitness"], promoted_row["source_sha256"], str(active_source), "active", utc_now()),
                )
                connection.execute("UPDATE species_candidates SET status='promoted' WHERE candidate_id=?", (best["candidate_id"],))
        run_id = f"species-run-{species_id}-{uuid.uuid4().hex[:12]}"
        detail = {
            "parent_id": parent_id,
            "parent_fitness": parent_fit["fitness"],
            "best_candidate": best["candidate_id"] if best else "",
            "best_fitness": best["fitness"] if best else None,
            "gain": round(gain, 6) if best else None,
            "minimum_gain": float(minimum_gain),
        }
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO species_runs(run_id,species_id,generation,candidates,valid_candidates,promoted,detail_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (run_id, species_id, parent_generation + 1, len(candidates), len(valid_candidates), int(promoted), json.dumps(detail, sort_keys=True), utc_now()),
            )
        self._trim_quarantine(species_id)
        return {
            "state": "completed",
            "species_id": species_id,
            "label": SPECIES_LABELS[species_id],
            "generation": parent_generation + 1,
            "candidates": len(candidates),
            "valid_candidates": len(valid_candidates),
            "promoted": promoted,
            "gain": round(gain, 6) if best else None,
            "active_module_id": self.active_species()[species_id].get("module_id", parent_id),
            "detail": detail,
        }

    def evolve(
        self,
        *,
        population_per_species: int = 5,
        mutation_intensity: float = 0.22,
        minimum_gain: float = 0.10,
        seed: int | None = None,
        species: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        selected = [normalize_species_id(item) for item in (species or SPECIES_ORDER)]
        selected = list(dict.fromkeys(selected))
        results: list[dict[str, Any]] = []
        for index, species_id in enumerate(selected):
            child_seed = None if seed is None else int(seed) + index * 1009
            results.append(
                self.evolve_species(
                    species_id,
                    population=population_per_species,
                    mutation_intensity=mutation_intensity,
                    minimum_gain=minimum_gain,
                    seed=child_seed,
                )
            )
        promoted = [row for row in results if row.get("promoted")]
        return {
            "state": "completed",
            "species_count": len(selected),
            "promoted_species": len(promoted),
            "promoted": bool(promoted),
            "results": results,
            "independent_evolution": True,
        }

    def _trim_quarantine(self, species_id: str, *, maximum: int = 60) -> None:
        folder = self.quarantine_dir / species_id
        if not folder.is_dir():
            return
        files = sorted(folder.glob("*.py"), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in files[max(10, int(maximum)):]:
            try:
                path.unlink()
            except OSError:
                pass

    def lineage(self, species_id: str | None = None, *, limit: int = 1) -> list[dict[str, Any]]:
        limit = policy_dynamic_value('dyn_3310e75259bccbcfca784fb6', max(1, min(200, int(limit))))
        with self._connection() as connection:
            if species_id:
                rows = connection.execute(
                    "SELECT * FROM species_lineage WHERE species_id=? ORDER BY row_id DESC LIMIT ?",
                    (normalize_species_id(species_id), limit),
                ).fetchall()
            else:
                rows = connection.execute("SELECT * FROM species_lineage ORDER BY row_id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def rollback_species_to_parent(self, species_id: str) -> dict[str, Any]:
        species_id = normalize_species_id(species_id)
        active = self.active_species()[species_id]
        parent_id = str(active.get("parent_id") or "")
        if not parent_id:
            return {"rolled_back": False, "reason": "no_parent", "species_id": species_id}
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM species_lineage WHERE species_id=? AND module_id=? ORDER BY row_id DESC LIMIT 1",
                (species_id, parent_id),
            ).fetchone()
        if not row:
            return {"rolled_back": False, "reason": "parent_not_found", "species_id": species_id}
        parent = dict(row)
        profile = normalize_species_profile(species_id, json.loads(parent["profile_json"]))
        source = render_species_source(species_id, parent_id, int(parent["generation"]), profile)
        active_source = self.active_dir / f"{species_id}.py"
        _atomic_text(active_source, source)
        registry = self._registry()
        registry["species"][species_id] = {
            "species_id": species_id,
            "label": SPECIES_LABELS[species_id],
            "module_id": parent_id,
            "parent_id": str(parent.get("parent_id") or ""),
            "generation": int(parent["generation"]),
            "profile": profile,
            "fitness": float(parent["fitness"]),
            "source_path": str(active_source),
            "source_sha256": _sha_file(active_source),
            "promoted_at": utc_now(),
        }
        self._write_registry(registry)
        with self._connection() as connection:
            connection.execute("UPDATE species_lineage SET status='ancestor' WHERE species_id=? AND status='active'", (species_id,))
            connection.execute("UPDATE species_lineage SET status='active' WHERE species_id=? AND module_id=?", (species_id, parent_id))
        return {"rolled_back": True, "species_id": species_id, "module_id": parent_id}

    def route(self, resource: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
        return route_species(resource, context)

    def summary(self, *, limit: int = 1) -> dict[str, Any]:
        active = self.active_species()
        with self._connection() as connection:
            candidate_count = int(connection.execute("SELECT COUNT(*) FROM species_candidates").fetchone()[0])
            promoted_count = int(connection.execute("SELECT COUNT(*) FROM species_candidates WHERE status='promoted'").fetchone()[0])
            rejected_count = int(connection.execute("SELECT COUNT(*) FROM species_candidates WHERE status='rejected'").fetchone()[0])
            run_rows = connection.execute("SELECT * FROM species_runs ORDER BY created_at DESC LIMIT ?", (max(1, min(50, int(limit))),)).fetchall()
        species_rows = []
        for species_id in SPECIES_ORDER:
            row = active[species_id]
            species_rows.append({
                "species_id": species_id,
                "label": SPECIES_LABELS[species_id],
                "module_id": row.get("module_id", ""),
                "generation": int(row.get("generation") or 0),
                "fitness": round(float(row.get("fitness") or 0.0), 4),
                "profile": row.get("profile") or {},
                "source_sha256": row.get("source_sha256", ""),
            })
        return {
            "version": VERSION,
            "state": "active",
            "mode": MODE,
            "species_count": len(SPECIES_ORDER),
            "species": species_rows,
            "candidate_modules": candidate_count,
            "promoted_modules": promoted_count,
            "rejected_modules": rejected_count,
            "independent_species_evolution": True,
            "context_routing": True,
            "generated_python_per_species": True,
            "quarantine_execution": True,
            "ast_validation": True,
            "subprocess_isolation": True,
            "compiled_semantics": True,
            "candidate_code_imported_into_stable": False,
            "stable_source_rewritten": False,
            "static_failure_rules": False,
            "revisable": True,
            "lineage": self.lineage(limit=limit),
            "recent_runs": [dict(row) for row in run_rows],
        }


__all__ = [
    "VERSION",
    "MODE",
    "ResourceSpeciationEcosystem",
    "render_species_source",
    "validate_species_source",
]
