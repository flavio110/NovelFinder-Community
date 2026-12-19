from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import argparse
import ast
import hashlib
import json
import os
import stat
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

VERSION = "LCF-R2.5.5.4-real-producer-discovery-precision-headroom-hotfix"
DEFAULT_ROOT = derive_project_root()

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "read_only_project_scan": True,
    "math_physics_primary_foundation": True,
    "student_training_started": False,
    "automatic_weight_training": False,
    "activation_allowed": False,
    "max_file_bytes": 2 * 1024 * 1024,
    "extensions": [".py", ".cmd", ".bat", ".ps1", ".json", ".jsonl", ".xml", ".toml", ".yaml", ".yml"],
    "ready_threshold": 0.72,
    "review_threshold": 0.50,
    "progress_every_files": 50,
    "checkpoint_every_files": 100,
    "max_scan_seconds": 180,
    "max_scan_files": 20000,
    "max_ast_bytes": 512 * 1024,
    "pause_cpu_percent": 82.0,
    "pause_available_ram_mb": 3072,
    "resume_cpu_percent": 74.0,
    "resource_ewma_alpha": 0.35,
    "resource_stable_samples": 3,
    "resource_wait_sample_seconds": 1.5,
    "resource_wait_max_seconds": 60.0,
    "resource_wait_max_samples": 48,
    "precision_gate_enabled": True,
    "authoritative_source_roots": ["novelfinder", "tests", "devtools", "pages", "scripts", "tools"],
    "evidence_data_roots": ["gold", "corpus", "corpora", "fixtures", "fixture", "evaluation", "evaluations", "eval", "benchmarks", "benchmark"],
    "exclude_dirs": [
        ".git", ".svn", ".hg", "venv", "venv_training", ".venv", "__pycache__", ".pytest_cache",
        ".mypy_cache", ".ruff_cache", ".cache", "node_modules", "backups", "models", "hf_cache",
        "site-packages", "dist", "build", "release", "wheelhouse"
    ],
}

KIND_TO_ADAPTER = {
    "unit_test": "record_unit_test_or_ingest_junit",
    "execution": "run_execution_or_execution_receipt",
    "tool_result": "record_tool_result",
    "math_physics_verifier": "record_math_physics",
    "gold_corpus": "verify_gold_corpus",
}

TEXT_PATTERNS = {
    "unit_test": (
        "pytest", "unittest", "junit", "testsuite", "testcase", "assert ", "assert(",
        "test_", "failed=", "failures=", "pytest.main", "xmlrunner"
    ),
    "execution": (
        "subprocess.run", "subprocess.popen", "completedprocess", "returncode", "exit_code",
        "exit code", "os.system", "create_subprocess_exec", "check_call", "check_output"
    ),
    "tool_result": (
        "tool_result", "tool result", "tool_name", "function_call", "function call", "api_result",
        "provider_result", "success", "status_code", "http_status", "response.status"
    ),
    "math_physics_verifier": (
        "sympy", "pint", "dimensional", "dimension", "unit_verifier", "unit dimension",
        "math_physics", "physics", "symbolic_verifier", "numeric_ok", "dimensional_ok", "symbolic_ok"
    ),
    "gold_corpus": (
        "gold_corpus", "gold corpus", "corpus_ouro", "corpus ouro", "ground_truth", "ground truth",
        "reference_answer", "expected_answer", "golden", "reference_file"
    ),
}

OUTCOME_PATTERNS = {
    "unit_test": ("pass", "fail", "failed", "errors", "tests", "assert"),
    "execution": ("returncode", "exit_code", "success", "failed", "stderr", "stdout"),
    "tool_result": ("success", "status", "status_code", "result", "error"),
    "math_physics_verifier": ("numeric_ok", "dimensional_ok", "symbolic_ok", "verifier_status", "pass", "fail"),
    "gold_corpus": ("match_score", "similarity", "expected", "reference", "pass", "fail"),
}

STRUCTURED_PATTERNS = (
    "json.dump", "json.dumps", "write_text", "write_bytes", "jsonl", "xml", "dict(", "dataclass",
    "to_json", "model_dump", "status", "result", "report"
)


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def count_any(text: str, patterns: Iterable[str]) -> int:
    low = text.casefold()
    return sum(low.count(p.casefold()) for p in patterns)


