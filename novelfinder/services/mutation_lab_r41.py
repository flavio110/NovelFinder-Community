from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from novelfinder.services.unified_policy_authority_a11313a109 import UnresolvedPolicyError

import ast
import hashlib
import json
import os
import shutil
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

from novelfinder.services.safe_io import atomic_write_json


VERSION = "4.1.0"
ALLOWED_PREFIXES = ()
BLOCKED_PARTS = {
    ".env",
    "credentials",
    "credential",
    "secrets",
    "secret",
    "tokens",
    "token",
    "cookies",
    "cookie",
    "backups",
    "models",
    "media",
    "data",
    "venv",
    "__pycache__",
}
BLOCKED_EXACT = {
    "CODE_MANIFEST_V09114_R32.json",
    "novelfinder/release.py",
    "novelfinder/__init__.py",
}


def utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _clean(value: Any, maximum: int = 1200) -> str:
    return " ".join(str(value or "").split())[:maximum]


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _redact(value: Any, *, key: str = "", depth: int = 0) -> Any:
    secret_names = ("token", "secret", "password", "cookie", "api_key", "credential")
    if any(marker in str(key).casefold() for marker in secret_names):
        return "[REDACTED]"
    if depth >= 5:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {
            _clean(name, 120): _redact(item, key=str(name), depth=depth + 1)
            for name, item in list(value.items())[:80]
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item, depth=depth + 1) for item in list(value)[:80]]
    if isinstance(value, str):
        return _clean(value, 1600)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _clean(value, 400)


@dataclass(frozen=True)
class MutationLabPolicy:
    enabled: bool = False
    automatic_shadow_candidates: bool = False
    automatic_static_validation: bool = False
    maximum_candidates_per_cycle: int = 1
    maximum_files_per_candidate: int = 3
    maximum_source_bytes_per_candidate: int = 512_000
    minimum_score_gain: float = 0.01
    direct_stable_mutation: bool = False
    automatic_promotion: bool = False
    network_during_validation: bool = False
    external_spending: bool = False

    def normalized(self) -> "MutationLabPolicy":
        return MutationLabPolicy(
            enabled=bool(self.enabled),
            automatic_shadow_candidates=bool(self.automatic_shadow_candidates),
            automatic_static_validation=bool(self.automatic_static_validation),
            maximum_candidates_per_cycle=max(
                1, min(3, int(self.maximum_candidates_per_cycle))
            ),
            maximum_files_per_candidate=max(
                1, min(8, int(self.maximum_files_per_candidate))
            ),
            maximum_source_bytes_per_candidate=max(
                32_000, min(2_000_000, int(self.maximum_source_bytes_per_candidate))
            ),
            minimum_score_gain=max(0.0, min(0.25, float(self.minimum_score_gain))),
            # These boundaries cannot be enabled by editing the policy JSON.
            direct_stable_mutation=False,
            automatic_promotion=False,
            network_during_validation=False,
            external_spending=False,
        )


