from __future__ import annotations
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

from novelfinder.services.resource_module_runtime import (
    FORMULA_MODES,
    SELECTION_BIASES,
    MODULE_PROFILE_DEFAULTS,
    normalize_module_profile,
    module_profile_fingerprint,
)


VERSION = "1.0.1-resource-module-forge-r1.9"
MODE = "generated_python_modules_in_quarantine"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


from novelfinder.services.universal_supersession_ops_a112045 import file_sha256 as _a112045_file_sha256


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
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


def render_module_source(module_id: str, generation: int, profile: dict[str, Any]) -> str:
    """Render a mutation as a real Python module with a deliberately tiny API."""
    p = normalize_module_profile(profile)
    number = lambda key: format(float(p[key]), ".12g")
    mode = p["formula_mode"]
    lines = [
        "# NovelFinder generated strategy module - quarantine artifact",
        "# No imports, file I/O, network, eval, exec, reflection or Stable rewrite.",
        f"MODULE_ID = {module_id!r}",
        f"GENERATION = {int(generation)}",
        f"FORMULA_MODE = {mode!r}",
        f"SELECTION_BIAS = {p['selection_bias']!r}",
        "PROFILE = " + repr(p),
        "",
        "def transform(base, verified, capability, reliability, exploration, failure, recovery, confidence, novelty):",
        "    positive = (",
        f"        {number('verified_weight')} * verified",
        f"        + {number('capability_weight')} * capability",
        f"        + {number('reliability_weight')} * (reliability - 0.5) * 2.0",
        f"        + {number('exploration_weight')} * exploration",
        f"        + {number('recovery_weight')} * recovery",
        f"        + {number('confidence_weight')} * (confidence - 0.5) * 2.0",
        f"        + {number('novelty_weight')} * novelty",
        "    )",
        f"    negative = {number('failure_weight')} * failure",
        f"    interaction = {number('interaction_weight')} * verified * capability * max(0.15, confidence)",
    ]
    if mode == "confidence_gate":
        lines.extend([
            "    gate = 0.35 + 0.65 * confidence",
            "    delta = gate * (positive + interaction) - negative",
        ])
    elif mode == "robust_ratio":
        lines.extend([
            f"    robustness = {number('robustness')}",
            "    bounded_positive = positive / (1.0 + abs(positive) * robustness)",
            "    bounded_negative = negative / (1.0 + abs(negative) * robustness)",
            "    bounded_interaction = interaction / (1.0 + abs(interaction) * robustness)",
            "    delta = bounded_positive + bounded_interaction - bounded_negative",
        ])
    elif mode == "novelty_balance":
        lines.extend([
            "    established = reliability * (1.0 - novelty)",
            "    discovery = exploration * novelty",
            f"    delta = positive + interaction + {number('interaction_weight')} * (discovery - 0.35 * established) - negative",
        ])
    else:
        lines.append("    delta = positive + interaction - negative")
    lines.extend([
        f"    result = base + delta * {number('strength')}",
        "    return max(0.0, min(100.0, result))",
        "",
    ])
    return "\n".join(lines)


_FORBIDDEN_NODES = (
    ast.Import, ast.ImportFrom, ast.Attribute, ast.With, ast.AsyncWith,
    ast.ClassDef, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp,
    ast.GeneratorExp, ast.Await, ast.Yield, ast.YieldFrom, ast.Global,
    ast.Nonlocal, ast.Delete, ast.While, ast.For, ast.AsyncFor, ast.Try,
    ast.Raise,
)