def rel_text(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return str(path)


class RealProducerDiscoveryR255:
    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.config_path = self.root / "data" / "settings" / "real_producer_discovery_r255.json"
        self.diag_dir = self.root / "data" / "diagnostics" / "real_producer_discovery_r255"
        self.runtime_dir = self.root / "data" / "runtime" / "real_producer_discovery_r255"
        self.latest_path = self.diag_dir / "discovery_latest.json"
        self.bindings_path = self.runtime_dir / "binding_candidates_latest.json"
        self.checkpoint_path = self.runtime_dir / "discovery_checkpoint.json"
        self.r254_path = self.root / "novelfinder" / "services" / "real_producer_adapters_r254.py"
        self.config = self._load_config()
        self.diag_dir.mkdir(parents=True, exist_ok=True)
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        if not self.r254_path.exists():
            raise RuntimeError("R2.5.4 real producer adapters are required")

    def _load_config(self) -> dict[str, Any]:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        old = load_json(self.config_path, {}) if self.config_path.exists() else {}
        if isinstance(old, dict):
            cfg.update(old)
        cfg["version"] = VERSION
        cfg["local_only"] = True
        cfg["candidate_only"] = True
        cfg["read_only_project_scan"] = True
        cfg["activation_allowed"] = False
        cfg["student_training_started"] = False
        cfg["automatic_weight_training"] = False
        required_excludes = {".git", ".svn", ".hg", "venv", "venv_training", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".cache", "node_modules", "backups", "models", "hf_cache", "site-packages", "dist", "build", "release", "wheelhouse"}
        cfg["exclude_dirs"] = sorted(required_excludes | {str(x).casefold() for x in cfg.get("exclude_dirs", [])})
        cfg["authoritative_source_roots"] = ["novelfinder", "tests", "devtools", "pages", "scripts", "tools"]
        cfg["evidence_data_roots"] = ["gold", "corpus", "corpora", "fixtures", "fixture", "evaluation", "evaluations", "eval", "benchmarks", "benchmark"]
        cfg["precision_gate_enabled"] = True
        cfg["resume_cpu_percent"] = min(float(cfg.get("pause_cpu_percent", 82.0)) - 2.0, float(cfg.get("resume_cpu_percent", 74.0)))
        cfg["resource_ewma_alpha"] = max(0.05, min(1.0, float(cfg.get("resource_ewma_alpha", 0.35))))
        cfg["resource_stable_samples"] = max(2, int(cfg.get("resource_stable_samples", 3)))
        cfg["resource_wait_sample_seconds"] = max(0.1, float(cfg.get("resource_wait_sample_seconds", 1.5)))
        cfg["resource_wait_max_seconds"] = max(5.0, float(cfg.get("resource_wait_max_seconds", 60.0)))
        cfg["resource_wait_max_samples"] = max(3, int(cfg.get("resource_wait_max_samples", 48)))
        if not self.config_path.exists():
            atomic_json(self.config_path, cfg)
        return cfg

    def _looks_like_virtualenv_dir(self, path: Path) -> bool:
        name = path.name.casefold()
        if name in {"venv", ".venv", "venv_training"}:
            return True
        if name.startswith(("venv_", "venv-", ".venv_", ".venv-")):
            return True
        if name == "site-packages":
            return True
        try:
            if (path / "pyvenv.cfg").is_file():
                return True
        except OSError:
            return True
        return False

    def _path_has_excluded_component(self, path: Path) -> bool:
        try:
            rel = path.resolve().relative_to(self.root.resolve())
        except Exception:
            return True
        for part in rel.parts:
            low = part.casefold()
            if low in {str(x).casefold() for x in self.config.get("exclude_dirs", [])}:
                return True
            if low.startswith(("venv_", "venv-", ".venv_", ".venv-")):
                return True
            if low == "site-packages":
                return True
        return False

    def _authoritative_root_names(self) -> set[str]:
        return {str(x).casefold() for x in self.config.get("authoritative_source_roots", [])}

    def _evidence_data_root_names(self) -> set[str]:
        return {str(x).casefold() for x in self.config.get("evidence_data_roots", [])}

    def _data_path_is_evidence_surface(self, rel: Path) -> bool:
        parts = [p.casefold() for p in rel.parts]
        if not parts or parts[0] != "data":
            return False
        if len(parts) < 2:
            return False
        # Generated runtime/project outputs are observations, not producer source.
        generated = {
            "analyses", "analysis", "runtime", "diagnostics", "cache", "caches",
            "downloads", "uploads", "media", "multimedia", "temp", "tmp",
            "training", "models", "logs", "projects", "work", "workspace",
        }
        if parts[1] in generated:
            return False
        evidence_names = self._evidence_data_root_names()
        if parts[1] in evidence_names:
            return True
        rels = rel.as_posix().casefold()
        evidence_tokens = (
            "/gold", "gold_", "gold-", "/corpus", "corpus_", "corpus-",
            "/fixture", "fixture_", "fixture-", "/benchmark", "benchmark_",
            "benchmark-", "/evaluation", "evaluation_", "/eval/",
        )
        return any(token in rels for token in evidence_tokens)

    def _eligible_source_surface(self, path: Path) -> bool:
        try:
            rel = path.resolve().relative_to(self.root.resolve())
        except Exception:
            return False
        if not rel.parts:
            return False
        # Root-level scripts/configuration are allowed, but arbitrary generated
        # JSON/XML at the root is not a producer unless its name is evidence-like.
        if len(rel.parts) == 1:
            ext = path.suffix.casefold()
            if ext in {".py", ".cmd", ".bat", ".ps1", ".toml", ".yaml", ".yml"}:
                return True
            low = path.name.casefold()
            return ext in {".json", ".jsonl", ".xml"} and any(
                token in low for token in ("gold", "corpus", "fixture", "benchmark", "evaluation", "eval")
            )
        first = rel.parts[0].casefold()
        if first in self._authoritative_root_names():
            return True
        if first == "data":
            return self._data_path_is_evidence_surface(rel)
        return False

    def _top_level_dir_allowed(self, path: Path) -> bool:
        try:
            rel = path.resolve().relative_to(self.root.resolve())
        except Exception:
            return False
        if len(rel.parts) != 1:
            return True
        name = rel.parts[0].casefold()
        if name in self._authoritative_root_names():
            return True
        if name == "data":
            return True
        return False

    def _data_child_dir_allowed(self, path: Path) -> bool:
        try:
            rel = path.resolve().relative_to(self.root.resolve())
        except Exception:
            return False
        if len(rel.parts) != 2 or rel.parts[0].casefold() != "data":
            return True
        return rel.parts[1].casefold() in self._evidence_data_root_names()

    def _sample_resource_state(self) -> dict[str, Any] | None:
        try:
            import psutil  # type: ignore
            cpu = float(psutil.cpu_percent(interval=0.05))
            vm = psutil.virtual_memory()
            available_mb = float(vm.available) / (1024.0 * 1024.0)
            return {
                "cpu_percent": round(cpu, 2),
                "available_ram_mb": round(available_mb, 2),
                "cpu_limit": float(self.config.get("pause_cpu_percent", 82.0)),
                "resume_cpu_percent": float(self.config.get("resume_cpu_percent", 74.0)),
                "ram_floor_mb": float(self.config.get("pause_available_ram_mb", 3072)),
            }
        except Exception:
            return None

    def _resource_pressure(self) -> dict[str, Any] | None:
        state = self._sample_resource_state()
        if state is None:
            return None
        if float(state["cpu_percent"]) >= float(state["cpu_limit"]) or float(state["available_ram_mb"]) < float(state["ram_floor_mb"]):
            return state
        return None

    def _wait_for_resource_headroom(self, initial: Mapping[str, Any]) -> dict[str, Any]:
        alpha = float(self.config.get("resource_ewma_alpha", 0.35))
        stable_needed = int(self.config.get("resource_stable_samples", 3))
        sample_seconds = float(self.config.get("resource_wait_sample_seconds", 1.5))
        max_wait = float(self.config.get("resource_wait_max_seconds", 60.0))
        max_samples = int(self.config.get("resource_wait_max_samples", 48))
        resume_cpu = policy_dynamic_value('dyn_e27911bb256985dc4b78923c', float(self.config.get("resume_cpu_percent", 74.0)))
        ram_floor = float(self.config.get("pause_available_ram_mb", 3072))
        started = time.monotonic()
        cpu0 = policy_dynamic_value('dyn_a1148f9a8f5d20532777abf4', float(initial.get("cpu_percent", 100.0) or 100.0))
        ewma = cpu0
        stable = 0
        samples = 0
        last_state = dict(initial)
        next_notice = 0.0
        print("R2554_HEADROOM_WAIT_START=" + canonical_json(dict(initial)), flush=True)
        while samples < max_samples and (time.monotonic() - started) < max_wait:
            time.sleep(sample_seconds)
            state = self._sample_resource_state()
            samples += 1
            if state is None:
                # If psutil becomes unavailable, fail open for the read-only scanner.
                return {"recovered": True, "waited_seconds": round(time.monotonic()-started,3), "samples": samples, "reason": "resource_sampler_unavailable"}
            last_state = dict(state)
            cpu = policy_dynamic_value('dyn_89149546f54ce3fce09a2c3f', float(state.get("cpu_percent", 100.0) or 100.0))
            ewma = alpha * cpu + (1.0 - alpha) * ewma
            ram_ok = float(state.get("available_ram_mb", 0.0) or 0.0) >= ram_floor
            if ewma <= resume_cpu and ram_ok:
                stable += 1
            else:
                stable = 0
            elapsed = time.monotonic() - started
            if elapsed >= next_notice:
                print("R2554_HEADROOM_WAIT=" + canonical_json({
                    "elapsed_seconds": round(elapsed,2), "cpu_percent": cpu,
                    "cpu_ewma_percent": round(ewma,2), "resume_cpu_percent": resume_cpu,
                    "available_ram_mb": state.get("available_ram_mb"), "stable_samples": stable,
                    "stable_required": stable_needed,
                }), flush=True)
                next_notice = elapsed + 10.0
            if stable >= stable_needed:
                out = {"recovered": True, "waited_seconds": round(elapsed,3), "samples": samples,
                       "cpu_ewma_percent": round(ewma,2), "last_state": last_state}
                print("R2554_HEADROOM_RECOVERED=" + canonical_json(out), flush=True)
                return out
        out = {"recovered": False, "waited_seconds": round(time.monotonic()-started,3), "samples": samples,
               "cpu_ewma_percent": round(ewma,2), "last_state": last_state}
        print("R2554_HEADROOM_WAIT_EXHAUSTED=" + canonical_json(out), flush=True)
        return out

    def _excluded(self, path: Path) -> bool:
        try:
            rel = path.resolve().relative_to(self.root.resolve())
        except Exception:
            return True
        parts = {p.casefold() for p in rel.parts}
        if any(str(x).casefold() in parts for x in self.config.get("exclude_dirs", [])):
            return True
        if self._path_has_excluded_component(path):
            return True
        rels = rel.as_posix().casefold()
        if rels.startswith("data/runtime/") or rels.startswith("data/diagnostics/"):
            return True
        name = path.name.casefold()
        if name.startswith("instalar_novelfinder_") or name.startswith("rollback_novelfinder_"):
            return True
        # Exclude the cognitive verification sidecars themselves to avoid circular discovery.
        circular = (
            "cognitive_integration_r25", "hybrid_light_router_r243", "verified_experience_engine_r252",
            "ground_truth_outcome_bridge_r253", "real_producer_adapters_r254", "real_producer_discovery_r255"
        )
        if any(token in name for token in circular):
            return True
        return False

    def _is_reparse_or_link_dir(self, path: Path) -> bool:
        try:
            if path.is_symlink():
                return True
            st = os.lstat(path)
            attrs = int(getattr(st, "st_file_attributes", 0) or 0)
            reparse_flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
            return bool(attrs & reparse_flag)
        except OSError:
            return True

    def _prune_dir(self, path: Path) -> bool:
        try:
            rel = path.relative_to(self.root)
        except Exception:
            return True
        if len(rel.parts) == 1 and not self._top_level_dir_allowed(path):
            return True
        if len(rel.parts) == 2 and rel.parts[0].casefold() == "data" and not self._data_child_dir_allowed(path):
            return True
        parts = {p.casefold() for p in rel.parts}
        if any(str(x).casefold() in parts for x in self.config.get("exclude_dirs", [])):
            return True
        if self._looks_like_virtualenv_dir(path) or self._path_has_excluded_component(path):
            return True
        rels = rel.as_posix().casefold()
        if rels == "data/runtime" or rels.startswith("data/runtime/"):
            return True
        if rels == "data/diagnostics" or rels.startswith("data/diagnostics/"):
            return True
        return self._is_reparse_or_link_dir(path)

    def _iter_files(self) -> Iterable[Path]:
        exts = {str(x).casefold() for x in self.config.get("extensions", [])}
        max_bytes = int(self.config.get("max_file_bytes", 2 * 1024 * 1024))
        self._last_pruned_dir_count = 0
        for dirpath, dirnames, filenames in os.walk(self.root, topdown=True, followlinks=False):
            base = Path(dirpath)
            kept: list[str] = []
            for name in sorted(dirnames, key=str.casefold):
                child = base / name
                if self._prune_dir(child):
                    self._last_pruned_dir_count += 1
                    continue
                kept.append(name)
            dirnames[:] = kept
            for name in sorted(filenames, key=str.casefold):
                path = base / name
                if self._excluded(path):
                    continue
                if not self._eligible_source_surface(path):
                    continue
                if path.suffix.casefold() not in exts:
                    continue
                try:
                    if path.stat().st_size > max_bytes:
                        continue
                except OSError:
                    continue
                yield path

    def _python_symbols(self, text: str) -> dict[str, Any]:
        out: dict[str, Any] = {"imports": [], "functions": [], "classes": [], "parse_ok": False}
        try:
            tree = ast.parse(text)
        except Exception:
            return out
        imports: set[str] = set()
        funcs: set[str] = set()
        classes: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for n in node.names:
                    imports.add(str(n.name).split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports.add(str(node.module).split(".")[0])
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                funcs.add(str(node.name))
            elif isinstance(node, ast.ClassDef):
                classes.add(str(node.name))
        out.update({
            "imports": sorted(imports)[:40],
            "functions": sorted(funcs)[:80],
            "classes": sorted(classes)[:40],
            "parse_ok": True,
        })
        return out

    def _risk(self, rel: str) -> float:
        low = rel.casefold()
        name = Path(rel).name.casefold()
        if name == "app.py" or "stable_manifest" in low or "release_manifest" in low:
            return 0.95
        if "/tests/" in "/" + low or low.startswith("tests/") or "/devtools/" in "/" + low:
            return 0.10
        if low.endswith((".json", ".jsonl", ".xml")) and ("gold" in low or "corpus" in low or "fixture" in low):
            return 0.05
        if "/services/" in "/" + low or low.startswith("novelfinder/"):
            return 0.35
        if low.endswith((".cmd", ".bat", ".ps1")):
            return 0.25
        return 0.20

    def _strategy(self, kind: str, rel: str, text: str) -> str:
        low = (rel + "\n" + text).casefold()
        if kind == "unit_test" and ("junit" in low or ".xml" in low):
            return "observe_junit_artifact"
        if kind == "gold_corpus":
            return "reference_file_adapter"
        if kind == "execution" and "subprocess" in low:
            return "post_execution_receipt_or_safe_wrapper"
        if kind in ("tool_result", "math_physics_verifier"):
            return "post_result_receipt_hook"
        return "receipt_drop_sidecar"

    def _score_kind(self, kind: str, rel: str, text: str, symbols: Mapping[str, Any]) -> dict[str, Any] | None:
        low = (rel + "\n" + text).casefold()
        semantic_hits = count_any(low, TEXT_PATTERNS[kind])
        outcome_hits = count_any(low, OUTCOME_PATTERNS[kind])
        structured_hits = count_any(low, STRUCTURED_PATTERNS)
        path_bonus = 0.0
        rel_low = rel.casefold()
        if kind == "unit_test" and ("test" in Path(rel).name.casefold() or "/tests/" in "/" + rel_low):
            path_bonus = 0.35
        elif kind == "gold_corpus" and ("gold" in rel_low or "corpus" in rel_low or "fixture" in rel_low):
            path_bonus = 0.35
        elif kind == "math_physics_verifier" and any(x in rel_low for x in ("math", "physics", "verifier", "dimension", "unit")):
            path_bonus = 0.30
        elif kind == "execution" and any(x in rel_low for x in ("runner", "executor", "worker", "pipeline")):
            path_bonus = 0.20
        elif kind == "tool_result" and any(x in rel_low for x in ("tool", "provider", "gateway", "client")):
            path_bonus = 0.20

        semantic = clamp01(semantic_hits / 5.0 + path_bonus)
        if semantic < 0.18:
            return None
        structured = clamp01(structured_hits / 6.0)
        outcome = clamp01(outcome_hits / 5.0)
        determinism = {
            "unit_test": 0.98,
            "execution": 0.92,
            "tool_result": 0.78,
            "math_physics_verifier": 0.99,
            "gold_corpus": 0.97,
        }[kind]
        risk = self._risk(rel)
        observability = clamp01(0.55 * structured + 0.45 * outcome)
        score = clamp01(
            0.31 * semantic +
            0.20 * structured +
            0.20 * outcome +
            0.14 * determinism +
            0.15 * (1.0 - risk)
        )
        ready = float(self.config.get("ready_threshold", 0.72))
        review = float(self.config.get("review_threshold", 0.50))
        if score >= ready and outcome >= 0.20:
            state = "READY_CANDIDATE"
        elif score >= review:
            state = "REVIEW_CANDIDATE"
        else:
            state = "LOW_SIGNAL"
        return {
            "kind": kind,
            "recommended_r254_adapter": KIND_TO_ADAPTER[kind],
            "binding_strategy": self._strategy(kind, rel, text),
            "state": state,
            "score": round(score, 6),
            "features": {
                "semantic_strength": round(semantic, 6),
                "structured_output": round(structured, 6),
                "outcome_observability": round(outcome, 6),
                "determinism_prior": determinism,
                "mutation_risk": round(risk, 6),
                "observability": round(observability, 6),
            },
        }

    def _devtool_intent(self, rel: str) -> bool:
        low = Path(rel).name.casefold()
        return any(token in low for token in (
            "test", "audit", "verify", "validator", "validation", "benchmark", "runner", "executor",
            "worker", "probe", "check", "canary", "smoke", "diagnostic", "cartography", "reconcile",
        ))

    def _precision_gate(self, row: Mapping[str, Any], rel: str, text: str) -> tuple[bool, dict[str, Any]]:
        if not bool(self.config.get("precision_gate_enabled", True)):
            return True, {"precision_gate": "DISABLED"}
        kind = str(row.get("kind") or "")
        low = (rel + "\n" + text).casefold()
        features = row.get("features") if isinstance(row.get("features"), Mapping) else {}
        semantic = float(features.get("semantic_strength", 0.0) or 0.0)
        structured = float(features.get("structured_output", 0.0) or 0.0)
        outcome = float(features.get("outcome_observability", 0.0) or 0.0)
        score = float(row.get("score", 0.0) or 0.0)
        rel_low = rel.casefold()
        name_low = Path(rel).name.casefold()
        explicit_patterns = {
            "unit_test": ("pytest", "unittest", "junit", "testsuite", "testcase", "assert ", "pytest.main"),
            "execution": ("subprocess.run", "subprocess.popen", "create_subprocess_exec", "os.system", "check_call", "check_output", "returncode", "exit_code"),
            "tool_result": ("tool_result", "provider_result", "api_result", "function_call", "status_code", "http_status", "response.status"),
            "math_physics_verifier": ("sympy", "pint", "dimensional_ok", "symbolic_ok", "numeric_ok", "math_physics", "symbolic_verifier", "verifier_status"),
            "gold_corpus": ("ground_truth", "reference_answer", "expected_answer", "gold_corpus", "match_score", "golden"),
        }.get(kind, ())
        explicit_hits = sum(low.count(p) for p in explicit_patterns)
        path_intent = False
        if kind == "unit_test":
            path_intent = rel_low.startswith("tests/") or "/tests/" in "/" + rel_low or name_low.startswith("test_") or "_test" in name_low
            accepted = path_intent and explicit_hits >= 1 and outcome >= 0.20 and score >= 0.50
        elif kind == "execution":
            path_intent = any(t in name_low for t in ("runner", "executor", "worker", "pipeline", "execute", "run", "audit", "verify", "test", "canary", "smoke"))
            if rel_low.startswith("devtools/"):
                path_intent = path_intent and self._devtool_intent(rel)
            accepted = explicit_hits >= 1 and outcome >= 0.20 and (structured >= 0.15 or path_intent) and score >= 0.54
        elif kind == "tool_result":
            path_intent = any(t in rel_low for t in ("tool", "provider", "gateway", "client", "api_", "/api"))
            accepted = explicit_hits >= 1 and outcome >= 0.20 and structured >= 0.15 and (path_intent or semantic >= 0.65) and score >= 0.56
        elif kind == "math_physics_verifier":
            path_intent = any(t in rel_low for t in ("math", "physics", "verifier", "dimension", "unit"))
            accepted = explicit_hits >= 1 and (outcome >= 0.20 or structured >= 0.30) and (path_intent or explicit_hits >= 2) and score >= 0.54
        elif kind == "gold_corpus":
            path_intent = rel_low.startswith("data/gold/") or rel_low.startswith("data/corpus") or rel_low.startswith("data/fixture") or any(t in name_low for t in ("gold", "corpus", "fixture", "benchmark", "evaluation"))
            accepted = path_intent and explicit_hits >= 1 and outcome >= 0.15 and score >= 0.50
        else:
            accepted = False
        # A generic maintenance script containing only status/result/success is not a binding surface.
        detail = {
            "precision_gate": "PASS" if accepted else "REJECT",
            "explicit_anchor_hits": explicit_hits,
            "path_intent": bool(path_intent),
            "semantic_strength": round(semantic, 6),
            "structured_output": round(structured, 6),
            "outcome_observability": round(outcome, 6),
            "base_score": round(score, 6),
        }
        return bool(accepted), detail

    def _migrate_previous_candidates(self, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        retained: list[dict[str, Any]] = []
        cache: dict[str, str] = {}
        rejected = 0
        seen: set[tuple[str, str]] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            rel = str(row.get("source_path") or "")
            kind = str(row.get("kind") or "")
            key = (rel, kind)
            if not rel or not kind or key in seen:
                continue
            seen.add(key)
            if rel not in cache:
                try:
                    cache[rel] = (self.root / Path(rel)).read_text(encoding="utf-8", errors="replace")
                except Exception:
                    cache[rel] = ""
            ok, detail = self._precision_gate(row, rel, cache[rel])
            if ok:
                nr = dict(row)
                nr["precision"] = detail
                nr["precision_gate"] = "PASS"
                retained.append(nr)
            else:
                rejected += 1
        return retained, {"old_candidates": len(rows), "retained_candidates": len(retained), "precision_rejected": rejected, "unique_candidate_keys": len(seen)}

    def _checkpoint_payload(self, *, scanned: list[tuple[str, str]], candidates: list[dict[str, Any]], errors: list[dict[str, str]], python_count: int, python_ast_parsed: int, started_monotonic: float, status: str, last_path: str | None) -> dict[str, Any]:
        return {
            "version": VERSION,
            "status": status,
            "root": str(self.root),
            "updated_at": utcnow(),
            "elapsed_seconds": round(max(0.0, time.monotonic() - started_monotonic), 3),
            "files_scanned": len(scanned),
            "last_path": last_path,
            "scanned": scanned,
            "candidates": candidates,
            "errors": errors[:100],
            "python_files_scanned": python_count,
            "python_ast_parsed": python_ast_parsed,
            "raw_signal_count": int(getattr(self, "_raw_signal_count", len(candidates))),
            "precision_rejected_count": int(getattr(self, "_precision_rejected_count", 0)),
            "resource_wait_seconds": round(float(getattr(self, "_resource_wait_seconds", 0.0)), 3),
            "student_training_started": False,
        }

    def _resume_state(self) -> tuple[list[tuple[str, str]], list[dict[str, Any]], list[dict[str, str]], int, int] | None:
        cp = load_json(self.checkpoint_path, {})
        if not isinstance(cp, dict) or cp.get("status") not in {"RUNNING", "INCOMPLETE_TIMEOUT", "INCOMPLETE_LIMIT", "INCOMPLETE_RESOURCE_PRESSURE", "INTERRUPTED"}:
            return None
        cp_version = str(cp.get("version") or "")
        if cp_version not in {VERSION, "LCF-R2.5.5.3-real-producer-discovery-authoritative-surface-hotfix"}:
            return None
        scanned_raw = cp.get("scanned", [])
        scanned: list[tuple[str, str]] = []
        for row in scanned_raw if isinstance(scanned_raw, list) else []:
            if not isinstance(row, (list, tuple)) or len(row) != 2:
                return None
            rel, old_sha = str(row[0]), str(row[1])
            path = self.root / Path(rel)
            try:
                if not path.exists() or sha_bytes(path.read_bytes()).upper() != old_sha.upper():
                    print(f"R2554_RESUME_INVALIDATED_BY_DRIFT={rel}", flush=True)
                    return None
            except Exception:
                return None
            scanned.append((rel, old_sha))
        candidates = cp.get("candidates", []) if isinstance(cp.get("candidates"), list) else []
        errors = cp.get("errors", []) if isinstance(cp.get("errors"), list) else []
        self._resume_migration = None
        if cp_version == "LCF-R2.5.5.3-real-producer-discovery-authoritative-surface-hotfix":
            candidates, info = self._migrate_previous_candidates(list(candidates))
            self._resume_migration = info
            print("R2554_CHECKPOINT_MIGRATION=" + canonical_json(info), flush=True)
        self._raw_signal_count = int(cp.get("raw_signal_count", len(candidates)) or len(candidates))
        self._precision_rejected_count = int(cp.get("precision_rejected_count", 0) or 0)
        if self._resume_migration:
            self._raw_signal_count = max(self._raw_signal_count, int(self._resume_migration.get("old_candidates", 0)))
            self._precision_rejected_count += int(self._resume_migration.get("precision_rejected", 0))
        self._resource_wait_seconds = policy_dynamic_value('dyn_6fea5977691fd8bc86c7c033', float(cp.get("resource_wait_seconds", 0.0) or 0.0))
        return scanned, list(candidates), list(errors), int(cp.get("python_files_scanned", 0) or 0), int(cp.get("python_ast_parsed", 0) or 0)

    def discover(self, *, resume: bool = False, max_files_this_run: int | None = None) -> dict[str, Any]:
        started = time.monotonic()
        resume_state = self._resume_state() if resume else None
        if resume_state is None:
            scanned: list[tuple[str, str]] = []
            candidates: list[dict[str, Any]] = []
            errors: list[dict[str, str]] = []
            python_count = 0
            python_ast_parsed = 0
            self._raw_signal_count = 0
            self._precision_rejected_count = 0
            self._resource_wait_seconds = 0.0
            self._resume_migration = None
            if self.checkpoint_path.exists():
                try:
                    self.checkpoint_path.unlink()
                except OSError:
                    pass
            print("R2554_SCAN_MODE=FRESH", flush=True)
        else:
            scanned, candidates, errors, python_count, python_ast_parsed = resume_state
            print(f"R2554_SCAN_MODE=RESUME FILES_ALREADY_SCANNED={len(scanned)} RETAINED_CANDIDATES={len(candidates)}", flush=True)

        completed = {p for p, _ in scanned}
        progress_every = max(1, int(self.config.get("progress_every_files", 50)))
        checkpoint_every = max(1, int(self.config.get("checkpoint_every_files", 100)))
        max_seconds = max(5.0, float(self.config.get("max_scan_seconds", 180)))
        max_scan_files = max(1, int(self.config.get("max_scan_files", 20000)))
        max_ast_bytes = max(0, int(self.config.get("max_ast_bytes", 512 * 1024)))
        processed_this_run = 0
        last_rel: str | None = None
        interrupted_status: str | None = None

        print("R2554_AUTHORITATIVE_SURFACE_FILTER=ACTIVE", flush=True)
        try:
            for path in self._iter_files():
                rel = rel_text(path, self.root)
                if rel in completed:
                    continue
                last_rel = rel
                if len(scanned) % progress_every == 0:
                    pressure = self._resource_pressure()
                    if pressure is not None:
                        print("R2554_RESOURCE_PRESSURE=" + canonical_json(pressure), flush=True)
                        wait = self._wait_for_resource_headroom(pressure)
                        self._resource_wait_seconds += float(wait.get("waited_seconds", 0.0) or 0.0)
                        if not bool(wait.get("recovered")):
                            interrupted_status = "INCOMPLETE_RESOURCE_PRESSURE"
                            errors.append({"path": rel, "error": "resource_pressure_persisted", "detail": canonical_json(wait)})
                            break
                if len(scanned) >= max_scan_files:
                    interrupted_status = "INCOMPLETE_LIMIT"
                    break
                if time.monotonic() - started - float(getattr(self, "_resource_wait_seconds", 0.0)) >= max_seconds:
                    interrupted_status = "INCOMPLETE_TIMEOUT"
                    break
                if max_files_this_run is not None and processed_this_run >= max_files_this_run:
                    interrupted_status = "INCOMPLETE_LIMIT"
                    break
                try:
                    raw = path.read_bytes()
                    text = raw.decode("utf-8", errors="replace")
                except Exception as exc:
                    errors.append({"path": rel, "error": type(exc).__name__})
                    continue
                source_sha = sha_bytes(raw)
                scanned.append((rel, source_sha))
                completed.add(rel)
                processed_this_run += 1
                if path.suffix.casefold() == ".py":
                    python_count += 1

                scored_rows: list[dict[str, Any]] = []
                for kind in KIND_TO_ADAPTER:
                    scored = self._score_kind(kind, rel, text, {})
                    if scored and scored["state"] != "LOW_SIGNAL":
                        scored_rows.append(scored)

                symbols: dict[str, Any] = {}
                if scored_rows and path.suffix.casefold() == ".py" and len(raw) <= max_ast_bytes:
                    symbols = self._python_symbols(text)
                    python_ast_parsed += 1

                self._raw_signal_count += len(scored_rows)
                for scored in scored_rows:
                    kind = str(scored["kind"])
                    accepted, precision = self._precision_gate(scored, rel, text)
                    if not accepted:
                        self._precision_rejected_count += 1
                        continue
                    candidate_id = sha_bytes(f"{rel}|{source_sha}|{kind}".encode("utf-8"))[:24]
                    candidates.append({
                        "candidate_id": candidate_id,
                        "source_path": rel,
                        "source_sha256": source_sha,
                        "file_type": path.suffix.casefold(),
                        "python_symbols": symbols if path.suffix.casefold() == ".py" else None,
                        **scored,
                        "precision": precision,
                        "precision_gate": "PASS",
                        "binding_active": False,
                        "candidate_only": True,
                        "student_training_started": False,
                    })

                if len(scanned) % progress_every == 0:
                    print(f"R2554_PROGRESS FILES_SCANNED={len(scanned)} CANDIDATES={len(candidates)} RAW_SIGNALS={self._raw_signal_count} REJECTED={self._precision_rejected_count} LAST={rel}", flush=True)
                if len(scanned) % checkpoint_every == 0:
                    atomic_json(self.checkpoint_path, self._checkpoint_payload(
                        scanned=scanned, candidates=candidates, errors=errors, python_count=python_count,
                        python_ast_parsed=python_ast_parsed, started_monotonic=started, status="RUNNING", last_path=rel))
        except KeyboardInterrupt:
            interrupted_status = "INTERRUPTED"

        if interrupted_status:
            cp = self._checkpoint_payload(
                scanned=scanned, candidates=candidates, errors=errors, python_count=python_count,
                python_ast_parsed=python_ast_parsed, started_monotonic=started, status=interrupted_status, last_path=last_rel)
            atomic_json(self.checkpoint_path, cp)
            out = {
                "version": VERSION, "created_at": utcnow(), "status": interrupted_status,
                "files_scanned": len(scanned), "candidate_count": len(candidates),
                "raw_signal_count": int(getattr(self, "_raw_signal_count", len(candidates))),
                "precision_rejected_count": int(getattr(self, "_precision_rejected_count", 0)),
                "resource_wait_seconds": round(float(getattr(self, "_resource_wait_seconds", 0.0)), 3),
                "last_path": last_rel,
                "checkpoint": str(self.checkpoint_path), "activation_performed": False,
                "student_training_started": False, "next": "RERUN_DISCOVERY_WITH_RESUME_AFTER_RESOURCE_HEADROOM",
            }
            print(f"R2554_CHECKPOINT_SAVED={self.checkpoint_path}", flush=True)
            return out

        candidates.sort(key=lambda x: (-float(x["score"]), x["kind"], x["source_path"]))
        kind_counts = Counter(str(x["kind"]) for x in candidates)
        state_counts = Counter(str(x["state"]) for x in candidates)
        fingerprint = sha_bytes("\n".join(f"{p}:{h}" for p, h in sorted(scanned)).encode("utf-8"))
        report = {
            "version": VERSION,
            "created_at": utcnow(),
            "status": "PASS",
            "local_only": True,
            "candidate_only": True,
            "read_only_project_scan": True,
            "activation_performed": False,
            "math_physics_primary_foundation": True,
            "directory_pruning": True,
            "authoritative_surface_filter": True,
            "precision_candidate_gate": True,
            "adaptive_headroom_ewma_hysteresis": True,
            "incomplete_audit_fail_closed": True,
            "generated_analysis_tree_scanned": False,
            "sidecar_source_scanned": False,
            "pruned_directory_count": int(getattr(self, "_last_pruned_dir_count", 0)),
            "resumed": resume_state is not None,
            "files_scanned": len(scanned),
            "python_files_scanned": python_count,
            "python_ast_parsed": python_ast_parsed,
            "project_fingerprint_sha256": fingerprint,
            "candidate_count": len(candidates),
            "raw_signal_count": int(getattr(self, "_raw_signal_count", len(candidates))),
            "precision_rejected_count": int(getattr(self, "_precision_rejected_count", 0)),
            "precision_acceptance_rate": round(len(candidates) / max(1, int(getattr(self, "_raw_signal_count", len(candidates)))), 6),
            "resource_wait_seconds": round(float(getattr(self, "_resource_wait_seconds", 0.0)), 3),
            "checkpoint_migration": getattr(self, "_resume_migration", None),
            "state_counts": dict(state_counts),
            "kind_counts": dict(kind_counts),
            "scan_errors": errors[:100],
            "binding_candidates": candidates,
            "r254_service_expected": True,
            "student_training_started": False,
            "automatic_weight_training": False,
            "next": "REVIEW_R2554_PRECISION_BINDING_CANDIDATES_BEFORE_ANY_SOURCE_MUTATION",
        }
        atomic_json(self.latest_path, report)
        atomic_json(self.bindings_path, {
            "version": VERSION,
            "created_at": report["created_at"],
            "status": "CANDIDATES_ONLY",
            "project_fingerprint_sha256": fingerprint,
            "activation_allowed": False,
            "binding_active_count": 0,
            "candidates": candidates,
            "student_training_started": False,
        })
        try:
            if self.checkpoint_path.exists():
                self.checkpoint_path.unlink()
        except OSError:
            pass
        print(f"R2554_SCAN_COMPLETE FILES_SCANNED={len(scanned)} CANDIDATES={len(candidates)} PRUNED_DIRS={report['pruned_directory_count']}", flush=True)
        return report

    def audit(self) -> dict[str, Any]:
        if not self.bindings_path.exists():
            cp = load_json(self.checkpoint_path, {})
            if isinstance(cp, dict) and cp:
                return {
                    "version": VERSION,
                    "status": "INCOMPLETE_DISCOVERY",
                    "discovery_status": cp.get("status"),
                    "files_scanned": cp.get("files_scanned", 0),
                    "candidate_count": len(cp.get("candidates", [])) if isinstance(cp.get("candidates"), list) else 0,
                    "checked_candidates": 0,
                    "drifted": 0,
                    "missing": 0,
                    "binding_active_count": 0,
                    "activation_allowed": False,
                    "errors": [],
                    "student_training_started": False,
                }
        data = load_json(self.bindings_path, {})
        errors: list[dict[str, Any]] = []
        drifted = 0
        missing = 0
        checked = 0
        seen: set[str] = set()
        for row in data.get("candidates", []) if isinstance(data, dict) else []:
            if not isinstance(row, dict):
                continue
            cid = str(row.get("candidate_id") or "")
            if not cid or cid in seen:
                errors.append({"candidate_id": cid, "error": "duplicate_or_missing_candidate_id"})
                continue
            seen.add(cid)
            rel = str(row.get("source_path") or "")
            path = self.root / Path(rel)
            checked += 1
            if not path.exists():
                missing += 1
                errors.append({"candidate_id": cid, "path": rel, "error": "source_missing"})
                continue
            try:
                now = sha_bytes(path.read_bytes())
            except Exception as exc:
                errors.append({"candidate_id": cid, "path": rel, "error": type(exc).__name__})
                continue
            if now.upper() != str(row.get("source_sha256") or "").upper():
                drifted += 1
                errors.append({"candidate_id": cid, "path": rel, "error": "source_hash_drift"})
        status = "PASS" if not errors else "DRIFT_OR_MISSING"
        return {
            "version": VERSION,
            "status": status,
            "checked_candidates": checked,
            "drifted": drifted,
            "missing": missing,
            "binding_active_count": 0,
            "activation_allowed": False,
            "errors": errors[:100],
            "student_training_started": False,
        }

    def status(self) -> dict[str, Any]:
        latest = load_json(self.latest_path, {})
        bindings = load_json(self.bindings_path, {})
        checkpoint = load_json(self.checkpoint_path, {})
        if (not isinstance(latest, dict) or not latest) and isinstance(checkpoint, dict):
            latest = checkpoint
        return {
            "version": VERSION,
            "enabled": bool(self.config.get("enabled", True)),
            "local_only": True,
            "candidate_only": True,
            "read_only_project_scan": True,
            "activation_allowed": False,
            "last_scan_status": latest.get("status"),
            "files_scanned": latest.get("files_scanned", 0),
            "candidate_count": latest.get("candidate_count", len(latest.get("candidates", [])) if isinstance(latest.get("candidates"), list) else 0),
            "raw_signal_count": latest.get("raw_signal_count", 0),
            "precision_rejected_count": latest.get("precision_rejected_count", 0),
            "resource_wait_seconds": latest.get("resource_wait_seconds", 0.0),
            "state_counts": latest.get("state_counts", {}),
            "kind_counts": latest.get("kind_counts", {}),
            "project_fingerprint_sha256": latest.get("project_fingerprint_sha256"),
            "binding_active_count": bindings.get("binding_active_count", 0) if isinstance(bindings, dict) else 0,
            "student_training_started": False,
            "automatic_weight_training": False,
        }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(DEFAULT_ROOT))
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_discover = sub.add_parser("discover")
    p_discover.add_argument("--resume", action="store_true")
    p_discover.add_argument("--max-files-this-run", type=int, default=None)
    sub.add_parser("status")
    sub.add_parser("audit")
    args = parser.parse_args(argv)
    obj = RealProducerDiscoveryR255(root=args.root)
    if args.cmd == "discover":
        out = obj.discover(resume=bool(args.resume), max_files_this_run=args.max_files_this_run)
    elif args.cmd == "audit":
        out = obj.audit()
    else:
        out = obj.status()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if args.cmd == "audit" and out.get("status") != "PASS":
        return 3
    if args.cmd == "discover" and out.get("status") != "PASS":
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
