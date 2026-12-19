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
import math
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid

from novelfinder.services.resource_speciation_runtime import (
    PROFILE_BOUNDS,
    SPECIES_LABELS,
    SPECIES_ORDER,
    apply_species_profile,
    load_active_species_profile,
    normalize_species_profile,
    route_species,
)


VERSION = "1.0.1-resource-adaptive-speciation-r2.4-ecological-selection"
MODE = "niche_driven_emergent_species_birth"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _slug(value: Any) -> str:
    text = re.sub(r"[^a-z0-9]+", "_", str(value or "").casefold()).strip("_")
    return text[:48] or "niche"


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


from novelfinder.services.universal_supersession_ops_a112045 import file_sha256 as _a112045_file_sha256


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


def _canonical_parents(primary: str, secondary: str) -> tuple[str, str]:
    if primary not in SPECIES_ORDER:
        primary = "discovery_search"
    if secondary not in SPECIES_ORDER or secondary == primary:
        secondary = next(item for item in SPECIES_ORDER if item != primary)
    return primary, secondary


def _profile_normalize(anchor_species: str, value: dict[str, Any]) -> dict[str, float]:
    return normalize_species_profile(anchor_species, value)


def niche_from_context(resource: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    context = dict(context or {})
    route = route_species(resource, context)
    scores = {sid: max(0.0, float((route.get("scores") or {}).get(sid) or 0.0)) for sid in SPECIES_ORDER}
    ordered = sorted(SPECIES_ORDER, key=lambda sid: (-scores[sid], SPECIES_ORDER.index(sid)))
    primary, secondary = _canonical_parents(ordered[0], ordered[1])
    max_score = max(1.0, scores[primary])
    secondary_ratio = _clamp(scores[secondary] / max_score, 0.0, 1.0)
    category = _slug(resource.get("category") or resource.get("free_type") or "mixed")
    flags = {
        "api": int(bool(resource.get("api_available"))),
        "local": int(bool(resource.get("local_capable"))),
        "open_source": int(bool(resource.get("open_source"))),
        "failure": int(float(context.get("failure_signal") or 0.0) > 0.0 or int(context.get("matched_failure_cases") or 0) > 0),
        "recovery": int(float(context.get("recovery_signal") or 0.0) > 0.0),
        "verified": int(str(resource.get("verification_status") or "").casefold() == "verified"),
    }
    signature_payload = {
        "parents": [primary, secondary],
        "category": category,
        "flags": flags,
    }
    signature = _sha_bytes(json.dumps(signature_payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))[:16]
    evidence_strength = _clamp(
        0.45 * secondary_ratio
        + 0.35 * (1.0 - float(route.get("confidence") or 0.45))
        + 0.20 * min(1.0, sum(flags.values()) / 3.0),
        0.0,
        1.0,
    )
    return {
        "niche_signature": signature,
        "primary_species": primary,
        "secondary_species": secondary,
        "primary_label": SPECIES_LABELS[primary],
        "secondary_label": SPECIES_LABELS[secondary],
        "category": category,
        "flags": flags,
        "route_confidence": round(float(route.get("confidence") or 0.0), 6),
        "secondary_ratio": round(secondary_ratio, 6),
        "evidence_strength": round(evidence_strength, 6),
        "route_scores": scores,
        "revisable": True,
    }


def blend_profiles(
    primary_species: str,
    primary_profile: dict[str, Any],
    secondary_species: str,
    secondary_profile: dict[str, Any],
    *,
    primary_share: float = 0.58,
    mutation_intensity: float = 0.08,
    rng: random.Random | None = None,
) -> dict[str, float]:
    primary_species, secondary_species = _canonical_parents(primary_species, secondary_species)
    left = _profile_normalize(primary_species, primary_profile)
    right = _profile_normalize(secondary_species, secondary_profile)
    share = _clamp(primary_share, 0.25, 0.80)
    intensity = _clamp(mutation_intensity, 0.0, 0.35)
    rng = rng or random.Random()
    child: dict[str, float] = {}
    for key, bounds in PROFILE_BOUNDS.items():
        raw = share * float(left[key]) + (1.0 - share) * float(right[key])
        span = float(bounds[1]) - float(bounds[0])
        raw += rng.uniform(-1.0, 1.0) * span * intensity
        child[key] = _clamp(raw, float(bounds[0]), float(bounds[1]))
    # A newborn specialist must have enough expression to differ from a passive blend.
    child["strength"] = _clamp(max(0.08, child["strength"]), *PROFILE_BOUNDS["strength"])
    child["specialization_weight"] = _clamp(
        max(child["specialization_weight"], 3.0), *PROFILE_BOUNDS["specialization_weight"]
    )
    return _profile_normalize(primary_species, child)


def render_emergent_source(
    emergent_id: str,
    generation: int,
    parents: tuple[str, str],
    niche_signature: str,
    profile: dict[str, Any],
) -> str:
    primary, secondary = _canonical_parents(*parents)
    p = _profile_normalize(primary, profile)
    return f'''EMERGENT_SPECIES_ID = {str(emergent_id)!r}\nGENERATION = {int(generation)}\nPARENT_SPECIES = {(primary, secondary)!r}\nNICHE_SIGNATURE = {str(niche_signature)!r}\nPROFILE = {p!r}\n\ndef transform(base, signals, specialization):\n    p = PROFILE\n    verified = max(0.0, min(1.0, float(signals.get("verified", 0.0))))\n    api = max(0.0, min(1.0, float(signals.get("api", 0.0))))\n    local = max(0.0, min(1.0, float(signals.get("local", 0.0))))\n    open_source = max(0.0, min(1.0, float(signals.get("open_source", 0.0))))\n    novelty = max(0.0, min(1.0, float(signals.get("novelty", 0.0))))\n    reliability = max(0.0, min(1.0, float(signals.get("reliability", 0.5))))\n    failure = max(0.0, min(1.0, float(signals.get("failure", 0.0))))\n    recovery = max(0.0, min(1.0, float(signals.get("recovery", 0.0))))\n    confidence = max(0.0, min(1.0, float(signals.get("confidence", 0.0))))\n    evidence = max(0.0, min(1.0, float(signals.get("evidence", confidence))))\n    specialization = max(0.0, min(1.0, float(specialization)))\n    diversity = novelty * (1.0 - 0.35 * failure)\n    positive = (\n        p["verification_weight"] * verified\n        + p["api_weight"] * api\n        + p["local_weight"] * local\n        + p["open_source_weight"] * open_source\n        + p["novelty_weight"] * novelty\n        + p["reliability_weight"] * (reliability - 0.5) * 2.0\n        + p["recovery_weight"] * recovery\n        + p["confidence_weight"] * (confidence - 0.5) * 2.0\n        + p["evidence_weight"] * (evidence - 0.5) * 2.0\n        + p["specialization_weight"] * specialization\n        + p["diversity_weight"] * diversity\n    )\n    negative = p["failure_weight"] * failure\n    delta = (positive - negative) * p["strength"]\n    delta = max(-12.0, min(12.0, delta))\n    return max(0.0, min(100.0, float(base) + delta))\n'''


def validate_emergent_source(
    source: str,
    *,
    emergent_id: str,
    generation: int,
    parents: tuple[str, str],
    niche_signature: str,
    profile: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        return {"ok": False, "errors": [f"syntax:{exc.msg}"], "imports": 0}
    imports = sum(isinstance(node, (ast.Import, ast.ImportFrom)) for node in ast.walk(tree))
    if imports:
        errors.append("imports_not_allowed")
    function_names = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
    if function_names != ["transform"]:
        errors.append("exact_transform_contract_required")
    blocked_names = {"open", "exec", "eval", "compile", "__import__", "input", "globals", "locals", "getattr", "setattr", "delattr", "breakpoint"}
    blocked_attrs = {"system", "popen", "spawn", "socket", "connect", "unlink", "remove", "rmdir", "write_text", "write_bytes"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in blocked_names:
                errors.append(f"blocked_call:{node.func.id}")
            if isinstance(node.func, ast.Attribute) and node.func.attr in blocked_attrs:
                errors.append(f"blocked_attr:{node.func.attr}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            errors.append("dunder_attribute_not_allowed")
        if isinstance(node, (ast.While, ast.AsyncFunctionDef, ast.ClassDef, ast.With, ast.AsyncWith, ast.Try, ast.Raise, ast.Yield, ast.YieldFrom, ast.Await, ast.Global, ast.Nonlocal)):
            errors.append(f"node_not_allowed:{type(node).__name__}")
    expected = render_emergent_source(emergent_id, generation, parents, niche_signature, profile)
    if source != expected:
        errors.append("source_not_equal_to_stable_renderer")
    return {
        "ok": not errors,
        "errors": sorted(set(errors)),
        "imports": int(imports),
        "source_sha256": _sha_bytes(source.encode("utf-8")),
    }


class ResourceAdaptiveSpeciation:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "free_resource_hunter"
        self.base.mkdir(parents=True, exist_ok=True)
        self.species_dir = self.base / "adaptive_speciation"
        self.quarantine_dir = self.species_dir / "quarantine"
        self.active_dir = self.species_dir / "active"
        self.archive_dir = self.species_dir / "archive"
        for path in (self.quarantine_dir, self.active_dir, self.archive_dir):
            path.mkdir(parents=True, exist_ok=True)
        self.database_path = self.base / "resource_adaptive_speciation.sqlite"
        self.registry_path = self.base / "resource_emergent_species_active.json"
        self.resources_db = policy_dynamic_value('dyn_b0b4a08524d2ddc9cb6f744b', self.base / "resources.sqlite")
        self._initialize()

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
                CREATE TABLE IF NOT EXISTS emergent_lineage(
                    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    emergent_id TEXT NOT NULL,
                    module_id TEXT NOT NULL,
                    parent_module_id TEXT NOT NULL DEFAULT '',
                    primary_species TEXT NOT NULL,
                    secondary_species TEXT NOT NULL,
                    niche_signature TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    profile_json TEXT NOT NULL,
                    fitness REAL NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_emergent_lineage ON emergent_lineage(emergent_id,generation DESC,row_id DESC);
                CREATE TABLE IF NOT EXISTS emergent_candidates(
                    candidate_id TEXT PRIMARY KEY,
                    emergent_id TEXT NOT NULL,
                    niche_signature TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    profile_json TEXT NOT NULL,
                    fitness REAL NOT NULL,
                    parent_fitness REAL NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    validation_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS niche_runs(
                    run_id TEXT PRIMARY KEY,
                    niche_signature TEXT NOT NULL,
                    emergent_id TEXT NOT NULL,
                    candidates INTEGER NOT NULL,
                    valid_candidates INTEGER NOT NULL,
                    promoted INTEGER NOT NULL,
                    detail_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _registry(self) -> dict[str, Any]:
        if not self.registry_path.is_file():
            return {"version": VERSION, "species": {}}
        try:
            value = json.loads(self.registry_path.read_text(encoding="utf-8-sig"))
        except Exception:
            value = {}
        species = value.get("species") if isinstance(value, dict) and isinstance(value.get("species"), dict) else {}
        return {"version": VERSION, "species": species}

    def _write_registry(self, registry: dict[str, Any]) -> None:
        value = {"version": VERSION, "updated_at": utc_now(), "species": dict(registry.get("species") or {})}
        _atomic_json(self.registry_path, value)

    def active_species(self) -> dict[str, dict[str, Any]]:
        raw = self._registry().get("species") or {}
        result: dict[str, dict[str, Any]] = {}
        for emergent_id, item in raw.items():
            if not isinstance(item, dict):
                continue
            primary, secondary = _canonical_parents(item.get("primary_species") or "", item.get("secondary_species") or "")
            profile = _profile_normalize(primary, item.get("profile") if isinstance(item.get("profile"), dict) else {})
            result[str(emergent_id)] = {
                **item,
                "emergent_id": str(emergent_id),
                "primary_species": primary,
                "secondary_species": secondary,
                "profile": profile,
                "label": str(item.get("label") or f"Emergent {SPECIES_LABELS[primary]} x {SPECIES_LABELS[secondary]}"),
            }
        return result

    def label(self, emergent_id: str) -> str:
        row = self.active_species().get(str(emergent_id)) or {}
        return str(row.get("label") or f"Emergent {str(emergent_id)[-8:]}")

    def _signals_cases(self) -> list[dict[str, Any]]:
        return [
            {"base": 50.0, "signals": {"verified": 0, "api": 0, "local": 0, "open_source": 0, "novelty": 1.0, "reliability": 0.5, "failure": 0, "recovery": 0, "confidence": 0.4, "evidence": 0.3}, "specialization": 0.95},
            {"base": 50.0, "signals": {"verified": 1, "api": 1, "local": 0, "open_source": 0, "novelty": 0.4, "reliability": 0.85, "failure": 0, "recovery": 0, "confidence": 0.8, "evidence": 0.9}, "specialization": 0.95},
            {"base": 50.0, "signals": {"verified": 1, "api": 0, "local": 1, "open_source": 1, "novelty": 0.5, "reliability": 0.75, "failure": 0, "recovery": 0, "confidence": 0.7, "evidence": 0.7}, "specialization": 0.95},
            {"base": 50.0, "signals": {"verified": 0, "api": 1, "local": 0, "open_source": 0, "novelty": 0.2, "reliability": 0.35, "failure": 0.9, "recovery": 0.7, "confidence": 0.45, "evidence": 0.5}, "specialization": 0.95},
            {"base": 50.0, "signals": {"verified": 1, "api": 0, "local": 0, "open_source": 0, "novelty": 0.1, "reliability": 0.9, "failure": 0.1, "recovery": 0.1, "confidence": 0.95, "evidence": 1.0}, "specialization": 0.95},
        ]

    def _target_index(self, species_id: str) -> int:
        return {"discovery_search": 0, "provider_api": 1, "local_compute": 2, "failure_recovery": 3, "quality_validation": 4}[species_id]

    def _shadow_execute(self, path: Path, cases: list[dict[str, Any]], *, timeout_seconds: float = 1.0) -> dict[str, Any]:
        payload = json.dumps(cases, separators=(",", ":"))
        runner = (
            "import json,runpy,sys; ns=runpy.run_path(sys.argv[1]); cases=json.loads(sys.argv[2]); "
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
            outputs = [float(v) for v in json.loads((completed.stdout or "").strip().splitlines()[-1])]
        except Exception:
            return {"ok": False, "error_type": "invalid_shadow_output", "outputs": []}
        return {"ok": True, "outputs": outputs}

    def _profile_outputs(self, anchor_species: str, profile: dict[str, Any]) -> list[float]:
        outputs: list[float] = []
        for case in self._signals_cases():
            sig = case["signals"]
            resource = {
                "verification_status": "verified" if sig["verified"] else "unverified",
                "api_available": int(sig["api"]),
                "local_capable": int(sig["local"]),
                "open_source": int(sig["open_source"]),
                "use_count": int(round((1.0 / max(0.01, sig["novelty"])) - 1.0)),
            }
            context = {
                "reliability_signal": sig["reliability"],
                "novelty_signal": sig["novelty"],
                "failure_signal": sig["failure"],
                "recovery_signal": sig["recovery"],
                "decision_confidence": sig["confidence"],
                "evidence_signal": sig["evidence"],
            }
            value, _ = apply_species_profile(case["base"], resource, context, species_id=anchor_species, profile=profile, specialization_confidence=case["specialization"])
            outputs.append(float(value))
        return outputs

    def _niche_fitness(self, niche: dict[str, Any], profile: dict[str, Any], outputs: list[float] | None = None) -> float:
        primary, secondary = _canonical_parents(niche["primary_species"], niche["secondary_species"])
        outputs = outputs if outputs is not None else self._profile_outputs(primary, profile)
        targets = {self._target_index(primary), self._target_index(secondary)}
        target_delta = sum(outputs[i] - 50.0 for i in targets) / len(targets)
        off = [abs(outputs[i] - 50.0) for i in range(len(outputs)) if i not in targets]
        off_mean = sum(off) / max(1, len(off))
        imbalance = abs((outputs[self._target_index(primary)] - 50.0) - (outputs[self._target_index(secondary)] - 50.0))
        strength = float(niche.get("evidence_strength") or 0.5)
        return 50.0 + (1.7 + 0.6 * strength) * target_delta - 0.35 * off_mean - 0.18 * imbalance

    def _baseline_fitness(self, niche: dict[str, Any]) -> tuple[float, dict[str, float]]:
        primary, secondary = _canonical_parents(niche["primary_species"], niche["secondary_species"])
        p1 = load_active_species_profile(self.root, primary)
        p2 = load_active_species_profile(self.root, secondary)
        f1 = self._niche_fitness(niche, p1)
        f2 = self._niche_fitness(niche, p2)
        return (max(f1, f2), p1 if f1 >= f2 else p2)

    def discover_niches(self, *, maximum: int = 12) -> list[dict[str, Any]]:
        maximum = max(1, min(100, int(maximum)))
        if not self.resources_db.is_file():
            return []
        try:
            with self._connection(self.resources_db) as connection:
                if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resources'").fetchone():
                    return []
                rows = connection.execute("SELECT * FROM resources ORDER BY score DESC LIMIT 180").fetchall()
        except Exception:
            return []
        grouped: dict[str, dict[str, Any]] = {}
        for raw in rows:
            resource = policy_dynamic_value('dyn_db3a5a9ea8b61d63f0362751', dict(raw))
            niche = niche_from_context(resource, {})
            # Birth pressure comes from mixed routing, not a permanent hard-coded taxonomy.
            if float(niche["secondary_ratio"]) < 0.12 and float(niche["route_confidence"]) >= 0.82:
                continue
            sig = niche["niche_signature"]
            row = grouped.setdefault(sig, {**niche, "evidence_count": 0, "score_sum": 0.0})
            row["evidence_count"] += 1
            row["score_sum"] += float(resource.get("score") or 0.0)
        try:
            from novelfinder.services.resource_ecological_selection import ResourceEcologicalSelection
            ecology = ResourceEcologicalSelection(self.root)
        except Exception:
            ecology = None
        items = []
        for row in grouped.values():
            count = max(1, int(row["evidence_count"]))
            row["mean_resource_score"] = round(float(row["score_sum"]) / count, 6)
            row["birth_pressure"] = round(float(row["evidence_strength"]) * math.log1p(count), 6)
            row.pop("score_sum", None)
            if ecology is not None:
                gate = ecology.niche_birth_allowed(
                    str(row.get("niche_signature") or ""),
                    str(row.get("primary_species") or ""),
                    str(row.get("secondary_species") or ""),
                )
                row["ecological_birth_gate"] = gate
                if not bool(gate.get("allowed", True)):
                    continue
            items.append(row)
        items.sort(key=lambda row: (-float(row["birth_pressure"]), -int(row["evidence_count"]), str(row["niche_signature"])))
        return items[:maximum]

    def _emergent_id(self, niche: dict[str, Any]) -> str:
        primary, secondary = _canonical_parents(niche["primary_species"], niche["secondary_species"])
        return f"emergent_{primary}_{secondary}_{str(niche['niche_signature'])[:8]}"

    def birth_from_niche(
        self,
        niche: dict[str, Any],
        *,
        population: int = 6,
        mutation_intensity: float = 0.10,
        minimum_gain: float = 0.12,
        seed: int | None = None,
    ) -> dict[str, Any]:
        primary, secondary = _canonical_parents(niche.get("primary_species") or "", niche.get("secondary_species") or "")
        niche = {**niche, "primary_species": primary, "secondary_species": secondary}
        if not niche.get("niche_signature"):
            niche["niche_signature"] = _sha_bytes(json.dumps({"parents": [primary, secondary]}, sort_keys=True).encode("utf-8"))[:16]
        emergent_id = self._emergent_id(niche)
        population = max(2, min(24, int(population)))
        intensity = _clamp(mutation_intensity, 0.0, 0.35)
        registry = self._registry()
        active = dict((registry.get("species") or {}).get(emergent_id) or {})
        if active:
            parent_profile = _profile_normalize(primary, active.get("profile") if isinstance(active.get("profile"), dict) else {})
            parent_fitness = float(active.get("fitness") or self._niche_fitness(niche, parent_profile))
            parent_module_id = str(active.get("module_id") or "")
            generation = max(0, int(active.get("generation") or 0)) + 1
        else:
            parent_fitness, fallback_profile = self._baseline_fitness(niche)
            parent_profile = fallback_profile
            parent_module_id = ""
            generation = 1
        primary_profile = load_active_species_profile(self.root, primary)
        secondary_profile = load_active_species_profile(self.root, secondary)
        rng = random.Random(seed if seed is not None else int(time.time_ns() ^ hash((emergent_id, generation))))
        candidates: list[dict[str, Any]] = []
        for index in range(population):
            if active and index == 0:
                base_left = parent_profile
                base_right = secondary_profile
            else:
                base_left = primary_profile
                base_right = secondary_profile
            share = _clamp(0.50 + rng.uniform(-0.16, 0.16), 0.30, 0.72)
            profile = blend_profiles(primary, base_left, secondary, base_right, primary_share=share, mutation_intensity=intensity, rng=rng)
            fingerprint = _sha_bytes(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode("utf-8"))[:12]
            module_id = f"birth-{emergent_id}-g{generation:04d}-{fingerprint}-{index:02d}"
            source = render_emergent_source(emergent_id, generation, (primary, secondary), str(niche["niche_signature"]), profile)
            validation = validate_emergent_source(source, emergent_id=emergent_id, generation=generation, parents=(primary, secondary), niche_signature=str(niche["niche_signature"]), profile=profile)
            path = self.quarantine_dir / emergent_id / f"{module_id}.py"
            _atomic_text(path, source)
            shadow = self._shadow_execute(path, self._signals_cases()) if validation.get("ok") else {"ok": False, "outputs": []}
            fitness = self._niche_fitness(niche, profile, shadow.get("outputs") if shadow.get("ok") else None)
            valid = bool(validation.get("ok") and shadow.get("ok"))
            row = {
                "candidate_id": module_id,
                "emergent_id": emergent_id,
                "generation": generation,
                "profile": profile,
                "fitness": round(float(fitness), 6),
                "parent_fitness": round(float(parent_fitness), 6),
                "source_path": str(path),
                "source_sha256": _a112045_file_sha256(path),
                "validation": validation,
                "valid": valid,
            }
            candidates.append(row)
            with self._connection() as connection:
                connection.execute(
                    "INSERT OR REPLACE INTO emergent_candidates(candidate_id,emergent_id,niche_signature,generation,profile_json,fitness,parent_fitness,source_sha256,validation_json,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (module_id, emergent_id, str(niche["niche_signature"]), generation, json.dumps(profile, sort_keys=True), fitness, parent_fitness, row["source_sha256"], json.dumps(validation, sort_keys=True), "shadow" if valid else "rejected", utc_now()),
                )
        valid_rows = [row for row in candidates if row["valid"]]
        valid_rows.sort(key=lambda row: (-float(row["fitness"]), str(row["candidate_id"])))
        best = valid_rows[0] if valid_rows else None
        gain = (float(best["fitness"]) - float(parent_fitness)) if best else float("-inf")
        promoted = bool(best and gain >= float(minimum_gain))
        if promoted and best is not None:
            current_source = Path(str(active.get("source_path") or "")) if active else Path()
            if active and current_source.is_file():
                archive = self.archive_dir / emergent_id / f"{active.get('module_id') or 'previous'}.py"
                archive.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(current_source, archive)
            active_source = self.active_dir / f"{emergent_id}.py"
            lineage_source = self.archive_dir / emergent_id / f"{best['candidate_id']}.py"
            lineage_source.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(best["source_path"]), lineage_source)
            shutil.copy2(lineage_source, active_source)
            label = f"Emergent {SPECIES_LABELS[primary]} x {SPECIES_LABELS[secondary]}"
            record = {
                "emergent_id": emergent_id,
                "label": label,
                "niche_signature": str(niche["niche_signature"]),
                "primary_species": primary,
                "secondary_species": secondary,
                "generation": generation,
                "module_id": best["candidate_id"],
                "parent_module_id": parent_module_id,
                "profile": best["profile"],
                "fitness": best["fitness"],
                "source_path": str(active_source),
                "source_sha256": _a112045_file_sha256(active_source),
                "birth_evidence": {k: niche.get(k) for k in ("category", "flags", "evidence_strength", "evidence_count", "birth_pressure")},
                "promoted_at": utc_now(),
            }
            species = dict(registry.get("species") or {})
            species[emergent_id] = record
            registry["species"] = species
            self._write_registry(registry)
            with self._connection() as connection:
                connection.execute("UPDATE emergent_lineage SET status='ancestor' WHERE emergent_id=? AND status='active'", (emergent_id,))
                connection.execute(
                    "INSERT INTO emergent_lineage(emergent_id,module_id,parent_module_id,primary_species,secondary_species,niche_signature,generation,profile_json,fitness,source_sha256,source_path,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (emergent_id, best["candidate_id"], parent_module_id, primary, secondary, str(niche["niche_signature"]), generation, json.dumps(best["profile"], sort_keys=True), best["fitness"], record["source_sha256"], str(lineage_source), "active", utc_now()),
                )
                connection.execute("UPDATE emergent_candidates SET status='promoted' WHERE candidate_id=?", (best["candidate_id"],))
        run_id = f"birth-run-{uuid.uuid4().hex[:16]}"
        detail = {"parent_fitness": parent_fitness, "best_fitness": best["fitness"] if best else None, "gain": round(gain, 6) if best else None, "minimum_gain": float(minimum_gain)}
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO niche_runs(run_id,niche_signature,emergent_id,candidates,valid_candidates,promoted,detail_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (run_id, str(niche["niche_signature"]), emergent_id, len(candidates), len(valid_rows), int(promoted), json.dumps(detail, sort_keys=True), utc_now()),
            )
        self._trim_quarantine(emergent_id)
        return {
            "state": "completed",
            "emergent_id": emergent_id,
            "label": self.label(emergent_id) if promoted else f"Candidate {SPECIES_LABELS[primary]} x {SPECIES_LABELS[secondary]}",
            "generation": generation,
            "candidates": len(candidates),
            "valid_candidates": len(valid_rows),
            "promoted": promoted,
            "gain": round(gain, 6) if best else None,
            "niche_signature": str(niche["niche_signature"]),
            "parents": [primary, secondary],
        }

    def _trim_quarantine(self, emergent_id: str, keep: int = 40) -> None:
        folder = self.quarantine_dir / emergent_id
        if not folder.is_dir():
            return
        files = sorted(folder.glob("*.py"), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in files[max(10, int(keep)):]:
            try:
                path.unlink()
            except OSError:
                pass

    def evolve(
        self,
        *,
        maximum_niches: int = 2,
        population_per_niche: int = 6,
        mutation_intensity: float = 0.10,
        minimum_gain: float = 0.12,
        seed: int | None = None,
    ) -> dict[str, Any]:
        niches = self.discover_niches(maximum=max(1, int(maximum_niches) * 4))
        results: list[dict[str, Any]] = []
        rng = random.Random(seed if seed is not None else int(time.time_ns()))
        try:
            from novelfinder.services.resource_ecological_selection import ResourceEcologicalSelection
            ecology = ResourceEcologicalSelection(self.root)
        except Exception:
            ecology = None
        for niche in niches[:max(1, int(maximum_niches))]:
            started = time.monotonic()
            result = self.birth_from_niche(
                niche,
                population=population_per_niche,
                mutation_intensity=mutation_intensity,
                minimum_gain=minimum_gain,
                seed=rng.randint(0, 2**31 - 1),
            )
            elapsed = max(0.0, time.monotonic() - started)
            result["ecological_wall_seconds"] = round(elapsed, 6)
            results.append(result)
            if ecology is not None:
                try:
                    ecology.observe_cost(
                        str(result.get("emergent_id") or self._emergent_id(niche)),
                        wall_seconds=elapsed,
                        outcome=1.0 if result.get("promoted") else 0.0,
                        signature=f"adaptive-speciation:{result.get('emergent_id')}:{result.get('generation')}:{result.get('niche_signature')}:{int(bool(result.get('promoted')))}",
                    )
                except Exception:
                    pass
        promoted = sum(1 for row in results if row.get("promoted"))
        return {
            "state": "completed" if niches else "idle_no_niche_evidence",
            "niches_evaluated": len(results),
            "promoted": promoted > 0,
            "new_or_evolved_species": promoted,
            "results": results,
            "taxonomy_open_ended": True,
            "niche_driven_birth": True,
        }

    def council_candidates(
        self,
        adaptive_score: float,
        resource: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        context = dict(context or {})
        route = route_species(resource, context)
        route_scores = {sid: max(0.0, float((route.get("scores") or {}).get(sid) or 0.0)) for sid in SPECIES_ORDER}
        max_route = max(1.0, max(route_scores.values()) if route_scores else 1.0)
        rows: list[dict[str, Any]] = []
        try:
            from novelfinder.services.resource_ecological_selection import ResourceEcologicalSelection
            ecology = ResourceEcologicalSelection(self.root)
        except Exception:
            ecology = None
        for emergent_id, item in self.active_species().items():
            ecological_weight = ecology.selection_weight(emergent_id) if ecology is not None else 1.0
            if ecological_weight <= 0.05:
                continue
            primary = item["primary_species"]
            secondary = item["secondary_species"]
            left = route_scores.get(primary, 0.0) / max_route
            right = route_scores.get(secondary, 0.0) / max_route
            intersection = math.sqrt(max(0.0, left) * max(0.0, right))
            if intersection <= 0.0:
                continue
            raw_relevance = _clamp(0.35 * max(left, right) + 0.65 * intersection, 0.0, 1.0)
            relevance = _clamp(raw_relevance * ecological_weight, 0.0, 1.0)
            score, adjustment = apply_species_profile(
                adaptive_score,
                resource,
                context,
                species_id=primary,
                profile=item["profile"],
                specialization_confidence=relevance,
            )
            rows.append({
                "species_id": emergent_id,
                "label": item["label"],
                "route_score": round(relevance * max_route, 6),
                "route_relevance": round(relevance, 6),
                "ecological_weight": round(float(ecological_weight), 6),
                "ecological_status": (ecology.state_for(emergent_id).get("status") if ecology is not None else "active"),
                "specialist_score": round(float(score), 6),
                "specialist_adjustment": round(float(adjustment), 6),
                "generation": int(item.get("generation") or 0),
                "module_id": str(item.get("module_id") or ""),
                "emergent": True,
                "parents": [primary, secondary],
                "niche_signature": str(item.get("niche_signature") or ""),
            })
        rows.sort(key=lambda row: (-float(row["route_relevance"]), str(row["species_id"])))
        return rows

    def lineage(self, *, limit: int = 1) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM emergent_lineage ORDER BY row_id DESC LIMIT ?", (max(1, min(300, int(limit))),)
            ).fetchall()
        return [dict(row) for row in rows]

    def rollback_to_parent(self, emergent_id: str) -> dict[str, Any]:
        emergent_id = str(emergent_id or "").strip()
        active = self.active_species().get(emergent_id)
        if not active:
            return {"rolled_back": False, "reason": "emergent_species_not_active"}
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM emergent_lineage WHERE emergent_id=? ORDER BY generation DESC,row_id DESC LIMIT 2",
                (emergent_id,),
            ).fetchall()
        if len(rows) < 2:
            registry = self._registry()
            species = dict(registry.get("species") or {})
            species.pop(emergent_id, None)
            registry["species"] = species
            self._write_registry(registry)
            active_source = self.active_dir / f"{emergent_id}.py"
            try:
                active_source.unlink(missing_ok=True)
            except OSError:
                pass
            with self._connection() as connection:
                connection.execute("UPDATE emergent_lineage SET status='extinct' WHERE emergent_id=? AND status='active'", (emergent_id,))
            return {"rolled_back": True, "extinct_to_parent_species": True, "emergent_id": emergent_id}
        parent = dict(rows[1])
        profile = json.loads(parent["profile_json"])
        active_source = self.active_dir / f"{emergent_id}.py"
        source_path = Path(str(parent["source_path"] or ""))
        if source_path.is_file():
            shutil.copy2(source_path, active_source)
        registry = self._registry()
        species = dict(registry.get("species") or {})
        current = dict(species.get(emergent_id) or {})
        current.update({
            "module_id": parent["module_id"],
            "parent_module_id": parent["parent_module_id"],
            "generation": int(parent["generation"]),
            "profile": profile,
            "fitness": float(parent["fitness"]),
            "source_path": str(active_source),
            "source_sha256": _a112045_file_sha256(active_source) if active_source.is_file() else str(parent["source_sha256"]),
        })
        species[emergent_id] = current
        registry["species"] = species
        self._write_registry(registry)
        with self._connection() as connection:
            connection.execute("UPDATE emergent_lineage SET status='ancestor' WHERE emergent_id=? AND status='active'", (emergent_id,))
            connection.execute("UPDATE emergent_lineage SET status='active' WHERE row_id=?", (parent["row_id"],))
        return {"rolled_back": True, "emergent_id": emergent_id, "module_id": parent["module_id"], "generation": int(parent["generation"])}

    def summary(self, *, limit: int = 50) -> dict[str, Any]:
        active = list(self.active_species().values())
        with self._connection() as connection:
            births = int(connection.execute("SELECT COUNT(*) FROM emergent_lineage").fetchone()[0])
            promoted = int(connection.execute("SELECT COUNT(*) FROM emergent_lineage WHERE status='active'").fetchone()[0])
            candidate_count = int(connection.execute("SELECT COUNT(*) FROM emergent_candidates").fetchone()[0])
            run_count = int(connection.execute("SELECT COUNT(*) FROM niche_runs").fetchone()[0])
        return {
            "version": VERSION,
            "state": "active",
            "mode": MODE,
            "base_species_count": len(SPECIES_ORDER),
            "emergent_species_count": len(active),
            "total_species_count": len(SPECIES_ORDER) + len(active),
            "active_species": active,
            "lineage": self.lineage(limit=limit),
            "births_recorded": births,
            "active_lineages": promoted,
            "candidate_count": candidate_count,
            "run_count": run_count,
            "taxonomy_open_ended": True,
            "niche_driven_birth": True,
            "fitness_gated_birth": True,
            "quarantine_execution": True,
            "ast_validation": True,
            "subprocess_isolation": True,
            "generated_code_imported_into_core": False,
            "stable_source_rewritten": False,
            "static_failure_rules": False,
        }


__all__ = [
    "VERSION",
    "MODE",
    "niche_from_context",
    "blend_profiles",
    "render_emergent_source",
    "validate_emergent_source",
    "ResourceAdaptiveSpeciation",
]
