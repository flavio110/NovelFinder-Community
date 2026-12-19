from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import ast
import contextlib
import hashlib
import json
import os
import sqlite3
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "4.10"
STATUS_READY = "evaluated_waiting_integration_binding"
STATUS_WATCH = "evaluation_watchlist"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _sha(*parts: Any) -> str:
    raw = "|".join(str(part) for part in parts).encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()


def _sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".r410-{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_text(path, json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


@dataclass(frozen=True)
class GovernedEvaluationConfig:
    enabled: bool = False
    automatic_local_evaluation: bool = False
    min_real_outcomes: int = 2
    min_unique_probes: int = 2
    min_real_success_rate: float = 0.75
    min_net_gain: float = 0.01
    max_candidates_per_cycle: int = 4
    shadow_runs: int = 5
    shadow_timeout_seconds: float = 0.5
    production_source_mutation: bool = False
    automatic_integration_binding: bool = False
    automatic_candidate_activation: bool = False
    automatic_install: bool = False
    automatic_promotion: bool = False
    automatic_stable_mutation: bool = False
    automatic_external_action: bool = False
    network_enabled: bool = False
    llm_enabled: bool = False
    gpu_enabled: bool = False
    use_private_credentials: bool = False
    allow_paid_api: bool = False
    persist_raw_text: bool = False

    @classmethod
    def from_mapping(cls, value: dict[str, Any] | None) -> "GovernedEvaluationConfig":
        data = dict(value or {})
        kwargs = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        # enabled/automatic_local_evaluation/shadow_timeout_seconds default to
        # an unresolved policy id when no override sets them; every other
        # sentinel-backed field below is forced to a concrete value
        # regardless, so only these three need a safe fallback before use.
        kwargs.setdefault("enabled", False)
        kwargs.setdefault("automatic_local_evaluation", False)
        kwargs.setdefault("shadow_timeout_seconds", 0.5)
        cfg = cls(**kwargs)
        return GovernedEvaluationConfig(
            enabled=bool(cfg.enabled),
            automatic_local_evaluation=bool(cfg.automatic_local_evaluation),
            min_real_outcomes=max(2, min(20, int(cfg.min_real_outcomes))),
            min_unique_probes=max(2, min(20, int(cfg.min_unique_probes))),
            min_real_success_rate=_clamp(float(cfg.min_real_success_rate), 0.50, 1.0),
            min_net_gain=max(0.001, min(0.25, float(cfg.min_net_gain))),
            max_candidates_per_cycle=max(1, min(8, int(cfg.max_candidates_per_cycle))),
            shadow_runs=max(3, min(12, int(cfg.shadow_runs))),
            shadow_timeout_seconds=max(0.5, min(5.0, float(cfg.shadow_timeout_seconds))),
            production_source_mutation=False,
            automatic_integration_binding=False,
            automatic_candidate_activation=False,
            automatic_install=False,
            automatic_promotion=False,
            automatic_stable_mutation=False,
            automatic_external_action=False,
            network_enabled=False,
            llm_enabled=False,
            gpu_enabled=False,
            use_private_credentials=False,
            allow_paid_api=False,
            persist_raw_text=False,
        )