def validate_generated_source(
    source: str,
    *,
    module_id: str,
    generation: int,
    profile: dict[str, Any],
) -> dict[str, Any]:
    expected = render_module_source(module_id, generation, profile)
    if source != expected:
        return {"ok": False, "reason": "source_not_exact_renderer_output"}
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        return {"ok": False, "reason": "syntax_error", "detail": str(exc)}
    for node in ast.walk(tree):
        if isinstance(node, _FORBIDDEN_NODES):
            return {"ok": False, "reason": "forbidden_ast", "node": type(node).__name__}
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in {"abs", "min", "max"}:
                return {"ok": False, "reason": "forbidden_call"}
        if isinstance(node, ast.Name) and node.id in {
            "open", "eval", "exec", "compile", "__import__", "globals", "locals",
            "getattr", "setattr", "delattr", "input", "breakpoint",
        }:
            return {"ok": False, "reason": "forbidden_name", "name": node.id}
    return {
        "ok": True,
        "source_sha256": _sha_bytes(source.encode("utf-8")),
        "ast_nodes": sum(1 for _ in ast.walk(tree)),
        "imports": 0,
        "file_io": 0,
        "network": 0,
    }


class ResourceModuleForge:
    """Creates Python strategy mutants, but keeps mutation outside Stable code.

    Candidate source is generated from a small deterministic renderer, checked
    with AST rules, executed in a separate isolated interpreter, benchmarked in
    shadow and only then compiled to an active data profile. The Stable process
    never imports mutable candidate source.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.forge_root = self.base / "module_forge"
        self.quarantine_dir = self.forge_root / "quarantine"
        self.active_dir = self.forge_root / "active"
        self.archive_dir = self.forge_root / "archive"
        self.active_path = self.base / "resource_module_active.json"
        self.database_path = self.base / "resource_module_forge.sqlite"
        for directory in (self.quarantine_dir, self.active_dir, self.archive_dir):
            directory.mkdir(parents=True, exist_ok=True)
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
                CREATE TABLE IF NOT EXISTS module_candidates(
                    module_id TEXT PRIMARY KEY,
                    generation INTEGER NOT NULL,
                    parent_id TEXT,
                    profile_json TEXT NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    formula_mode TEXT NOT NULL,
                    selection_bias TEXT NOT NULL,
                    fitness REAL NOT NULL DEFAULT 0,
                    synthetic_fitness REAL NOT NULL DEFAULT 0,
                    real_fitness REAL NOT NULL DEFAULT 0,
                    evidence_count INTEGER NOT NULL DEFAULT 0,
                    validation_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    promoted_at TEXT
                );
                CREATE TABLE IF NOT EXISTS module_forge_runs(
                    run_id TEXT PRIMARY KEY,
                    generation INTEGER NOT NULL,
                    parent_id TEXT NOT NULL,
                    parent_fitness REAL NOT NULL,
                    best_candidate_id TEXT,
                    best_fitness REAL NOT NULL,
                    promoted INTEGER NOT NULL,
                    candidates INTEGER NOT NULL,
                    valid_candidates INTEGER NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL,
                    detail_json TEXT NOT NULL
                );
                """
            )

    def _read_active_file(self) -> dict[str, Any]:
        if not self.active_path.is_file():
            return {}
        try:
            value = json.loads(self.active_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}
        return value if isinstance(value, dict) else {}

    def _write_active(self, record: dict[str, Any]) -> None:
        _atomic_json(self.active_path, record)

    def _bootstrap(self) -> None:
        current = self._read_active_file()
        if current.get("module_id") and isinstance(current.get("profile"), dict):
            return
        module_id = "module-baseline-r19"
        profile = normalize_module_profile(MODULE_PROFILE_DEFAULTS)
        source = render_module_source(module_id, 0, profile)
        validation = validate_generated_source(source, module_id=module_id, generation=0, profile=profile)
        if not validation.get("ok"):
            raise RuntimeError("baseline module renderer failed validation")
        source_path = self.active_dir / f"{module_id}.py"
        _atomic_text(source_path, source)
        fitness = self._fitness(profile)
        now = utc_now()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO module_candidates(
                    module_id,generation,parent_id,profile_json,source_sha256,source_path,
                    formula_mode,selection_bias,fitness,synthetic_fitness,real_fitness,
                    evidence_count,validation_json,status,created_at,promoted_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    module_id, 0, None, json.dumps(profile, sort_keys=True),
                    str(validation["source_sha256"]), str(source_path),
                    profile["formula_mode"], profile["selection_bias"],
                    fitness["fitness"], fitness["synthetic_fitness"], fitness["real_fitness"],
                    fitness["evidence_count"], json.dumps(validation, sort_keys=True),
                    "active", now, now,
                ),
            )
        self._write_active({
            "version": VERSION,
            "module_id": module_id,
            "parent_id": None,
            "generation": 0,
            "profile": profile,
            "profile_fingerprint": module_profile_fingerprint(profile),
            "source_path": str(source_path),
            "source_sha256": str(validation["source_sha256"]),
            "fitness": fitness["fitness"],
            "synthetic_fitness": fitness["synthetic_fitness"],
            "real_fitness": fitness["real_fitness"],
            "evidence_count": fitness["evidence_count"],
            "compiled_semantics": True,
            "candidate_code_imported_into_stable": False,
            "promoted_at": now,
        })

    def active(self) -> dict[str, Any]:
        value = self._read_active_file()
        profile = normalize_module_profile(value.get("profile") if isinstance(value.get("profile"), dict) else None)
        return {
            **value,
            "module_id": str(value.get("module_id") or "module-baseline-r19"),
            "generation": max(0, int(value.get("generation") or 0)),
            "profile": profile,
            "profile_fingerprint": module_profile_fingerprint(profile),
            "compiled_semantics": True,
            "candidate_code_imported_into_stable": False,
        }

    def active_profile(self) -> dict[str, Any]:
        return dict(self.active()["profile"])

    def _mutate_profile(self, parent: dict[str, Any], *, rng: random.Random, intensity: float) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        source = normalize_module_profile(parent)
        child = dict(source)
        changes: list[dict[str, Any]] = []
        intensity = _clamp(intensity, 0.02, 1.0)
        numeric = [key for key in MODULE_PROFILE_DEFAULTS if key not in {"formula_mode", "selection_bias"}]
        mutation_count = max(1, min(len(numeric), int(round(1 + intensity * 5))))
        for key in rng.sample(numeric, mutation_count):
            before = float(child[key])
            scale = max(0.08, abs(before) * 0.18, abs(float(MODULE_PROFILE_DEFAULTS[key])) * 0.12)
            after = before + rng.gauss(0.0, scale * (0.35 + intensity))
            child[key] = after
        if rng.random() < min(0.92, 0.25 + intensity):
            options = [item for item in FORMULA_MODES if item != child["formula_mode"]]
            if options:
                child["formula_mode"] = rng.choice(options)
        if rng.random() < min(0.80, 0.18 + intensity * 0.75):
            options = [item for item in SELECTION_BIASES if item != child["selection_bias"]]
            if options:
                child["selection_bias"] = rng.choice(options)
        child = normalize_module_profile(child)
        for key in child:
            if child[key] != source[key]:
                changes.append({"field": key, "before": source[key], "after": child[key]})
        return child, changes

    def _synthetic_cases(self) -> list[dict[str, float]]:
        return [
            {"base": 54.0, "verified": 1.0, "capability": 0.90, "reliability": 0.84, "exploration": 0.18, "failure": 0.0, "recovery": 0.0, "confidence": 0.90, "novelty": 0.10},
            {"base": 58.0, "verified": 0.0, "capability": 0.25, "reliability": 0.42, "exploration": 0.15, "failure": 1.0, "recovery": 0.0, "confidence": 0.45, "novelty": 0.15},
            {"base": 44.0, "verified": 0.0, "capability": 0.55, "reliability": 0.50, "exploration": 1.0, "failure": 0.0, "recovery": 0.0, "confidence": 0.55, "novelty": 1.0},
            {"base": 49.0, "verified": 1.0, "capability": 0.70, "reliability": 0.58, "exploration": 0.35, "failure": 0.25, "recovery": 1.0, "confidence": 0.72, "novelty": 0.35},
            {"base": 55.0, "verified": 0.0, "capability": 0.10, "reliability": 0.50, "exploration": 0.10, "failure": 0.0, "recovery": 0.0, "confidence": 0.25, "novelty": 0.25},
            {"base": 50.0, "verified": 1.0, "capability": 0.80, "reliability": 0.96, "exploration": 0.05, "failure": 0.0, "recovery": 0.0, "confidence": 0.94, "novelty": 0.0},
        ]

    def _shadow_execute(self, path: Path, cases: list[dict[str, float]], *, timeout_seconds: float = 2.0) -> dict[str, Any]:
        harness = (
            "import json,runpy,sys; "
            "ns=runpy.run_path(sys.argv[1],run_name='__novelfinder_shadow__'); "
            "fn=ns.get('transform'); "
            "data=json.loads(sys.stdin.read()); "
            "out=[fn(**row) for row in data]; "
            "sys.stdout.write(json.dumps(out,separators=(',',':')))"
        )
        command = [sys.executable, "-I", "-S", "-c", harness, str(path)]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
        started = time.time()
        try:
            completed = subprocess.run(
                command,
                input=json.dumps(cases, separators=(",", ":")),
                text=True,
                encoding="utf-8",
                errors="replace",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=max(0.5, float(timeout_seconds)),
                cwd=str(path.parent),
                close_fds=True,
                creationflags=flags,
                env={**os.environ, "PYTHONNOUSERSITE": "1", "PYTHONHASHSEED": "0", "PYTHONIOENCODING": "utf-8"},
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "reason": "timeout", "seconds": round(time.time() - started, 4)}
        if completed.returncode != 0:
            return {
                "ok": False,
                "reason": "subprocess_failed",
                "returncode": completed.returncode,
                "stderr": completed.stderr[-1000:],
                "seconds": round(time.time() - started, 4),
            }
        try:
            values = json.loads(completed.stdout)
            outputs = [float(value) for value in values]
        except Exception as exc:
            return {"ok": False, "reason": "invalid_output", "detail": type(exc).__name__}
        if len(outputs) != len(cases) or any(not (0.0 <= value <= 100.0) for value in outputs):
            return {"ok": False, "reason": "output_out_of_contract"}
        return {"ok": True, "outputs": outputs, "seconds": round(time.time() - started, 4)}

    def _synthetic_fitness(self, profile: dict[str, Any], outputs: list[float] | None = None) -> dict[str, Any]:
        cases = self._synthetic_cases()
        if outputs is None:
            module_id = "fitness-preview"
            source = render_module_source(module_id, 0, profile)
            temporary = self.quarantine_dir / f".{uuid.uuid4().hex}.preview.py"
            try:
                _atomic_text(temporary, source)
                result = self._shadow_execute(temporary, cases)
            finally:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
            if not result.get("ok"):
                return {"fitness": 0.0, "minimum_metric": 0.0, "metrics": {"shadow": 0.0}}
            outputs = list(result["outputs"])
        good_verified, recent_failure, fresh, recovered, weak, established = outputs
        metrics = {
            "verified_above_weak": _clamp(50.0 + (good_verified - weak) * 4.0, 0.0, 100.0),
            "failure_suppressed": _clamp(50.0 + (weak - recent_failure) * 4.0, 0.0, 100.0),
            "fresh_exploration": _clamp(50.0 + (fresh - 44.0) * 4.0, 0.0, 100.0),
            "recovery": _clamp(50.0 + (recovered - recent_failure) * 3.0, 0.0, 100.0),
            "reliable_established": _clamp(50.0 + (established - 50.0) * 4.0, 0.0, 100.0),
            "bounded": 100.0 if all(0.0 <= value <= 100.0 for value in outputs) else 0.0,
        }
        fitness = sum(metrics.values()) / len(metrics)
        return {
            "fitness": round(fitness, 6),
            "minimum_metric": round(min(metrics.values()), 6),
            "metrics": {key: round(value, 6) for key, value in metrics.items()},
        }

    def _real_fitness(self, profile: dict[str, Any]) -> dict[str, Any]:
        try:
            from novelfinder.services.resource_decision_engine import ResourceDecisionEngine
            from novelfinder.services.resource_evolution_chamber import ResourceEvolutionChamber
            from novelfinder.services.resource_structural_evolution import ResourceStructuralEvolutionChamber
            genome = ResourceEvolutionChamber(self.root).active_genome()
            strategy = ResourceStructuralEvolutionChamber(self.root).active_strategy()
            preview = ResourceDecisionEngine(self.root).preview(
                maximum=200,
                failure_half_life_hours=24.0,
                exploration_weight=1.0,
                genome=genome,
                strategy=strategy,
                module_profile=profile,
            )
        except Exception:
            return {"fitness": 50.0, "evidence_count": 0, "metrics": {"unavailable": 50.0}}
        rows = list(preview.get("top") or [])
        if not rows:
            return {"fitness": 50.0, "evidence_count": 0, "metrics": {"empty": 50.0}}
        points: list[float] = []
        evidence_count = 0
        for item in rows:
            score = float(item.get("adaptive_score") or 0.0)
            if str(item.get("verification_status") or "") == "verified":
                points.append(_clamp(55.0 + (score - 55.0) * 1.2, 0.0, 100.0))
                evidence_count += 1
            recent = int(item.get("recent_failure_cases") or 0)
            if recent:
                points.append(_clamp(65.0 - max(0.0, score - 45.0) * 1.2, 0.0, 100.0))
                evidence_count += recent
            successes = int(item.get("installer_successes") or 0)
            failures = int(item.get("installer_failures") or 0)
            total = successes + failures
            if total:
                observed = successes / total
                expected = score / 100.0
                points.append(_clamp((1.0 - abs(observed - expected)) * 100.0, 0.0, 100.0))
                evidence_count += min(5, total)
            if int(item.get("use_count") or 0) == 0:
                points.append(_clamp(50.0 + max(0.0, score - 45.0), 0.0, 100.0))
                evidence_count += 1
        if not points:
            return {"fitness": 50.0, "evidence_count": 0, "metrics": {"neutral": 50.0}}
        return {
            "fitness": round(sum(points) / len(points), 6),
            "evidence_count": int(evidence_count),
            "metrics": {"observations": len(points)},
        }

    def _fitness(self, profile: dict[str, Any], *, shadow_outputs: list[float] | None = None) -> dict[str, Any]:
        synthetic = self._synthetic_fitness(profile, shadow_outputs)
        real = self._real_fitness(profile)
        synthetic_score = float(synthetic["fitness"])
        real_score = float(real["fitness"])
        evidence = int(real.get("evidence_count") or 0)
        real_weight = min(0.45, 0.12 + min(1.0, evidence / 30.0) * 0.33)
        combined = synthetic_score * (1.0 - real_weight) + real_score * real_weight
        if float(synthetic.get("minimum_metric") or 0.0) < 20.0:
            combined -= 8.0
        return {
            "fitness": round(_clamp(combined, 0.0, 100.0), 6),
            "synthetic_fitness": round(synthetic_score, 6),
            "real_fitness": round(real_score, 6),
            "evidence_count": evidence,
            "synthetic": synthetic,
            "real": real,
        }

    def _store_candidate(
        self,
        *,
        module_id: str,
        generation: int,
        parent_id: str,
        profile: dict[str, Any],
        source_path: Path,
        validation: dict[str, Any],
        fitness: dict[str, Any],
        status: str,
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO module_candidates(
                    module_id,generation,parent_id,profile_json,source_sha256,source_path,
                    formula_mode,selection_bias,fitness,synthetic_fitness,real_fitness,
                    evidence_count,validation_json,status,created_at,promoted_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    module_id, generation, parent_id,
                    json.dumps(normalize_module_profile(profile), sort_keys=True),
                    str(validation.get("source_sha256") or _a112045_file_sha256(source_path)),
                    str(source_path), str(profile["formula_mode"]), str(profile["selection_bias"]),
                    float(fitness["fitness"]), float(fitness["synthetic_fitness"]), float(fitness["real_fitness"]),
                    int(fitness["evidence_count"]), json.dumps(validation, sort_keys=True),
                    status, utc_now(), None,
                ),
            )

    def evolve(
        self,
        *,
        population: int = 8,
        mutation_intensity: float = 0.26,
        minimum_gain: float = 0.15,
        seed: int | None = None,
    ) -> dict[str, Any]:
        started = utc_now()
        parent = self.active()
        parent_profile = normalize_module_profile(parent.get("profile"))
        parent_id = str(parent.get("module_id"))
        generation = int(parent.get("generation") or 0) + 1
        parent_fitness = self._fitness(parent_profile)
        population = max(3, min(30, int(population)))
        rng = random.Random(seed if seed is not None else time.time_ns())
        candidates: list[dict[str, Any]] = []
        valid_count = 0

        for index in range(population):
            profile, mutations = self._mutate_profile(parent_profile, rng=rng, intensity=mutation_intensity)
            module_id = f"module-g{generation:04d}-{index:02d}-{module_profile_fingerprint(profile)[:10]}"
            source = render_module_source(module_id, generation, profile)
            validation = validate_generated_source(source, module_id=module_id, generation=generation, profile=profile)
            path = self.quarantine_dir / f"{module_id}.py"
            _atomic_text(path, source)
            if validation.get("ok"):
                shadow = self._shadow_execute(path, self._synthetic_cases())
            else:
                shadow = {"ok": False, "reason": "static_validation_failed"}
            validation = {**validation, "shadow": {key: value for key, value in shadow.items() if key != "outputs"}}
            if shadow.get("ok"):
                valid_count += 1
                fitness = self._fitness(profile, shadow_outputs=list(shadow["outputs"]))
                status = "shadow"
            else:
                fitness = {"fitness": 0.0, "synthetic_fitness": 0.0, "real_fitness": 0.0, "evidence_count": 0}
                status = "rejected"
            self._store_candidate(
                module_id=module_id,
                generation=generation,
                parent_id=parent_id,
                profile=profile,
                source_path=path,
                validation=validation,
                fitness=fitness,
                status=status,
            )
            candidates.append({
                "module_id": module_id,
                "generation": generation,
                "profile": profile,
                "mutations": mutations,
                "source_path": str(path),
                "source_sha256": str(validation.get("source_sha256") or ""),
                "validation": validation,
                **fitness,
                "status": status,
            })

        valid = [item for item in candidates if item["status"] == "shadow"]
        valid.sort(key=lambda item: (float(item["fitness"]), float(item["synthetic_fitness"])), reverse=True)
        best = valid[0] if valid else None
        gain = (float(best["fitness"]) - float(parent_fitness["fitness"])) if best else -float(parent_fitness["fitness"])
        promoted = bool(best and gain >= max(0.0, float(minimum_gain)))

        if promoted and best is not None:
            active_source = self.active_dir / f"{best['module_id']}.py"
            shutil.copy2(Path(best["source_path"]), active_source)
            if _a112045_file_sha256(active_source) != best["source_sha256"]:
                raise RuntimeError("promoted module copy hash mismatch")
            previous_path = Path(str(parent.get("source_path") or ""))
            if previous_path.is_file() and previous_path.parent == self.active_dir:
                archive_path = self.archive_dir / previous_path.name
                try:
                    shutil.copy2(previous_path, archive_path)
                except OSError:
                    pass
            now = utc_now()
            self._write_active({
                "version": VERSION,
                "module_id": best["module_id"],
                "parent_id": parent_id,
                "generation": generation,
                "profile": best["profile"],
                "profile_fingerprint": module_profile_fingerprint(best["profile"]),
                "source_path": str(active_source),
                "source_sha256": best["source_sha256"],
                "fitness": best["fitness"],
                "synthetic_fitness": best["synthetic_fitness"],
                "real_fitness": best["real_fitness"],
                "evidence_count": best["evidence_count"],
                "compiled_semantics": True,
                "candidate_code_imported_into_stable": False,
                "promoted_at": now,
                "mutations": best["mutations"],
            })
            with self._connection() as connection:
                connection.execute("UPDATE module_candidates SET status='ancestor' WHERE module_id=?", (parent_id,))
                connection.execute("UPDATE module_candidates SET status='active',promoted_at=? WHERE module_id=?", (now, best["module_id"]))

        run_id = "module-run-" + uuid.uuid4().hex
        finished = utc_now()
        detail = {
            "minimum_gain": float(minimum_gain),
            "mutation_intensity": float(mutation_intensity),
            "gain": round(gain, 6),
            "generated_python_modules": True,
            "quarantine_execution": True,
            "stable_imports_mutable_code": False,
            "best": best,
        }
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO module_forge_runs(
                    run_id,generation,parent_id,parent_fitness,best_candidate_id,best_fitness,
                    promoted,candidates,valid_candidates,started_at,finished_at,detail_json
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    run_id, generation, parent_id, float(parent_fitness["fitness"]),
                    str(best["module_id"]) if best else None,
                    float(best["fitness"]) if best else 0.0,
                    int(promoted), population, valid_count, started, finished,
                    json.dumps(detail, ensure_ascii=False, sort_keys=True),
                ),
            )
        self._trim_quarantine(maximum=80)
        return {
            "state": "promoted" if promoted else "shadow_only",
            "promoted": promoted,
            "generation": generation,
            "parent_id": parent_id,
            "parent_fitness": parent_fitness["fitness"],
            "best_candidate_id": best["module_id"] if best else None,
            "best_fitness": best["fitness"] if best else 0.0,
            "gain": round(gain, 6),
            "candidates": population,
            "valid_candidates": valid_count,
            "rejected_candidates": population - valid_count,
            "generated_python_modules": True,
            "quarantine_execution": True,
            "stable_source_rewritten": False,
            "candidate_code_imported_into_stable": False,
        }

    def _trim_quarantine(self, *, maximum: int = 80) -> None:
        files = sorted(self.quarantine_dir.glob("module-*.py"), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in files[max(10, int(maximum)):]:
            try:
                path.unlink()
            except OSError:
                pass

    def lineage(self, *, limit: int = 1) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM module_candidates WHERE status IN ('active','ancestor','rolled_back') ORDER BY generation DESC,created_at DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            ).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            try:
                item["profile"] = json.loads(item.pop("profile_json"))
            except Exception:
                item["profile"] = {}
            try:
                item["validation"] = json.loads(item.pop("validation_json"))
            except Exception:
                item["validation"] = {}
            output.append(item)
        return output

    def rollback_to_parent(self) -> dict[str, Any]:
        current = self.active()
        parent_id = str(current.get("parent_id") or "")
        if not parent_id:
            return {"state": "no_parent", "rolled_back": False}
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM module_candidates WHERE module_id=?", (parent_id,)).fetchone()
        if row is None:
            return {"state": "parent_missing", "rolled_back": False}
        item = dict(row)
        profile = normalize_module_profile(json.loads(item["profile_json"]))
        generation = int(item["generation"])
        source = render_module_source(parent_id, generation, profile)
        validation = validate_generated_source(source, module_id=parent_id, generation=generation, profile=profile)
        if not validation.get("ok"):
            return {"state": "parent_invalid", "rolled_back": False}
        source_path = self.active_dir / f"{parent_id}.py"
        _atomic_text(source_path, source)
        now = utc_now()
        self._write_active({
            "version": VERSION,
            "module_id": parent_id,
            "parent_id": item.get("parent_id"),
            "generation": generation,
            "profile": profile,
            "profile_fingerprint": module_profile_fingerprint(profile),
            "source_path": str(source_path),
            "source_sha256": validation["source_sha256"],
            "fitness": float(item.get("fitness") or 0.0),
            "synthetic_fitness": float(item.get("synthetic_fitness") or 0.0),
            "real_fitness": float(item.get("real_fitness") or 0.0),
            "evidence_count": int(item.get("evidence_count") or 0),
            "compiled_semantics": True,
            "candidate_code_imported_into_stable": False,
            "promoted_at": now,
        })
        with self._connection() as connection:
            connection.execute("UPDATE module_candidates SET status='rolled_back' WHERE module_id=?", (str(current.get("module_id")),))
            connection.execute("UPDATE module_candidates SET status='active',promoted_at=? WHERE module_id=?", (now, parent_id))
        return {"state": "rolled_back", "rolled_back": True, "active_module_id": parent_id, "generation": generation}

    def summary(self, *, limit: int = 50) -> dict[str, Any]:
        active = self.active()
        with self._connection() as connection:
            run = connection.execute("SELECT * FROM module_forge_runs ORDER BY finished_at DESC LIMIT 1").fetchone()
            promoted_count = connection.execute("SELECT COUNT(*) FROM module_candidates WHERE promoted_at IS NOT NULL AND generation>0").fetchone()[0]
            total_candidates = connection.execute("SELECT COUNT(*) FROM module_candidates WHERE generation>0").fetchone()[0]
            rejected = connection.execute("SELECT COUNT(*) FROM module_candidates WHERE status='rejected'").fetchone()[0]
        last_run = dict(run) if run is not None else {}
        if last_run:
            try:
                last_run["detail"] = json.loads(last_run.pop("detail_json"))
            except Exception:
                last_run["detail"] = {}
        source_path = Path(str(active.get("source_path") or ""))
        source_preview = ""
        if source_path.is_file():
            try:
                source_preview = source_path.read_text(encoding="utf-8")[:6000]
            except Exception:
                source_preview = ""
        return {
            "version": VERSION,
            "mode": MODE,
            "state": "active",
            "active_module_id": active.get("module_id"),
            "generation": int(active.get("generation") or 0),
            "parent_id": active.get("parent_id"),
            "fitness": float(active.get("fitness") or 0.0),
            "synthetic_fitness": float(active.get("synthetic_fitness") or 0.0),
            "real_fitness": float(active.get("real_fitness") or 0.0),
            "evidence_count": int(active.get("evidence_count") or 0),
            "profile": active.get("profile") or normalize_module_profile(),
            "profile_fingerprint": active.get("profile_fingerprint"),
            "source_path": active.get("source_path"),
            "source_sha256": active.get("source_sha256"),
            "source_preview": source_preview,
            "promoted_modules": int(promoted_count),
            "candidate_modules": int(total_candidates),
            "rejected_modules": int(rejected),
            "last_run": last_run,
            "lineage": self.lineage(limit=limit),
            "generated_python_modules": True,
            "quarantine_execution": True,
            "ast_validation": True,
            "subprocess_isolation": True,
            "compiled_semantics": True,
            "candidate_code_imported_into_stable": False,
            "stable_source_rewritten": False,
            "automatic_core_rewrite": False,
        }


__all__ = [
    "VERSION",
    "MODE",
    "ResourceModuleForge",
    "render_module_source",
    "validate_generated_source",
]