class MutationLab:
    """Isolated laboratory for measurable candidates.

    R4.1 may copy source into ``data/evolution_mutation_lab_r41`` and modify only
    that copy. Promotion into the Stable tree is intentionally absent.
    """

    def __init__(self, root: Path | str, database: Path | None = None) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "evolution_mutation_lab_r41"
        self.candidates = self.base / "candidates"
        self.policy_path = policy_dynamic_value('dyn_d8cfb660321870b060dfd7e4', self.root / "data" / "settings" / "mutation_lab_r41.json")
        self.database = database or self.base / "mutation_lab.sqlite"
        self.candidates.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def policy(self) -> MutationLabPolicy:
        raw = _read_json(self.policy_path)
        # enabled/automatic_shadow_candidates/automatic_static_validation (and,
        # defensively, the two normalized() already hardcodes off regardless)
        # default to an unresolved policy id: a value that refuses on use
        # rather than returning one. Before any override file exists, this
        # method must still return a real MutationLabPolicy instead of
        # raising the first time anything reads it — unresolved means off
        # here, same as every other settings file in this boundary.
        safe_when_unresolved = {"enabled": False, "automatic_shadow_candidates": False,
                                 "automatic_static_validation": False, "automatic_promotion": False,
                                 "network_during_validation": False}
        defaults = asdict(MutationLabPolicy())
        selected = {name: raw[name] if name in raw else safe_when_unresolved.get(name, value)
                    for name, value in defaults.items()}
        try:
            return MutationLabPolicy(**selected).normalized()
        except (TypeError, ValueError):
            return MutationLabPolicy(**{**selected, **safe_when_unresolved}).normalized()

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
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS mutation_candidates(
                    candidate_id TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL UNIQUE,
                    trace_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    hypothesis TEXT NOT NULL,
                    manifest_json TEXT NOT NULL DEFAULT '{}',
                    baseline_json TEXT NOT NULL DEFAULT '{}',
                    measurement_json TEXT NOT NULL DEFAULT '{}',
                    decision_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mutation_candidates_status
                ON mutation_candidates(status, updated_at DESC);
                """
            )

    @staticmethod
    def _serialized(value: Any) -> str:
        return json.dumps(_redact(value), ensure_ascii=False, default=str)[:60000]

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {}
        item = dict(row)
        for name in (
            "manifest_json",
            "baseline_json",
            "measurement_json",
            "decision_json",
        ):
            try:
                item[name[:-5]] = json.loads(str(item.pop(name) or "{}"))
            except (TypeError, ValueError):
                item[name[:-5]] = {}
        return item

    def get(self, candidate_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM mutation_candidates WHERE candidate_id=?",
                (str(candidate_id),),
            ).fetchone()
        return self._row(row)

    def _upsert(
        self,
        *,
        fingerprint: str,
        trace_id: str,
        kind: str,
        status: str,
        hypothesis: str,
        manifest: dict[str, Any],
    ) -> dict[str, Any]:
        candidate_id = "r41-" + fingerprint[:20]
        now = time.time()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO mutation_candidates(
                    candidate_id, fingerprint, trace_id, kind, status,
                    hypothesis, manifest_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint) DO UPDATE SET
                    trace_id=excluded.trace_id,
                    updated_at=excluded.updated_at
                """,
                (
                    candidate_id,
                    fingerprint,
                    _clean(trace_id, 100),
                    _clean(kind, 80),
                    _clean(status, 80),
                    _clean(hypothesis, 2000),
                    self._serialized(manifest),
                    now,
                    now,
                ),
            )
        return self.get(candidate_id)

    def _update(
        self,
        candidate_id: str,
        *,
        status: str,
        baseline: dict[str, Any] | None = None,
        measurement: dict[str, Any] | None = None,
        decision: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE mutation_candidates
                SET status=?, baseline_json=?, measurement_json=?, decision_json=?,
                    updated_at=? WHERE candidate_id=?
                """,
                (
                    _clean(status, 80),
                    self._serialized(baseline or {}),
                    self._serialized(measurement or {}),
                    self._serialized(decision or {}),
                    time.time(),
                    str(candidate_id),
                ),
            )
        return self.get(candidate_id)

    @staticmethod
    def _relative_source_path(value: str) -> str:
        text = str(value or "").replace("\\", "/").strip().lstrip("/")
        pure = PurePosixPath(text)
        if not text or pure.is_absolute() or ".." in pure.parts:
            raise ValueError("caminho de fonte inseguro")
        if text in BLOCKED_EXACT:
            raise ValueError("arquivo de identidade Stable bloqueado")
        # ALLOWED_PREFIXES is an unresolved policy id until overridden: it
        # refuses on iteration rather than acting as a value. Unresolved means
        # no prefix is allowed yet (deny-all), same convention as everywhere
        # else in this boundary — not a guess at what the real allowlist is.
        try:
            allowed_prefixes = tuple(ALLOWED_PREFIXES)
        except (TypeError, UnresolvedPolicyError):
            allowed_prefixes = ()
        if not text.endswith(".py") or not any(text.startswith(prefix) for prefix in allowed_prefixes):
            raise ValueError("somente fontes Python permitidos no laboratorio")
        if any(part.casefold() in BLOCKED_PARTS for part in pure.parts):
            raise ValueError("caminho sensivel bloqueado")
        return pure.as_posix()

    def create_tuning_candidate(
        self,
        proposal: dict[str, Any],
        *,
        trace_id: str = "",
    ) -> dict[str, Any]:
        safe_proposal = _redact(proposal or {})
        identity = json.dumps(safe_proposal, ensure_ascii=False, sort_keys=True)
        fingerprint = hashlib.sha256(("tuning:" + identity).encode("utf-8")).hexdigest()
        candidate = self._upsert(
            fingerprint=fingerprint,
            trace_id=trace_id,
            kind="configuration_shadow",
            status="prepared_shadow",
            hypothesis=str(
                safe_proposal.get("hypothesis")
                or "Ajuste sugerido pelo Evolution Control Plane R4.0.1"
            ),
            manifest={
                "version": VERSION,
                "kind": "configuration_shadow",
                "proposal": safe_proposal,
                "stable_paths_written": [],
                "network_used": False,
                "external_spending": False,
                "created_at": utc_now(),
            },
        )
        folder = self.candidates / str(candidate["candidate_id"])
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write_json(folder / "candidate.json", candidate, indent=2, attempts=12)
        return candidate

    def create_source_candidate(
        self,
        *,
        hypothesis: str,
        changes: list[dict[str, Any]],
        trace_id: str = "",
    ) -> dict[str, Any]:
        """Apply exact replacements to a copy, never to the Stable source tree."""

        policy = policy_dynamic_value('dyn_9ed88e794c0883caac9f1cdd', self.policy())
        if not policy.enabled:
            raise RuntimeError("Mutation Lab desativado")
        if not changes or len(changes) > policy.maximum_files_per_candidate:
            raise ValueError("quantidade de arquivos fora do limite")

        normalized: list[dict[str, Any]] = []
        total_bytes = 0
        for change in changes:
            relative = self._relative_source_path(str(change.get("path") or ""))
            source = (self.root / relative).resolve()
            source.relative_to(self.root)
            if not source.is_file():
                raise FileNotFoundError(relative)
            current_hash = sha256(source)
            expected_hash = str(change.get("expected_sha256") or "").casefold()
            if not expected_hash or current_hash.casefold() != expected_hash:
                raise RuntimeError(f"fonte mudou desde a hipotese: {relative}")
            data = source.read_bytes()
            total_bytes += len(data)
            if total_bytes > policy.maximum_source_bytes_per_candidate:
                raise ValueError("candidata excede o limite de codigo")
            find = str(change.get("find") or "")
            replace = str(change.get("replace") or "")
            if not find or find == replace:
                raise ValueError(f"mudanca vazia: {relative}")
            text = data.decode("utf-8")
            occurrences = text.count(find)
            wanted = int(change.get("occurrences") or 1)
            if occurrences != wanted:
                raise RuntimeError(
                    f"trecho ambiguo ou ausente: {relative} ({occurrences}!={wanted})"
                )
            normalized.append(
                {
                    "path": relative,
                    "expected_sha256": current_hash,
                    "find": find,
                    "replace": replace,
                    "occurrences": wanted,
                }
            )

        identity = json.dumps(
            {"hypothesis": _clean(hypothesis, 2000), "changes": normalized},
            ensure_ascii=False,
            sort_keys=True,
        )
        fingerprint = hashlib.sha256(("source:" + identity).encode("utf-8")).hexdigest()
        candidate_id = "r41-" + fingerprint[:20]
        folder = self.candidates / candidate_id
        worktree = folder / "worktree"
        if folder.exists():
            existing = self.get(candidate_id)
            if existing:
                return existing
        worktree.mkdir(parents=True, exist_ok=True)

        output_hashes: dict[str, str] = {}
        for change in normalized:
            relative = str(change["path"])
            source = self.root / relative
            destination = worktree / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            text = source.read_text(encoding="utf-8")
            mutated = text.replace(
                str(change["find"]), str(change["replace"]), int(change["occurrences"])
            )
            destination.write_text(mutated, encoding="utf-8", newline="\n")
            output_hashes[relative] = sha256(destination)

        candidate = self._upsert(
            fingerprint=fingerprint,
            trace_id=trace_id,
            kind="source_shadow",
            status="prepared_shadow",
            hypothesis=hypothesis,
            manifest={
                "version": VERSION,
                "kind": "source_shadow",
                "changes": [
                    {
                        "path": item["path"],
                        "before_sha256": item["expected_sha256"],
                        "after_sha256": output_hashes[str(item["path"])],
                    }
                    for item in normalized
                ],
                "worktree": str(worktree),
                "stable_paths_written": [],
                "direct_stable_mutation": False,
                "created_at": utc_now(),
            },
        )
        atomic_write_json(folder / "candidate.json", candidate, indent=2, attempts=12)
        if policy.automatic_static_validation:
            return self.validate_candidate(candidate_id)
        return candidate

    def validate_candidate(self, candidate_id: str) -> dict[str, Any]:
        candidate = self.get(candidate_id)
        if not candidate:
            raise KeyError(candidate_id)
        manifest = dict(candidate.get("manifest") or {})
        if candidate.get("kind") == "configuration_shadow":
            return self._update(
                candidate_id,
                status="validated_shadow",
                measurement={
                    "static_validation": "passed",
                    "files_parsed": 0,
                    "network_used": False,
                    "stable_mutation": False,
                },
                decision={"promotion_eligible": False, "reason": "measurement_required"},
            )
        worktree = Path(str(manifest.get("worktree") or "")).resolve()
        try:
            worktree.relative_to(self.candidates.resolve())
        except ValueError as exc:
            raise RuntimeError("worktree fora do laboratorio") from exc
        files = sorted(worktree.rglob("*.py"))
        if not files:
            raise RuntimeError("candidata sem fonte Python")
        failures: list[dict[str, str]] = []
        for path in files:
            try:
                source = path.read_text(encoding="utf-8")
                ast.parse(source, filename=str(path))
                compile(source, str(path), "exec")
            except (OSError, UnicodeError, SyntaxError) as exc:
                failures.append(
                    {
                        "path": path.relative_to(worktree).as_posix(),
                        "error_type": type(exc).__name__,
                        "error": _clean(exc, 800),
                    }
                )
        status = "validated_shadow" if not failures else "rejected_static"
        return self._update(
            candidate_id,
            status=status,
            measurement={
                "static_validation": "passed" if not failures else "failed",
                "files_parsed": len(files),
                "failures": failures,
                "network_used": False,
                "stable_mutation": False,
            },
            decision={
                "promotion_eligible": False,
                "reason": "measurement_required" if not failures else "static_failure",
            },
        )

    @staticmethod
    def _score(metrics: dict[str, Any]) -> float:
        quality = _safe_float(metrics.get("quality"), 0.0)
        success = _safe_float(metrics.get("success_rate"), 0.0)
        cache = _safe_float(metrics.get("cache_reuse"), 0.0)
        latency = max(0.0, _safe_float(metrics.get("latency_seconds"), 0.0))
        memory = max(0.0, _safe_float(metrics.get("memory_mb"), 0.0))
        errors = max(0.0, _safe_float(metrics.get("errors"), 0.0))
        return (
            quality * 0.45
            + success * 0.35
            + cache * 0.20
            - min(1.0, latency / 3600.0) * 0.08
            - min(1.0, memory / 32768.0) * 0.04
            - min(1.0, errors / 10.0) * 0.25
        )

    def record_comparison(
        self,
        candidate_id: str,
        *,
        baseline: dict[str, Any],
        candidate: dict[str, Any],
    ) -> dict[str, Any]:
        current = self.get(candidate_id)
        if not current:
            raise KeyError(candidate_id)
        baseline_score = self._score(baseline)
        candidate_score = self._score(candidate)
        gain = candidate_score - baseline_score
        no_regression = (
            _safe_float(candidate.get("quality")) >= _safe_float(baseline.get("quality"))
            and _safe_float(candidate.get("success_rate"))
            >= _safe_float(baseline.get("success_rate"))
            and _safe_float(candidate.get("errors")) <= _safe_float(baseline.get("errors"))
        )
        eligible_for_future_canary = bool(
            no_regression and gain >= self.policy().minimum_score_gain
        )
        return self._update(
            candidate_id,
            status="measured_shadow" if no_regression else "rejected_regression",
            baseline={**_redact(baseline), "objective_score": round(baseline_score, 6)},
            measurement={
                **_redact(candidate),
                "objective_score": round(candidate_score, 6),
                "score_gain": round(gain, 6),
                "no_regression": no_regression,
                "network_used_by_lab": False,
            },
            decision={
                "eligible_for_future_canary": eligible_for_future_canary,
                "promotion_eligible": False,
                "reason": (
                    "await_r42_shadow_canary"
                    if eligible_for_future_canary
                    else "insufficient_gain_or_regression"
                ),
                "direct_stable_mutation": False,
            },
        )

    def observe_control_plane_result(self, result: dict[str, Any]) -> dict[str, Any]:
        policy = policy_dynamic_value('dyn_7ca8885eb4922b0801ff8593', self.policy())
        if not policy.enabled or not policy.automatic_shadow_candidates:
            return {"version": VERSION, "state": "disabled", "created": 0}
        proposal = _read_json(
            self.root
            / "data"
            / "evolution_control_plane_r40"
            / "tuning_candidate.json"
        )
        if not proposal:
            return {"version": VERSION, "state": "observing", "created": 0}
        trace_id = str(result.get("trace_id") or "")
        candidate = self.create_tuning_candidate(proposal, trace_id=trace_id)
        if policy.automatic_static_validation:
            candidate = self.validate_candidate(str(candidate["candidate_id"]))
        return {
            "version": VERSION,
            "state": "candidate_ready",
            "created": 1,
            "candidate_id": candidate.get("candidate_id"),
            "candidate_status": candidate.get("status"),
            "stable_mutation": False,
            "automatic_promotion": False,
        }

    def archive(self, candidate_id: str, reason: str = "human_archived") -> dict[str, Any]:
        candidate = self.get(candidate_id)
        if not candidate:
            raise KeyError(candidate_id)
        return self._update(
            candidate_id,
            status="archived",
            baseline=dict(candidate.get("baseline") or {}),
            measurement=dict(candidate.get("measurement") or {}),
            decision={"promotion_eligible": False, "reason": _clean(reason, 400)},
        )

    def summary(self, limit: int = 1) -> dict[str, Any]:
        try:
            bounded_limit = max(1, min(500, int(limit)))
        except (TypeError, ValueError, UnresolvedPolicyError):
            bounded_limit = 50  # the default above is an unresolved policy id until overridden
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM mutation_candidates ORDER BY updated_at DESC LIMIT ?",
                (bounded_limit,),
            ).fetchall()
            counts = connection.execute(
                "SELECT status, COUNT(*) AS total FROM mutation_candidates GROUP BY status"
            ).fetchall()
        return {
            "version": VERSION,
            "policy": asdict(self.policy()),
            "database": str(self.database),
            "candidate_root": str(self.candidates),
            "counts": {str(row["status"]): int(row["total"]) for row in counts},
            "candidates": [self._row(row) for row in rows],
            "direct_stable_mutation": False,
            "automatic_promotion": False,
            "network_during_validation": False,
            "external_spending": False,
        }


def isolated_candidate_root(root: Path | str, name: str = "candidate") -> Path:
    """Return a unique location under the lab; useful for future generators."""

    base = Path(root).resolve() / "data" / "evolution_mutation_lab_r41" / "candidates"
    destination = base / f"{_clean(name, 40) or 'candidate'}-{uuid4().hex[:12]}"
    destination.mkdir(parents=True, exist_ok=False)
    return destination
