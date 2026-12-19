from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from novelfinder.services.safe_io import atomic_write_json


VERSION = "4.3.1"
ELIGIBLE_STATES = {"structurally_approved", "functionally_approved"}
SAFE_COPY_SUFFIXES = {".py", ".json", ".txt", ".toml", ".yaml", ".yml"}
BLOCKED_NAMES = {
    ".env",
    "credentials.json",
    "client_secret.json",
    "cookies.txt",
    "token.json",
}
BLOCKED_NAME_MARKERS = ("credential", "secret", "token", "cookie", "password", "api_key")


def utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _clean(value: Any, maximum: int = 1200) -> str:
    return " ".join(str(value or "").split())[:maximum]


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _redact(value: Any, *, key: str = "", depth: int = 0) -> Any:
    markers = ("token", "secret", "password", "cookie", "api_key", "credential")
    if any(marker in str(key).casefold() for marker in markers):
        return "[REDACTED]"
    if depth >= 5:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {
            _clean(name, 120): _redact(item, key=str(name), depth=depth + 1)
            for name, item in list(value.items())[:100]
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item, depth=depth + 1) for item in list(value)[:100]]
    if isinstance(value, str):
        return _clean(value, 1800)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _clean(value, 500)


@dataclass(frozen=True)
class ShadowCanaryPolicy:
    enabled: bool = field(default_factory=lambda: policy_site_value('legacy.novelfinder.services.shadow_canary_runtime_r43.enabled.L80', 'site_364bda7c03fc432d9986ee55', expected_type=bool))
    automatic_canary: bool = field(default_factory=lambda: policy_site_value('legacy.novelfinder.services.shadow_canary_runtime_r43.automatic_canary.L81', 'site_a8b02da0f6d5b3032f00c724', expected_type=bool))
    maximum_canaries_per_cycle: int = 1
    scope_percent: int = 5
    worker_timeout_seconds: int = 30
    maximum_snapshot_bytes: int = 32_000_000
    maximum_latency_regression_percent: float = 25.0
    maximum_memory_regression_mb: float = 64.0
    isolated_candidate_execution: bool = True
    network_in_canary: bool = False
    direct_stable_mutation: bool = False
    automatic_promotion: bool = False
    external_spending: bool = False

    def normalized(self) -> "ShadowCanaryPolicy":
        return ShadowCanaryPolicy(
            enabled=bool(self.enabled),
            automatic_canary=bool(self.automatic_canary),
            maximum_canaries_per_cycle=max(1, min(2, int(self.maximum_canaries_per_cycle))),
            scope_percent=max(1, min(10, int(self.scope_percent))),
            worker_timeout_seconds=max(5, min(90, int(self.worker_timeout_seconds))),
            maximum_snapshot_bytes=max(
                1_000_000, min(64_000_000, int(self.maximum_snapshot_bytes))
            ),
            maximum_latency_regression_percent=max(
                0.0, min(100.0, float(self.maximum_latency_regression_percent))
            ),
            maximum_memory_regression_mb=max(
                0.0, min(512.0, float(self.maximum_memory_regression_mb))
            ),
            isolated_candidate_execution=True,
            network_in_canary=False,
            direct_stable_mutation=False,
            automatic_promotion=False,
            external_spending=False,
        )