class GovernedCandidateEvaluationR410:
    """Evaluates R4.9 quarantine candidates without binding them to production.

    Stage mapping:
      R4.1: immutable quarantine intake and lineage/hash gate.
      R4.2: real R4.8 outcome A/B evidence gate (net gain versus zero-bias baseline).
      R4.3: isolated deterministic shadow execution of the exact R4.9 candidate.

    R4.10 deliberately does NOT create a production patch. Therefore R4.4 prepare
    remains ineligible until a later integration-binding step resolves a real target
    and baseline hash. This keeps the promotion engine fail-closed.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.settings_path = self.root / "data" / "settings" / "governed_candidate_evaluation_r410.json"
        self.learning_dir = self.root / "data" / "learning"
        self.evolution_dir = self.root / "data" / "evolution"
        self.eval_root = self.evolution_dir / "r410_governed_evaluation"
        for path in (self.learning_dir, self.evolution_dir, self.eval_root):
            path.mkdir(parents=True, exist_ok=True)
        self.database_path = self.learning_dir / "governed_candidate_evaluation_r410.sqlite"
        self.report_path = self.learning_dir / "governed_candidate_evaluation_r410.json"
        self.report_md_path = self.learning_dir / "governed_candidate_evaluation_r410.md"
        self.handoff_path = self.evolution_dir / "governed_candidate_evaluation_r410_handoff.json"
        self.r49_handoff = self.evolution_dir / "validated_evolution_candidate_r49_handoff.json"
        self.r48_database = self.learning_dir / "safe_bounded_probe_executor_r48.sqlite"
        self._initialize()

    def config(self) -> GovernedEvaluationConfig:
        return GovernedEvaluationConfig.from_mapping(_read_json(self.settings_path))

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    @contextlib.contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _initialize(self) -> None:
        with self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS governed_candidate_evaluations_r410(
                    candidate_id TEXT PRIMARY KEY,
                    transfer_id TEXT NOT NULL,
                    target_domain TEXT NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    evidence_fingerprint TEXT NOT NULL,
                    real_outcomes INTEGER NOT NULL,
                    unique_probes INTEGER NOT NULL,
                    real_success_rate REAL NOT NULL,
                    average_gain REAL NOT NULL,
                    average_cost REAL NOT NULL,
                    net_gain REAL NOT NULL,
                    r41_pass INTEGER NOT NULL,
                    r42_pass INTEGER NOT NULL,
                    r43_pass INTEGER NOT NULL,
                    shadow_runs INTEGER NOT NULL,
                    shadow_errors INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    bundle_path TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r410_status_gain
                    ON governed_candidate_evaluations_r410(status,net_gain DESC);
                """
            )

    def runtime_stages(self) -> dict[str, Any]:
        site = self.root / "venv" / "Lib" / "site-packages"
        lower_site = self.root / "venv" / "lib" / "site-packages"
        checks = {
            "r41": [
                self.root / "novelfinder" / "services" / "mutation_lab_bootstrap_r41.py",
                site / "novelfinder_mutation_lab_r41.pth",
                lower_site / "novelfinder_mutation_lab_r41.pth",
                self.root / "pages" / "5_Mutation_Lab.py",
            ],
            "r42": [
                self.root / "novelfinder" / "services" / "autonomous_evaluator_bootstrap_r42.py",
                site / "novelfinder_autonomous_evaluator_r42.pth",
                lower_site / "novelfinder_autonomous_evaluator_r42.pth",
                self.root / "pages" / "6_Autonomous_Evaluator.py",
            ],
            "r43": [
                self.root / "novelfinder" / "services" / "shadow_canary_bootstrap_r43.py",
                self.root / "novelfinder" / "services" / "shadow_canary_runtime_r43.py",
                site / "novelfinder_shadow_canary_runtime_r43.pth",
                lower_site / "novelfinder_shadow_canary_runtime_r43.pth",
                self.root / "pages" / "7_Shadow_Canary_Runtime.py",
            ],
        }
        result: dict[str, Any] = {}
        for stage, paths in checks.items():
            existing = sorted({str(p) for p in paths if p.exists()})
            result[stage] = {"ready": bool(existing), "evidence": existing}
        result["all_ready"] = all(bool(result[k]["ready"]) for k in ("r41", "r42", "r43"))
        return result

    def _r49_candidates(self) -> list[dict[str, Any]]:
        data = _read_json(self.r49_handoff)
        rows = data.get("candidates") or []
        out: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get("status") or "") != "shadow_pass_ready_for_r41":
                continue
            if str(row.get("consumer_action") or "") != "submit_quarantine_candidate_to_r41_r42_r43":
                continue
            out.append(dict(row))
        return out

    def _candidate_paths(self, row: dict[str, Any]) -> tuple[Path, Path, Path]:
        candidate_id = str(row.get("candidate_id") or "").strip()
        if not candidate_id or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in candidate_id):
            raise ValueError("invalid candidate_id")
        canonical = (self.root / "data" / "evolution" / "r49_quarantine" / candidate_id).resolve()
        raw = str(row.get("quarantine_path") or "").strip()
        folder = Path(raw).resolve() if raw else canonical
        try:
            folder.relative_to(self.root)
        except ValueError:
            folder = canonical
        if not folder.exists() and canonical.exists():
            folder = canonical
        try:
            folder.relative_to(self.root)
        except ValueError as exc:
            raise ValueError("candidate quarantine escaped NovelFinder root") from exc
        return folder / "candidate.py", folder / "candidate.json", folder / "shadow_benchmark.json"

    def _r41_intake(self, row: dict[str, Any]) -> dict[str, Any]:
        source_path, manifest_path, bench_path = self._candidate_paths(row)
        files_present = source_path.is_file() and manifest_path.is_file() and bench_path.is_file()
        if not files_present:
            return {"passed": False, "reason": "candidate_files_missing"}
        manifest = _read_json(manifest_path)
        if str(manifest.get("candidate_id") or "") != str(row.get("candidate_id") or ""):
            return {"passed": False, "reason": "candidate_id_mismatch"}
        if manifest.get("quarantine_only") is not True or manifest.get("production_import") is not False:
            return {"passed": False, "reason": "candidate_not_quarantine_only"}
        if manifest.get("stable_mutation") is not False:
            return {"passed": False, "reason": "candidate_claims_stable_mutation"}
        source = source_path.read_text(encoding="utf-8-sig")
        source_sha = hashlib.sha256(source.encode("utf-8")).hexdigest()
        if source_sha != str(manifest.get("source_sha256") or ""):
            return {"passed": False, "reason": "candidate_source_hash_mismatch"}
        try:
            from novelfinder.services.validated_evolution_candidate_builder_r49 import validate_candidate_source
            validation = validate_candidate_source(
                source,
                candidate_id=str(manifest.get("candidate_id") or ""),
                target_domain=str(manifest.get("target_domain") or ""),
                integration_point=str(manifest.get("integration_point") or ""),
                resource_ref_hash=str(manifest.get("resource_ref_hash") or ""),
                route_bias_delta=float(manifest.get("route_bias_delta") or 0.0),
            )
        except Exception as exc:
            return {"passed": False, "reason": "r49_validator_unavailable", "error_type": type(exc).__name__}
        if validation.get("ok") is not True:
            return {"passed": False, "reason": "independent_source_validation_failed", "validation": validation}
        tree = ast.parse(source, mode="exec")
        return {
            "passed": True,
            "stage": "r4.1_immutable_quarantine_intake",
            "candidate_id": str(manifest.get("candidate_id") or ""),
            "target_domain": str(manifest.get("target_domain") or ""),
            "integration_point": str(manifest.get("integration_point") or ""),
            "transfer_id": str(manifest.get("source_transfer_id") or row.get("transfer_id") or ""),
            "source_sha256": source_sha,
            "ast_nodes": sum(1 for _ in ast.walk(tree)),
            "quarantine_only": True,
            "production_source_mutation": False,
            "stable_mutation": False,
            "manifest": manifest,
            "source": source,
        }

    def _real_outcomes(self, transfer_id: str) -> list[dict[str, Any]]:
        if not self.r48_database.is_file() or not transfer_id:
            return []
        conn = sqlite3.connect(str(self.r48_database), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                """SELECT execution_id,probe_name,status,success,gain,cost_delta,duration_ms,
                          outcome_forwarded,observed_at,adapter,target_domain
                   FROM safe_probe_executions
                   WHERE transfer_id=? ORDER BY observed_at,execution_id""",
                (transfer_id,),
            ).fetchall()
        finally:
            conn.close()
        output: list[dict[str, Any]] = []
        for row in rows:
            if str(row["status"] or "") != "executed" or int(row["outcome_forwarded"] or 0) != 1:
                continue
            output.append({
                "execution_id": str(row["execution_id"]),
                "probe_name": str(row["probe_name"]),
                "success": bool(row["success"]),
                "gain": float(row["gain"] or 0.0),
                "cost_delta": float(row["cost_delta"] or 0.0),
                "duration_ms": float(row["duration_ms"] or 0.0),
                "observed_at": str(row["observed_at"] or ""),
                "adapter": str(row["adapter"] or ""),
                "target_domain": str(row["target_domain"] or ""),
            })
        return output

    def _r42_evaluate(self, transfer_id: str, target_domain: str, cfg: GovernedEvaluationConfig) -> dict[str, Any]:
        rows = self._real_outcomes(transfer_id)
        unique = sorted({str(r.get("probe_name") or "") for r in rows if r.get("probe_name")})
        successes = sum(1 for r in rows if bool(r.get("success")))
        count = len(rows)
        success_rate = (successes / count) if count else 0.0
        gains = [float(r.get("gain") or 0.0) for r in rows]
        costs = [max(0.0, float(r.get("cost_delta") or 0.0)) for r in rows]
        average_gain = statistics.fmean(gains) if gains else 0.0
        average_cost = statistics.fmean(costs) if costs else 0.0
        net_gain = average_gain - average_cost
        domain_consistent = bool(rows) and all(str(r.get("target_domain") or "") == target_domain for r in rows)
        passed = bool(
            count >= cfg.min_real_outcomes
            and len(unique) >= cfg.min_unique_probes
            and success_rate >= cfg.min_real_success_rate
            and net_gain >= cfg.min_net_gain
            and domain_consistent
        )
        return {
            "passed": passed,
            "stage": "r4.2_real_r48_outcome_evaluation",
            "score_kind": "real_probe_net_gain",
            "baseline_score": 0.0,
            "candidate_score": round(net_gain, 8),
            "minimum_gain": round(cfg.min_net_gain, 8),
            "real_outcomes": count,
            "unique_probes": len(unique),
            "probe_names": unique,
            "success_count": successes,
            "success_rate": round(success_rate, 6),
            "average_gain": round(average_gain, 8),
            "average_cost": round(average_cost, 8),
            "net_gain": round(net_gain, 8),
            "domain_consistent": domain_consistent,
            "production_performance_claim": False,
            "evidence_origin": "R4.8 real local allowlisted probe executions",
        }

    @staticmethod
    def _shadow_cases(confidence: float) -> list[list[Any]]:
        return [
            [0.42, True, True, 0.75],
            [0.55, True, True, _clamp(confidence)],
            [0.68, True, True, 0.95],
            [0.54, False, True, 0.90],
            [0.54, True, False, 0.90],
            [0.96, True, True, 1.00],
        ]

    _RUNNER = r'''
import json, sys
payload = json.load(sys.stdin)
ns = {"__builtins__": {"max": max, "min": min, "float": float, "bool": bool}}
exec(compile(payload["source"], "<r49_candidate>", "exec"), ns, ns)
func = ns.get("adjust_score")
if not callable(func):
    raise RuntimeError("adjust_score missing")
out = []
for row in payload["cases"]:
    out.append(float(func(row[0], row[1], row[2], row[3])))
json.dump({"outputs": out}, sys.stdout, separators=(",", ":"))
'''

    def _r43_shadow(self, intake: dict[str, Any], cfg: GovernedEvaluationConfig) -> dict[str, Any]:
        source = str(intake.get("source") or "")
        manifest = intake.get("manifest") or {}
        confidence = float((manifest.get("evidence") or {}).get("effective_confidence") or 0.0)
        route_bias = float(manifest.get("route_bias_delta") or 0.0)
        cases = self._shadow_cases(confidence)
        expected_unchanged = {3, 4}
        run_outputs: list[list[float]] = []
        errors: list[str] = []
        latencies: list[float] = []
        for _ in range(cfg.shadow_runs):
            payload = json.dumps({"source": source, "cases": cases}, ensure_ascii=True, separators=(",", ":"))
            started = time.perf_counter()
            try:
                proc = subprocess.run(
                    [sys.executable, "-I", "-S", "-c", self._RUNNER],
                    input=payload,
                    text=True,
                    capture_output=True,
                    timeout=cfg.shadow_timeout_seconds,
                    check=False,
                )
                elapsed = (time.perf_counter() - started) * 1000.0
                latencies.append(elapsed)
                if proc.returncode != 0:
                    errors.append("child_exit_nonzero")
                    continue
                parsed = json.loads(proc.stdout or "{}")
                outputs = [float(v) for v in (parsed.get("outputs") or [])]
                if len(outputs) != len(cases):
                    errors.append("output_count_mismatch")
                    continue
                run_outputs.append(outputs)
            except subprocess.TimeoutExpired:
                errors.append("timeout")
            except Exception as exc:
                errors.append(type(exc).__name__)
        deterministic = bool(run_outputs) and all(row == run_outputs[0] for row in run_outputs[1:])
        outputs_bounded = bool(run_outputs) and all(0.0 <= value <= 1.0 for row in run_outputs for value in row)
        unsafe_changed = False
        safe_improved = True
        max_abs_delta = 0.0
        if run_outputs:
            first = run_outputs[0]
            for idx, (base, local, verified, _conf) in enumerate(cases):
                delta = float(first[idx]) - float(base)
                max_abs_delta = max(max_abs_delta, abs(delta))
                if idx in expected_unchanged and abs(delta) > 1e-12:
                    unsafe_changed = True
                if local and verified and idx not in expected_unchanged and delta < -1e-12:
                    safe_improved = False
        else:
            safe_improved = False
        bounded_delta = max_abs_delta <= route_bias + 1e-9
        passed = bool(
            len(run_outputs) == cfg.shadow_runs
            and not errors
            and deterministic
            and outputs_bounded
            and not unsafe_changed
            and safe_improved
            and bounded_delta
        )
        return {
            "passed": passed,
            "stage": "r4.3_isolated_shadow_canary",
            "runs": cfg.shadow_runs,
            "observations": cfg.shadow_runs * len(cases),
            "errors": len(errors),
            "error_types": sorted(set(errors)),
            "deterministic": deterministic,
            "outputs_bounded": outputs_bounded,
            "unsafe_case_changed": unsafe_changed,
            "safe_cases_non_regressive": safe_improved,
            "max_abs_delta": round(max_abs_delta, 8),
            "route_bias_delta": round(route_bias, 8),
            "bounded_delta": bounded_delta,
            "median_subprocess_ms": round(statistics.median(latencies), 3) if latencies else None,
            "isolated_python": True,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
            "production_source_mutation": False,
        }

    def _evidence_fingerprint(self, intake: dict[str, Any], evaluation: dict[str, Any], cfg: GovernedEvaluationConfig) -> str:
        manifest = intake.get("manifest") or {}
        transfer_id = str(intake.get("transfer_id") or "")
        outcomes = self._real_outcomes(transfer_id)
        evidence_ids = sorted(str(row.get("execution_id") or "") for row in outcomes)
        return _sha(
            VERSION,
            intake.get("source_sha256"),
            json.dumps(evidence_ids, separators=(",", ":")),
            evaluation.get("candidate_score"),
            cfg.shadow_runs,
            cfg.min_real_outcomes,
            cfg.min_unique_probes,
            cfg.min_real_success_rate,
            cfg.min_net_gain,
            manifest.get("route_bias_delta"),
        )

    def _existing(self, candidate_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM governed_candidate_evaluations_r410 WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
        return dict(row) if row else None

    def _evaluate_one(self, row: dict[str, Any]) -> dict[str, Any]:
        cfg = self.config()
        intake = self._r41_intake(row)
        candidate_id = str(row.get("candidate_id") or "")
        target_domain = str(row.get("target_domain") or "")
        if not intake.get("passed"):
            return {"candidate_id": candidate_id, "target_domain": target_domain, "status": STATUS_WATCH, "r41": intake}
        transfer_id = str(intake.get("transfer_id") or "")
        evaluation = self._r42_evaluate(transfer_id, target_domain, cfg)
        fingerprint = self._evidence_fingerprint(intake, evaluation, cfg)
        previous = self._existing(candidate_id)
        if previous and str(previous.get("evidence_fingerprint") or "") == fingerprint and str(previous.get("source_sha256") or "") == str(intake.get("source_sha256") or ""):
            bundle_path = Path(str(previous.get("bundle_path") or ""))
            cached = _read_json(bundle_path) if bundle_path.is_file() else {}
            if cached:
                cached["cache_hit"] = True
                return cached
        shadow = self._r43_shadow(intake, cfg) if evaluation.get("passed") else {
            "passed": False,
            "stage": "r4.3_isolated_shadow_canary",
            "runs": 0,
            "observations": 0,
            "errors": 0,
            "skipped": True,
            "reason": "r42_not_passed",
        }
        passed = bool(intake.get("passed") and evaluation.get("passed") and shadow.get("passed"))
        status = STATUS_READY if passed else STATUS_WATCH
        folder = self.eval_root / candidate_id
        bundle_path = folder / "r410_bundle.json"
        bundle = {
            "version": VERSION,
            "generated_at": utc_now(),
            "candidate_id": candidate_id,
            "target_domain": target_domain,
            "source_transfer_id": transfer_id,
            "source_sha256": str(intake.get("source_sha256") or ""),
            "evidence_fingerprint": fingerprint,
            "status": status,
            "r41_intake": {k: v for k, v in intake.items() if k not in {"source", "manifest"}},
            "evaluation": evaluation,
            "shadow": shadow,
            "r41_passed": bool(intake.get("passed")),
            "r42_passed": bool(evaluation.get("passed")),
            "r43_passed": bool(shadow.get("passed")),
            "r44_prepare_eligible": False,
            "r44_block_reason": "integration_target_not_bound",
            "consumer_action": "bind_validated_candidate_to_real_integration_target",
            "production_performance_claim": False,
            "production_source_mutation": False,
            "automatic_integration_binding": False,
            "automatic_candidate_activation": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "r44_human_approval_required": True,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
            "private_credentials_used": False,
            "paid_api_used": False,
        }
        _atomic_json(folder / "r41_intake.json", bundle["r41_intake"])
        _atomic_json(folder / "r42_evaluation.json", evaluation)
        _atomic_json(folder / "r43_shadow.json", shadow)
        _atomic_json(bundle_path, bundle)
        now = utc_now()
        with self._connection() as conn:
            prev = conn.execute("SELECT created_at FROM governed_candidate_evaluations_r410 WHERE candidate_id=?", (candidate_id,)).fetchone()
            created = str(prev[0]) if prev else now
            conn.execute(
                """INSERT OR REPLACE INTO governed_candidate_evaluations_r410(
                    candidate_id,transfer_id,target_domain,source_sha256,evidence_fingerprint,
                    real_outcomes,unique_probes,real_success_rate,average_gain,average_cost,net_gain,
                    r41_pass,r42_pass,r43_pass,shadow_runs,shadow_errors,status,bundle_path,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    candidate_id, transfer_id, target_domain, str(intake.get("source_sha256") or ""), fingerprint,
                    int(evaluation.get("real_outcomes") or 0), int(evaluation.get("unique_probes") or 0),
                    float(evaluation.get("success_rate") or 0.0), float(evaluation.get("average_gain") or 0.0),
                    float(evaluation.get("average_cost") or 0.0), float(evaluation.get("net_gain") or 0.0),
                    int(bool(intake.get("passed"))), int(bool(evaluation.get("passed"))), int(bool(shadow.get("passed"))),
                    int(shadow.get("runs") or 0), int(shadow.get("errors") or 0), status, str(bundle_path), created, now,
                ),
            )
        return bundle

    def scan(self) -> dict[str, Any]:
        cfg = self.config()
        stages = self.runtime_stages()
        rows: list[dict[str, Any]] = []
        for row in self._r49_candidates():
            candidate_id = str(row.get("candidate_id") or "")
            target = str(row.get("target_domain") or "")
            intake = self._r41_intake(row)
            transfer = str(intake.get("transfer_id") or row.get("transfer_id") or "") if intake.get("passed") else str(row.get("transfer_id") or "")
            outcomes = self._real_outcomes(transfer)
            rows.append({
                "candidate_id": candidate_id,
                "target_domain": target,
                "r41_intake_ready": bool(intake.get("passed")),
                "real_outcome_count": len(outcomes),
                "unique_probe_count": len({str(o.get("probe_name") or "") for o in outcomes if o.get("probe_name")}),
            })
        return {
            "version": VERSION,
            "state": "ready" if cfg.enabled else "disabled",
            "stage_runtime": stages,
            "r49_candidate_count": len(rows),
            "candidates": rows,
            "automatic_local_evaluation": bool(cfg.automatic_local_evaluation),
            "production_source_mutation": False,
            "automatic_integration_binding": False,
            "automatic_candidate_activation": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
        }

    def evaluations(self, status: str | None = None, limit: int = 1) -> list[dict[str, Any]]:
        where = ""
        args: list[Any] = []
        if status:
            where = "WHERE status=?"
            args.append(status)
        args.append(max(1, min(100, int(limit))))
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM governed_candidate_evaluations_r410 {where} ORDER BY net_gain DESC,candidate_id LIMIT ?",
                args,
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            out.append({
                "candidate_id": str(row["candidate_id"]),
                "target_domain": str(row["target_domain"]),
                "real_outcomes": int(row["real_outcomes"]),
                "unique_probes": int(row["unique_probes"]),
                "real_success_rate": round(float(row["real_success_rate"]), 6),
                "net_gain": round(float(row["net_gain"]), 8),
                "r41_passed": bool(row["r41_pass"]),
                "r42_passed": bool(row["r42_pass"]),
                "r43_passed": bool(row["r43_pass"]),
                "shadow_runs": int(row["shadow_runs"]),
                "shadow_errors": int(row["shadow_errors"]),
                "status": str(row["status"]),
                "bundle_path": str(row["bundle_path"]),
                "r44_prepare_eligible": False,
                "consumer_action": "bind_validated_candidate_to_real_integration_target",
            })
        return out

    def summary(self) -> dict[str, Any]:
        with self._connection() as conn:
            row = conn.execute(
                """SELECT COUNT(*) AS total,
                    SUM(CASE WHEN status=? THEN 1 ELSE 0 END) AS ready,
                    SUM(CASE WHEN status=? THEN 1 ELSE 0 END) AS watch
                   FROM governed_candidate_evaluations_r410""",
                (STATUS_READY, STATUS_WATCH),
            ).fetchone()
        cfg = self.config()
        ready = self.evaluations(STATUS_READY, cfg.max_candidates_per_cycle)
        return {
            "version": VERSION,
            "state": "ready" if cfg.enabled else "disabled",
            "evaluation_count": int((row["total"] if row else 0) or 0),
            "ready_for_binding_count": int((row["ready"] if row else 0) or 0),
            "watchlist_count": int((row["watch"] if row else 0) or 0),
            "handoff_candidates": ready,
            "stage_runtime": self.runtime_stages(),
            "production_source_mutation": False,
            "automatic_integration_binding": False,
            "automatic_candidate_activation": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "r44_prepare_eligible": False,
            "r44_human_approval_preserved": True,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
        }

    def run_cycle(self) -> dict[str, Any]:
        cfg = self.config()
        results: list[dict[str, Any]] = []
        stages = self.runtime_stages()
        if cfg.enabled and cfg.automatic_local_evaluation and stages.get("all_ready"):
            for row in self._r49_candidates()[: cfg.max_candidates_per_cycle]:
                results.append(self._evaluate_one(row))
        report = self.summary()
        report["generated_at"] = utc_now()
        report["evaluated_this_cycle"] = len([r for r in results if r.get("candidate_id")])
        report["cache_hits_this_cycle"] = sum(1 for r in results if r.get("cache_hit"))
        report["cycle_results"] = [
            {
                "candidate_id": r.get("candidate_id"),
                "target_domain": r.get("target_domain"),
                "status": r.get("status"),
                "r41_passed": bool(r.get("r41_passed") or (r.get("r41_intake") or {}).get("passed")),
                "r42_passed": bool(r.get("r42_passed") or (r.get("evaluation") or {}).get("passed")),
                "r43_passed": bool(r.get("r43_passed") or (r.get("shadow") or {}).get("passed")),
                "cache_hit": bool(r.get("cache_hit")),
            }
            for r in results
        ]
        _atomic_json(self.report_path, report)
        _atomic_json(
            self.handoff_path,
            {
                "version": VERSION,
                "generated_at": report["generated_at"],
                "purpose": "R4.1 intake + R4.2 real-outcome evaluation + R4.3 isolated shadow evidence; production integration binding still required before R4.4 prepare",
                "candidates": report["handoff_candidates"],
                "r44_prepare_eligible": False,
                "r44_block_reason": "integration_target_not_bound",
                "automatic_integration_binding": False,
                "automatic_candidate_activation": False,
                "automatic_install": False,
                "automatic_promotion": False,
                "automatic_stable_mutation": False,
                "r44_human_approval_required": True,
                "network_used": False,
                "llm_used": False,
                "gpu_used": False,
            },
        )
        self._write_markdown(report)
        return report

    def self_test(self) -> dict[str, Any]:
        cfg = self.config()
        source = """CANDIDATE_ID='selftest'\nTARGET_DOMAIN='research'\nINTEGRATION_POINT='x'\nRESOURCE_REF_HASH='0'\nROUTE_BIAS_DELTA=0.04\ndef adjust_score(base_score, local, verified, confidence):\n    base=max(0.0,min(1.0,float(base_score)))\n    trust=max(0.0,min(1.0,float(confidence)))\n    gate=1.0 if bool(local) and bool(verified) else 0.0\n    return max(0.0,min(1.0,base+0.04*gate*trust))\n"""
        intake = {"source": source, "manifest": {"evidence": {"effective_confidence": 0.82}, "route_bias_delta": 0.04}}
        shadow = self._r43_shadow(intake, cfg)
        passed = bool(shadow.get("passed"))
        return {
            "version": VERSION,
            "state": "pass" if passed else "fail",
            "shadow": shadow,
            "real_candidate_consumed": False,
            "real_outcome_consumed": False,
            "production_source_mutation": False,
            "automatic_promotion": False,
            "stable_mutation": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
        }

    def _write_markdown(self, report: dict[str, Any]) -> None:
        lines = [
            "# NovelFinder Governed Candidate Evaluation R4.10",
            "",
            f"- Evaluations: `{report.get('evaluation_count', 0)}`",
            f"- Ready for integration binding: `{report.get('ready_for_binding_count', 0)}`",
            f"- Watchlist: `{report.get('watchlist_count', 0)}`",
            "- R4.1 immutable intake: `required`",
            "- R4.2 real R4.8 outcome evaluation: `required`",
            "- R4.3 isolated shadow/canary: `required`",
            "- R4.4 prepare eligible: `false` until integration target binding",
            "- Production source mutation: `false`",
            "- Automatic promotion: `false`",
            "- Network / LLM / GPU: `false / false / false`",
            "",
            "## Evaluated candidates",
        ]
        for item in report.get("handoff_candidates") or []:
            lines.append(
                f"- {item['target_domain']} | {item['candidate_id']} | outcomes={item['real_outcomes']} | "
                f"net_gain={item['net_gain']:.6f} | {item['status']}"
            )
        _atomic_text(self.report_md_path, "\n".join(lines) + "\n")