class ShadowCanaryRuntime:
    """Execute tiny paired canaries without importing a candidate into Stable."""

    def __init__(self, root: Path | str, database: Path | None = None) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "evolution_shadow_canary_r43"
        self.sessions = self.base / "sessions"
        self.database = database or self.base / "canaries.sqlite"
        self.policy_path = policy_dynamic_value('dyn_658b1e1de2582f9ccf5ff592', self.root / "data" / "settings" / "shadow_canary_r43.json")
        self.sessions.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def policy(self) -> ShadowCanaryPolicy:
        try:
            value = json.loads(self.policy_path.read_text(encoding="utf-8-sig"))
            raw = value if isinstance(value, dict) else {}
        except (OSError, UnicodeError, ValueError, TypeError):
            raw = {}
        defaults = asdict(ShadowCanaryPolicy())
        selected = {name: raw.get(name, default) for name, default in defaults.items()}
        try:
            return ShadowCanaryPolicy(**selected).normalized()
        except (TypeError, ValueError):
            return ShadowCanaryPolicy().normalized()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=20)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=20000")
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.DatabaseError:
            pass
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS shadow_canaries(
                    canary_id TEXT PRIMARY KEY,
                    candidate_id TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    scope_percent INTEGER NOT NULL,
                    baseline_json TEXT NOT NULL DEFAULT '{}',
                    candidate_json TEXT NOT NULL DEFAULT '{}',
                    decision_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_shadow_canaries_status
                ON shadow_canaries(status, updated_at DESC);
                """
            )

    @staticmethod
    def _serialized(value: Any) -> str:
        return json.dumps(_redact(value), ensure_ascii=False, default=str)[:100000]

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {}
        item = dict(row)
        for name in ("baseline_json", "candidate_json", "decision_json"):
            try:
                item[name[:-5]] = json.loads(str(item.pop(name) or "{}"))
            except (TypeError, ValueError):
                item[name[:-5]] = {}
        return item

    def _record(
        self,
        *,
        candidate_id: str,
        kind: str,
        status: str,
        baseline: dict[str, Any],
        measured: dict[str, Any],
        decision: dict[str, Any],
    ) -> dict[str, Any]:
        canary_id = "r43-" + hashlib.sha256(candidate_id.encode("utf-8")).hexdigest()[:20]
        now = time.time()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO shadow_canaries(
                    canary_id, candidate_id, kind, status, scope_percent,
                    baseline_json, candidate_json, decision_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(candidate_id) DO UPDATE SET
                    status=excluded.status,
                    baseline_json=excluded.baseline_json,
                    candidate_json=excluded.candidate_json,
                    decision_json=excluded.decision_json,
                    updated_at=excluded.updated_at
                """,
                (
                    canary_id,
                    candidate_id,
                    _clean(kind, 80),
                    _clean(status, 80),
                    self.policy().scope_percent,
                    self._serialized(baseline),
                    self._serialized(measured),
                    self._serialized(decision),
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM shadow_canaries WHERE candidate_id=?", (candidate_id,)
            ).fetchone()
        return self._row(row)

    def _already_processed(self, candidate_id: str) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM shadow_canaries WHERE candidate_id=?", (candidate_id,)
            ).fetchone()
        return row is not None

    def route_to_canary(self, candidate_id: str, operation_id: str) -> bool:
        identity = f"{candidate_id}:{operation_id}".encode("utf-8")
        bucket = int(hashlib.sha256(identity).hexdigest()[:8], 16) % 100
        return bucket < self.policy().scope_percent

    @staticmethod
    def _target_for_path(relative: str) -> str:
        normalized = relative.replace("\\", "/").strip("/")
        if normalized.startswith("novelfinder/") and normalized.endswith(".py"):
            return normalized[:-3].replace("/", ".")
        if normalized.startswith("pages/") and normalized.endswith(".py"):
            return "file:" + normalized
        raise ValueError(f"fonte nao suportada no canario: {relative}")

    def _copy_runtime(self, destination: Path) -> int:
        policy = policy_dynamic_value('dyn_8e8528c8145a2ffa1da48fd3', self.policy())
        total = 0
        for top in ("novelfinder", "pages"):
            source_root = self.root / top
            if not source_root.is_dir():
                continue
            for source in sorted(source_root.rglob("*")):
                if not source.is_file():
                    continue
                if "__pycache__" in source.parts or source.suffix.casefold() not in SAFE_COPY_SUFFIXES:
                    continue
                if source.name.casefold() in BLOCKED_NAMES:
                    continue
                if any(marker in source.name.casefold() for marker in BLOCKED_NAME_MARKERS):
                    continue
                size = source.stat().st_size
                total += size
                if total > policy.maximum_snapshot_bytes:
                    raise RuntimeError("snapshot do canario excede o limite economico")
                relative = source.relative_to(self.root)
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        if not (destination / "novelfinder").is_dir():
            raise RuntimeError("pacote novelfinder ausente no snapshot")
        return total

    @staticmethod
    def _safe_remove_tree(path: Path) -> None:
        for attempt in range(8):
            try:
                shutil.rmtree(path, ignore_errors=False)
                return
            except FileNotFoundError:
                return
            except PermissionError:
                if attempt == 7:
                    return
                time.sleep(0.1 * (attempt + 1))

    def _worker_python(self) -> Path:
        configured = self.root / "venv" / "Scripts" / "python.exe"
        return configured if configured.is_file() else Path(sys.executable)

    def _run_worker(
        self,
        *,
        runtime_root: Path,
        targets: list[str],
        session: Path,
        label: str,
    ) -> dict[str, Any]:
        worker = policy_dynamic_value('dyn_bffe3a705208741531adbf75', Path(__file__).with_name("shadow_canary_worker_r43.py").resolve())
        if not worker.is_file():
            raise RuntimeError("trabalhador isolado R4.3 ausente")
        job = session / f"{label}_job.json"
        output = session / f"{label}_result.json"
        site_packages = self.root / "venv" / "Lib" / "site-packages"
        atomic_write_json(
            job,
            {
                "runtime_root": str(runtime_root),
                "stable_root": str(self.root),
                "site_packages": str(site_packages),
                "targets": targets,
            },
            indent=2,
            attempts=12,
        )
        environment: dict[str, str] = {}
        for name in ("SystemRoot", "WINDIR", "TEMP", "TMP", "PATH", "PATHEXT", "COMSPEC"):
            if os.environ.get(name):
                environment[name] = str(os.environ[name])
        environment.update(
            {
                "PYTHONDONTWRITEBYTECODE": "1",
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "NO_PROXY": "*",
                "CUDA_VISIBLE_DEVICES": "",
                "NOVELFINDER_DISABLE_EVOLUTION_CONTROL_PLANE": "1",
                "NOVELFINDER_DISABLE_MUTATION_LAB": "1",
                "NOVELFINDER_DISABLE_AUTONOMOUS_EVALUATOR": "1",
                "NOVELFINDER_DISABLE_SHADOW_CANARY": "1",
            }
        )
        isolated_temp = runtime_root / "_tmp"
        isolated_temp.mkdir(parents=True, exist_ok=True)
        environment["TEMP"] = str(isolated_temp)
        environment["TMP"] = str(isolated_temp)
        flags = 0
        if os.name == "nt":
            flags |= int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
            flags |= int(getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        completed = subprocess.run(
            [
                str(self._worker_python()),
                "-I",
                "-S",
                str(worker),
                "--job",
                str(job),
                "--output",
                str(output),
            ],
            cwd=session,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=self.policy().worker_timeout_seconds,
            check=False,
            creationflags=flags,
        )
        if not output.is_file():
            return {
                "ok": False,
                "errors": [
                    {
                        "error_type": "WorkerFailed",
                        "error": _clean((completed.stderr or completed.stdout), 1600),
                    }
                ],
                "returncode": completed.returncode,
                "network_used": False,
                "stable_root_written": False,
            }
        try:
            value = json.loads(output.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, ValueError, TypeError) as exc:
            return {
                "ok": False,
                "errors": [{"error_type": type(exc).__name__, "error": _clean(exc)}],
                "network_used": False,
                "stable_root_written": False,
            }
        return value if isinstance(value, dict) else {"ok": False}

    @staticmethod
    def _api_map(result: dict[str, Any]) -> dict[str, dict[str, str]]:
        return {
            str(item.get("target") or ""): dict(item.get("public_api") or {})
            for item in list(result.get("modules") or [])
        }

    def _evaluate_source(
        self, evaluation: dict[str, Any], candidate: dict[str, Any]
    ) -> dict[str, Any]:
        candidate_id = str(candidate.get("candidate_id") or "")
        manifest = dict(candidate.get("manifest") or {})
        worktree = Path(str(manifest.get("worktree") or "")).resolve()
        lab_root = self.root / "data" / "evolution_mutation_lab_r41" / "candidates"
        try:
            worktree.relative_to(lab_root.resolve())
        except ValueError as exc:
            raise RuntimeError("worktree fora do Mutation Lab") from exc
        changes = list(manifest.get("changes") or [])
        if not changes:
            raise RuntimeError("candidata sem alteracoes")
        stable_hashes: dict[str, str] = {}
        targets: list[str] = []
        for change in changes:
            relative = str(change.get("path") or "")
            stable = (self.root / relative).resolve()
            shadow = (worktree / relative).resolve()
            stable.relative_to(self.root)
            shadow.relative_to(worktree)
            if not stable.is_file() or not shadow.is_file():
                raise RuntimeError(f"par de fonte ausente: {relative}")
            if sha256(stable) != str(change.get("before_sha256") or ""):
                raise RuntimeError(f"Stable mudou: {relative}")
            if sha256(shadow) != str(change.get("after_sha256") or ""):
                raise RuntimeError(f"candidata mudou: {relative}")
            stable_hashes[relative] = sha256(stable)
            targets.append(self._target_for_path(relative))

        session = self.sessions / ("r43-" + uuid4().hex[:16])
        baseline_root = session / "baseline_runtime"
        candidate_root = session / "candidate_runtime"
        session.mkdir(parents=True, exist_ok=False)
        try:
            snapshot_bytes = self._copy_runtime(baseline_root)
            self._copy_runtime(candidate_root)
            for change in changes:
                relative = str(change.get("path") or "")
                source = worktree / relative
                destination = candidate_root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
            baseline = self._run_worker(
                runtime_root=baseline_root,
                targets=targets,
                session=session,
                label="baseline",
            )
            measured = self._run_worker(
                runtime_root=candidate_root,
                targets=targets,
                session=session,
                label="candidate",
            )
        finally:
            self._safe_remove_tree(baseline_root)
            self._safe_remove_tree(candidate_root)

        for relative, before in stable_hashes.items():
            if sha256(self.root / relative) != before:
                raise RuntimeError(f"Stable foi alterado durante o canario: {relative}")

        policy = policy_dynamic_value('dyn_7c23c7a12f967c647fecf180', self.policy())
        baseline_latency = _safe_float(baseline.get("latency_seconds"))
        candidate_latency = _safe_float(measured.get("latency_seconds"))
        slowdown = (
            ((candidate_latency - baseline_latency) / baseline_latency) * 100.0
            if baseline_latency > 0
            else 0.0
        )
        memory_gain = _safe_float(measured.get("peak_memory_mb")) - _safe_float(
            baseline.get("peak_memory_mb")
        )
        latency_limit = policy_dynamic_value('dyn_1bf56c0f439f9b9688dea23d', baseline_latency + max(
            0.05,
            baseline_latency * policy.maximum_latency_regression_percent / 100.0,
        ))
        latency_ok = candidate_latency <= latency_limit
        api_preserved = self._api_map(baseline) == self._api_map(measured)
        isolation_clean = (
            int(measured.get("network_attempts") or 0) == 0
            and int(measured.get("blocked_writes") or 0) == 0
            and int(measured.get("subprocess_attempts") or 0) == 0
            and not bool(measured.get("stable_root_written"))
        )
        passed = bool(
            baseline.get("ok")
            and measured.get("ok")
            and api_preserved
            and isolation_clean
            and latency_ok
            and memory_gain <= policy.maximum_memory_regression_mb
        )
        decision = {
            "passed": passed,
            "api_preserved": api_preserved,
            "isolation_clean": isolation_clean,
            "latency_regression_percent": round(slowdown, 3),
            "latency_absolute_tolerance_seconds": 0.05,
            "latency_within_limit": latency_ok,
            "memory_regression_mb": round(memory_gain, 6),
            "eligible_for_r44_review": passed,
            "eligible_for_automatic_promotion": False,
            "reason": "await_r44_promotion_engine" if passed else "canary_regression_rolled_back",
            "stable_mutation": False,
            "network_used": False,
            "snapshot_bytes": snapshot_bytes,
        }
        return self._record(
            candidate_id=candidate_id,
            kind="source_shadow",
            status="canary_passed" if passed else "canary_rolled_back",
            baseline=baseline,
            measured=measured,
            decision=decision,
        )

    def _evaluate_configuration(
        self, evaluation: dict[str, Any], candidate: dict[str, Any]
    ) -> dict[str, Any]:
        candidate_id = str(candidate.get("candidate_id") or "")
        proposal = dict((candidate.get("manifest") or {}).get("proposal") or {})
        canary = dict(proposal.get("canary") or {})
        changes = list(canary.get("changes") or [])[:2]
        baseline = dict(evaluation.get("baseline") or {})
        measured = dict(evaluation.get("candidate") or {})
        no_regression = bool(
            evaluation.get("status") == "functionally_approved"
            and _safe_float(measured.get("quality")) >= _safe_float(baseline.get("quality"))
            and _safe_float(measured.get("success_rate"))
            >= _safe_float(baseline.get("success_rate"))
            and _safe_float(measured.get("errors")) <= _safe_float(baseline.get("errors"))
        )
        session = self.sessions / ("r43-" + uuid4().hex[:16])
        session.mkdir(parents=True, exist_ok=False)
        overlay = {
            "version": VERSION,
            "candidate_id": candidate_id,
            "scope_percent": min(self.policy().scope_percent, int(canary.get("scope_percent") or 10)),
            "changes": _redact(changes),
            "applied_to_stable": False,
            "paired_runtime_evidence": True,
        }
        atomic_write_json(session / "configuration_overlay.json", overlay, indent=2, attempts=12)
        passed = bool(no_regression and len(changes) <= 2)
        return self._record(
            candidate_id=candidate_id,
            kind="configuration_shadow",
            status="canary_passed" if passed else "canary_rolled_back",
            baseline=baseline,
            measured={**measured, "overlay": overlay},
            decision={
                "passed": passed,
                "paired_runtime_evidence": True,
                "eligible_for_r44_review": passed,
                "eligible_for_automatic_promotion": False,
                "reason": "await_r44_promotion_engine" if passed else "runtime_regression_rolled_back",
                "stable_mutation": False,
                "network_used": False,
            },
        )

    def evaluate(self, evaluation: dict[str, Any]) -> dict[str, Any]:
        from novelfinder.services.mutation_lab_r41 import MutationLab

        candidate_id = str(evaluation.get("candidate_id") or "")
        candidate = MutationLab(self.root).get(candidate_id)
        if not candidate:
            raise RuntimeError("candidata do Mutation Lab nao encontrada")
        kind = str(candidate.get("kind") or "")
        if kind == "source_shadow":
            return self._evaluate_source(evaluation, candidate)
        if kind == "configuration_shadow":
            return self._evaluate_configuration(evaluation, candidate)
        return self._record(
            candidate_id=candidate_id,
            kind=kind,
            status="unsupported",
            baseline={},
            measured={},
            decision={"eligible_for_r44_review": False, "reason": "kind_not_supported"},
        )

    def run_pending(self, maximum: int | None = None) -> dict[str, Any]:
        policy = policy_dynamic_value('dyn_a5ffe46a22adc41fb0e7c3cf', self.policy())
        if not policy.enabled or not policy.automatic_canary:
            return {"version": VERSION, "state": "disabled", "canaries": 0}
        from novelfinder.services.autonomous_evaluator_r42 import AutonomousEvaluator

        limit = policy_dynamic_value('dyn_20dc7677df1a6cc885b12c7e', min(
            policy.maximum_canaries_per_cycle,
            max(1, int(maximum or policy.maximum_canaries_per_cycle)),
        ))
        evaluations = AutonomousEvaluator(self.root).summary(limit=500).get("evaluations") or []
        selected = []
        for evaluation in evaluations:
            candidate_id = str(evaluation.get("candidate_id") or "")
            decision = dict(evaluation.get("decision") or {})
            if str(evaluation.get("status") or "") not in ELIGIBLE_STATES:
                continue
            if not bool(decision.get("eligible_for_functional_shadow")):
                continue
            if self._already_processed(candidate_id):
                continue
            selected.append(evaluation)
            if len(selected) >= limit:
                break
        results: list[dict[str, Any]] = []
        for evaluation in selected:
            candidate_id = str(evaluation.get("candidate_id") or "")
            try:
                results.append(self.evaluate(evaluation))
            except subprocess.TimeoutExpired:
                results.append(
                    self._record(
                        candidate_id=candidate_id,
                        kind=str(evaluation.get("kind") or ""),
                        status="canary_rolled_back",
                        baseline={},
                        measured={"error_type": "TimeoutExpired"},
                        decision={
                            "eligible_for_r44_review": False,
                            "reason": "canary_timeout_rolled_back",
                            "stable_mutation": False,
                        },
                    )
                )
            except Exception as exc:
                results.append(
                    self._record(
                        candidate_id=candidate_id,
                        kind=str(evaluation.get("kind") or ""),
                        status="canary_failed",
                        baseline={},
                        measured={"error_type": type(exc).__name__, "error": _clean(exc)},
                        decision={
                            "eligible_for_r44_review": False,
                            "reason": "canary_error",
                            "stable_mutation": False,
                        },
                    )
                )
        return {
            "version": VERSION,
            "state": "completed",
            "canaries": len(results),
            "results": [
                {
                    "candidate_id": item.get("candidate_id"),
                    "status": item.get("status"),
                    "decision": item.get("decision") or {},
                }
                for item in results
            ],
            "scope_percent": policy.scope_percent,
            "stable_mutation": False,
            "automatic_promotion": False,
            "network_used": False,
        }

    def summary(self, limit: int = 200) -> dict[str, Any]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM shadow_canaries ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(500, int(limit))),),
            ).fetchall()
            counts = connection.execute(
                "SELECT status, COUNT(*) AS total FROM shadow_canaries GROUP BY status"
            ).fetchall()
        return {
            "version": VERSION,
            "policy": asdict(self.policy()),
            "counts": {str(row["status"]): int(row["total"]) for row in counts},
            "canaries": [self._row(row) for row in rows],
            "updated_at": utc_now(),
            "direct_stable_mutation": False,
            "automatic_promotion": False,
            "network_in_canary": False,
        }
