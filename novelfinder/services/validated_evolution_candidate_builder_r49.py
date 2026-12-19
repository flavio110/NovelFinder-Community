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
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "4.9"
SUPPORTED_DOMAINS = {
    "research": "resource_router.research_cpu_utility_bias",
    "translation": "resource_router.translation_cpu_utility_bias",
    "dubbing_tts": "resource_router.dubbing_tts_cpu_utility_bias",
    "audio_video": "resource_router.audio_video_cpu_utility_bias",
    "maintenance_recovery": "resource_router.maintenance_recovery_cpu_utility_bias",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _sha(*parts: Any) -> str:
    raw = "|".join(str(part) for part in parts).encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".r49-{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_text(path, json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


@dataclass(frozen=True)
class CandidateBuilderConfig:
    enabled: bool = False
    automatic_candidate_build: bool = False
    min_outcomes: int = 2
    min_success_rate: float = 0.60
    min_confidence: float = 0.66
    max_candidates_per_cycle: int = 4
    max_route_bias_delta: float = 0.08
    min_route_bias_delta: float = 0.01
    min_shadow_gain: float = 0.005
    source_code_mutation: bool = False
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
    def from_mapping(cls, value: dict[str, Any] | None) -> "CandidateBuilderConfig":
        data = dict(value or {})
        kwargs = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        safe_when_unresolved = {
            "enabled": False,
            "automatic_candidate_build": False,
            "automatic_candidate_activation": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "automatic_external_action": False,
            "network_enabled": False,
            "llm_enabled": False,
            "gpu_enabled": False,
            "allow_paid_api": False,
        }
        for name, fallback in safe_when_unresolved.items():
            kwargs.setdefault(name, fallback)
        cfg = cls(**kwargs)
        return CandidateBuilderConfig(
            enabled=bool(cfg.enabled),
            automatic_candidate_build=bool(cfg.automatic_candidate_build),
            min_outcomes=max(2, min(20, int(cfg.min_outcomes))),
            min_success_rate=_clamp(float(cfg.min_success_rate), 0.50, 0.95),
            min_confidence=_clamp(float(cfg.min_confidence), 0.50, 0.98),
            max_candidates_per_cycle=max(1, min(12, int(cfg.max_candidates_per_cycle))),
            max_route_bias_delta=_clamp(float(cfg.max_route_bias_delta), 0.01, 0.12),
            min_route_bias_delta=_clamp(float(cfg.min_route_bias_delta), 0.001, 0.05),
            min_shadow_gain=_clamp(float(cfg.min_shadow_gain), 0.001, 0.05),
            source_code_mutation=False,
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


def render_candidate_source(candidate_id: str, target_domain: str, integration_point: str, resource_ref_hash: str, route_bias_delta: float) -> str:
    delta = format(float(route_bias_delta), ".12g")
    lines = [
        "# NovelFinder R4.9 generated quarantine candidate",
        "# Deterministic renderer. No imports, I/O, network, eval, exec or Stable rewrite.",
        f"CANDIDATE_ID = {candidate_id!r}",
        f"TARGET_DOMAIN = {target_domain!r}",
        f"INTEGRATION_POINT = {integration_point!r}",
        f"RESOURCE_REF_HASH = {resource_ref_hash!r}",
        f"ROUTE_BIAS_DELTA = {float(route_bias_delta)!r}",
        "",
        "def adjust_score(base_score, local, verified, confidence):",
        "    base = max(0.0, min(1.0, float(base_score)))",
        "    trust = max(0.0, min(1.0, float(confidence)))",
        "    gate = 1.0 if bool(local) and bool(verified) else 0.0",
        f"    return max(0.0, min(1.0, base + {delta} * gate * trust))",
        "",
    ]
    return "\n".join(lines)


_FORBIDDEN = (
    ast.Import, ast.ImportFrom, ast.With, ast.AsyncWith, ast.ClassDef, ast.Lambda,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Await,
    ast.Yield, ast.YieldFrom, ast.Global, ast.Nonlocal, ast.Delete, ast.While,
    ast.For, ast.AsyncFor, ast.Try, ast.Raise,
)


def validate_candidate_source(source: str, *, candidate_id: str, target_domain: str, integration_point: str, resource_ref_hash: str, route_bias_delta: float) -> dict[str, Any]:
    expected = render_candidate_source(candidate_id, target_domain, integration_point, resource_ref_hash, route_bias_delta)
    if source != expected:
        return {"ok": False, "reason": "source_not_exact_renderer_output"}
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        return {"ok": False, "reason": "syntax_error", "detail": str(exc)}
    for node in ast.walk(tree):
        if isinstance(node, _FORBIDDEN):
            return {"ok": False, "reason": "forbidden_ast", "node": type(node).__name__}
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in {"max", "min", "float", "bool"}:
                return {"ok": False, "reason": "forbidden_call"}
        if isinstance(node, ast.Name) and node.id in {
            "open", "eval", "exec", "compile", "__import__", "globals", "locals",
            "getattr", "setattr", "delattr", "input", "breakpoint",
        }:
            return {"ok": False, "reason": "forbidden_name", "name": node.id}
    return {
        "ok": True,
        "source_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
        "ast_nodes": sum(1 for _ in ast.walk(tree)),
        "imports": 0,
        "file_io": 0,
        "network": 0,
        "stable_rewrite": 0,
    }


def _shadow_benchmark(route_bias_delta: float, confidence: float) -> dict[str, Any]:
    # Shadow policy contract, not a production-quality benchmark. It proves the
    # candidate changes only local+verified routing and stays within a bounded delta.
    cases = [
        (0.42, True, True, 0.75),
        (0.55, True, True, confidence),
        (0.68, True, True, 0.95),
        (0.54, False, True, 0.90),
        (0.54, True, False, 0.90),
        (0.96, True, True, 1.00),
    ]
    base_values: list[float] = []
    variant_values: list[float] = []
    safe_deltas: list[float] = []
    unsafe_changed = False
    max_abs_delta = 0.0
    for base, local, verified, conf in cases:
        baseline = _clamp(base)
        gate = 1.0 if local and verified else 0.0
        variant = _clamp(baseline + float(route_bias_delta) * gate * _clamp(conf))
        delta = variant - baseline
        base_values.append(baseline)
        variant_values.append(variant)
        max_abs_delta = max(max_abs_delta, abs(delta))
        if local and verified:
            safe_deltas.append(delta)
        elif abs(delta) > 1e-12:
            unsafe_changed = True
    baseline_score = sum(base_values) / len(base_values)
    variant_score = sum(variant_values) / len(variant_values)
    safe_gain = sum(safe_deltas) / max(1, len(safe_deltas))
    return {
        "benchmark_kind": "bounded_route_policy_shadow_contract",
        "production_performance_claim": False,
        "cases": len(cases),
        "baseline_score": round(baseline_score, 8),
        "variant_score": round(variant_score, 8),
        "shadow_gain": round(variant_score - baseline_score, 8),
        "safe_case_gain": round(safe_gain, 8),
        "max_abs_delta": round(max_abs_delta, 8),
        "unsafe_case_changed": unsafe_changed,
        "outputs_bounded": all(0.0 <= value <= 1.0 for value in variant_values),
    }


class ValidatedEvolutionCandidateBuilderR49:
    """Builds concrete quarantine candidates only from R4.7 validated handoffs.

    R4.9 never edits production source. It deterministically renders a tiny data-policy
    candidate into quarantine, validates its AST, runs a shadow contract benchmark,
    and emits evidence for the governed R4.1-R4.4 chain. R4.2/R4.3 still must prove
    real fitness, and R4.4 human approval remains mandatory.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.settings_path = self.root / "data" / "settings" / "validated_evolution_candidate_builder_r49.json"
        self.learning_dir = self.root / "data" / "learning"
        self.evolution_dir = self.root / "data" / "evolution"
        self.quarantine_dir = self.evolution_dir / "r49_quarantine"
        for p in (self.learning_dir, self.evolution_dir, self.quarantine_dir):
            p.mkdir(parents=True, exist_ok=True)
        self.database_path = self.learning_dir / "validated_evolution_candidate_builder_r49.sqlite"
        self.report_path = self.learning_dir / "validated_evolution_candidate_builder_r49.json"
        self.report_md_path = self.learning_dir / "validated_evolution_candidate_builder_r49.md"
        self.handoff_path = self.evolution_dir / "validated_evolution_candidate_r49_handoff.json"
        self._initialize()

    def config(self) -> CandidateBuilderConfig:
        return CandidateBuilderConfig.from_mapping(_read_json(self.settings_path))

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
                CREATE TABLE IF NOT EXISTS evolution_candidates_r49(
                    candidate_id TEXT PRIMARY KEY,
                    transfer_id TEXT NOT NULL,
                    target_domain TEXT NOT NULL,
                    knowledge_kind TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    resource_ref_hash TEXT NOT NULL,
                    source_handoff_hash TEXT NOT NULL,
                    outcome_count INTEGER NOT NULL,
                    success_rate REAL NOT NULL,
                    effective_confidence REAL NOT NULL,
                    route_bias_delta REAL NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    baseline_score REAL NOT NULL,
                    variant_score REAL NOT NULL,
                    shadow_gain REAL NOT NULL,
                    status TEXT NOT NULL,
                    quarantine_path TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_r49_status_gain
                    ON evolution_candidates_r49(status,shadow_gain DESC);
                """
            )

    def _handoff_rows(self) -> list[dict[str, Any]]:
        data = _read_json(self.root / "data" / "evolution" / "self_optimization_r47_handoff.json")
        rows = data.get("candidates") or []
        return [dict(row) for row in rows if isinstance(row, dict)]

    def eligible_handoffs(self) -> list[dict[str, Any]]:
        cfg = self.config()
        rows: list[dict[str, Any]] = []
        for row in self._handoff_rows():
            if str(row.get("loop_state") or "") != "validated_for_evolution_handoff":
                continue
            if str(row.get("consumer_action") or "") != "submit_evidence_to_r41_mutation_lab":
                continue
            if str(row.get("knowledge_kind") or "") != "resource_quality":
                continue
            target = str(row.get("target_domain") or "")
            if target not in SUPPORTED_DOMAINS:
                continue
            if int(row.get("outcome_count") or 0) < cfg.min_outcomes:
                continue
            if float(row.get("success_rate") or 0.0) < cfg.min_success_rate:
                continue
            if float(row.get("effective_confidence") or 0.0) < cfg.min_confidence:
                continue
            rows.append(row)
        rows.sort(key=lambda r: (float(r.get("priority") or 0.0), float(r.get("effective_confidence") or 0.0)), reverse=True)
        return rows

    def _r45_resource_hash(self, fingerprint: str) -> str | None:
        data = _read_json(self.root / "data" / "resource_intelligence" / "technology_scout_r45.json")
        for item in data.get("shortlist") or []:
            if not isinstance(item, dict):
                continue
            rid = str(item.get("resource_id") or item.get("external_id") or "")
            if not rid:
                continue
            fp = _sha("resource_intelligence", "resource_quality", rid)[:32]
            if fp != fingerprint:
                continue
            if not bool(item.get("installed")) or not bool(item.get("ready")):
                return None
            return _sha("resource-ref", rid)[:24]
        return None

    def _route_bias(self, row: dict[str, Any], cfg: CandidateBuilderConfig) -> float:
        confidence = _clamp(float(row.get("effective_confidence") or 0.0))
        success_rate = _clamp(float(row.get("success_rate") or 0.0))
        outcomes = max(0, int(row.get("outcome_count") or 0))
        raw = (confidence - 0.5) * 0.06 + (success_rate - 0.5) * 0.10 + min(outcomes, 4) * 0.004
        return round(max(cfg.min_route_bias_delta, min(cfg.max_route_bias_delta, raw)), 6)

    def scan(self) -> dict[str, Any]:
        cfg = self.config()
        eligible = self.eligible_handoffs()
        rows = []
        resolvable = 0
        for row in eligible:
            fp = str(row.get("fingerprint") or "")
            resolved = self._r45_resource_hash(fp) is not None
            resolvable += int(resolved)
            rows.append({
                "transfer_id": str(row.get("transfer_id") or ""),
                "target_domain": str(row.get("target_domain") or ""),
                "knowledge_kind": str(row.get("knowledge_kind") or ""),
                "outcome_count": int(row.get("outcome_count") or 0),
                "success_rate": round(float(row.get("success_rate") or 0.0), 6),
                "effective_confidence": round(float(row.get("effective_confidence") or 0.0), 6),
                "resource_resolved": resolved,
                "integration_point": SUPPORTED_DOMAINS.get(str(row.get("target_domain") or "")),
            })
        return {
            "version": VERSION,
            "state": "ready" if cfg.enabled else "disabled",
            "eligible_handoff_count": len(eligible),
            "resource_resolved_count": resolvable,
            "candidates": rows,
            "source_code_mutation": False,
            "automatic_candidate_activation": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
        }

    def _build_one(self, row: dict[str, Any]) -> dict[str, Any]:
        cfg = self.config()
        transfer_id = str(row.get("transfer_id") or "")
        target = str(row.get("target_domain") or "")
        fingerprint = str(row.get("fingerprint") or "")
        resource_ref_hash = self._r45_resource_hash(fingerprint)
        if not resource_ref_hash:
            return {"state": "deferred_resource_not_resolved", "transfer_id": transfer_id, "target_domain": target}
        source_handoff_hash = _sha(json.dumps(row, sort_keys=True, separators=(",", ":")))[:32]
        candidate_id = "r49_" + _sha(transfer_id, source_handoff_hash, VERSION)[:24]
        integration_point = SUPPORTED_DOMAINS[target]
        route_bias_delta = self._route_bias(row, cfg)
        source = render_candidate_source(candidate_id, target, integration_point, resource_ref_hash, route_bias_delta)
        validation = validate_candidate_source(
            source,
            candidate_id=candidate_id,
            target_domain=target,
            integration_point=integration_point,
            resource_ref_hash=resource_ref_hash,
            route_bias_delta=route_bias_delta,
        )
        if not validation.get("ok"):
            return {"state": "rejected_source_validation", "transfer_id": transfer_id, "target_domain": target}
        benchmark = _shadow_benchmark(route_bias_delta, float(row.get("effective_confidence") or 0.0))
        passed = (
            not benchmark["unsafe_case_changed"]
            and benchmark["outputs_bounded"]
            and float(benchmark["max_abs_delta"]) <= cfg.max_route_bias_delta + 1e-12
            and float(benchmark["shadow_gain"]) >= cfg.min_shadow_gain
        )
        status = "shadow_pass_ready_for_r41" if passed else "shadow_watchlist"
        folder = self.quarantine_dir / candidate_id
        folder.mkdir(parents=True, exist_ok=True)
        source_path = folder / "candidate.py"
        manifest_path = folder / "candidate.json"
        benchmark_path = folder / "shadow_benchmark.json"
        _atomic_text(source_path, source)
        manifest = {
            "version": VERSION,
            "candidate_id": candidate_id,
            "source_transfer_id": transfer_id,
            "target_domain": target,
            "knowledge_kind": "resource_quality",
            "integration_point": integration_point,
            "resource_ref_hash": resource_ref_hash,
            "route_bias_delta": route_bias_delta,
            "source_sha256": validation["source_sha256"],
            "source_validation": validation,
            "source_handoff_hash": source_handoff_hash,
            "evidence": {
                "outcome_count": int(row.get("outcome_count") or 0),
                "success_rate": round(float(row.get("success_rate") or 0.0), 6),
                "effective_confidence": round(float(row.get("effective_confidence") or 0.0), 6),
                "priority": round(float(row.get("priority") or 0.0), 6),
            },
            "status": status,
            "quarantine_only": True,
            "production_import": False,
            "r42_r43_real_evaluation_required": True,
            "r44_human_approval_required": True,
            "automatic_activation": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "stable_mutation": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
        }
        _atomic_json(manifest_path, manifest)
        _atomic_json(benchmark_path, benchmark)
        now = utc_now()
        with self._connection() as conn:
            previous = conn.execute("SELECT created_at FROM evolution_candidates_r49 WHERE candidate_id=?", (candidate_id,)).fetchone()
            created = str(previous[0]) if previous else now
            conn.execute(
                """INSERT OR REPLACE INTO evolution_candidates_r49(
                    candidate_id,transfer_id,target_domain,knowledge_kind,fingerprint,resource_ref_hash,
                    source_handoff_hash,outcome_count,success_rate,effective_confidence,route_bias_delta,
                    source_sha256,baseline_score,variant_score,shadow_gain,status,quarantine_path,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    candidate_id, transfer_id, target, "resource_quality", fingerprint, resource_ref_hash,
                    source_handoff_hash, int(row.get("outcome_count") or 0), float(row.get("success_rate") or 0.0),
                    float(row.get("effective_confidence") or 0.0), route_bias_delta, str(validation["source_sha256"]),
                    float(benchmark["baseline_score"]), float(benchmark["variant_score"]), float(benchmark["shadow_gain"]),
                    status, str(folder), created, now,
                ),
            )
        return {
            "state": status,
            "candidate_id": candidate_id,
            "transfer_id": transfer_id,
            "target_domain": target,
            "integration_point": integration_point,
            "route_bias_delta": route_bias_delta,
            "baseline_score": benchmark["baseline_score"],
            "variant_score": benchmark["variant_score"],
            "shadow_gain": benchmark["shadow_gain"],
            "source_sha256": validation["source_sha256"],
            "quarantine_path": str(folder),
            "r42_r43_real_evaluation_required": True,
            "r44_human_approval_required": True,
        }

    def candidates(self, status: str | None = None, limit: int = 1) -> list[dict[str, Any]]:
        where = ""
        args: list[Any] = []
        if status:
            where = "WHERE status=?"
            args.append(status)
        args.append(max(1, min(100, int(limit))))
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM evolution_candidates_r49 {where} ORDER BY shadow_gain DESC,effective_confidence DESC LIMIT ?",
                args,
            ).fetchall()
        output = []
        for row in rows:
            output.append({
                "candidate_id": str(row["candidate_id"]),
                "transfer_id": str(row["transfer_id"]),
                "target_domain": str(row["target_domain"]),
                "knowledge_kind": str(row["knowledge_kind"]),
                "resource_ref_hash": str(row["resource_ref_hash"]),
                "outcome_count": int(row["outcome_count"]),
                "success_rate": round(float(row["success_rate"]), 6),
                "effective_confidence": round(float(row["effective_confidence"]), 6),
                "route_bias_delta": round(float(row["route_bias_delta"]), 6),
                "baseline_score": round(float(row["baseline_score"]), 8),
                "variant_score": round(float(row["variant_score"]), 8),
                "shadow_gain": round(float(row["shadow_gain"]), 8),
                "status": str(row["status"]),
                "quarantine_path": str(row["quarantine_path"]),
                "consumer_action": "submit_quarantine_candidate_to_r41_r42_r43",
                "automatic_activation": False,
                "automatic_promotion": False,
                "stable_mutation": False,
            })
        return output

    def summary(self) -> dict[str, Any]:
        with self._connection() as conn:
            counts = conn.execute(
                """SELECT COUNT(*) AS total,
                    SUM(CASE WHEN status='shadow_pass_ready_for_r41' THEN 1 ELSE 0 END) AS ready,
                    SUM(CASE WHEN status='shadow_watchlist' THEN 1 ELSE 0 END) AS watch
                   FROM evolution_candidates_r49"""
            ).fetchone()
        cfg = self.config()
        return {
            "version": VERSION,
            "state": "ready" if cfg.enabled else "disabled",
            "candidate_count": int((counts["total"] if counts else 0) or 0),
            "shadow_pass_count": int((counts["ready"] if counts else 0) or 0),
            "watchlist_count": int((counts["watch"] if counts else 0) or 0),
            "handoff_candidates": self.candidates("shadow_pass_ready_for_r41", cfg.max_candidates_per_cycle),
            "quarantine_root": str(self.quarantine_dir),
            "source_code_mutation": False,
            "production_candidate_import": False,
            "automatic_candidate_activation": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
            "r42_r43_real_evaluation_required": True,
            "r44_human_approval_preserved": True,
        }

    def run_cycle(self) -> dict[str, Any]:
        cfg = self.config()
        built: list[dict[str, Any]] = []
        if cfg.enabled and cfg.automatic_candidate_build:
            for row in self.eligible_handoffs()[: cfg.max_candidates_per_cycle]:
                built.append(self._build_one(row))
        report = self.summary()
        report["generated_at"] = utc_now()
        report["built_this_cycle"] = len([r for r in built if r.get("candidate_id")])
        report["build_results"] = built
        _atomic_json(self.report_path, report)
        _atomic_json(
            self.handoff_path,
            {
                "version": VERSION,
                "generated_at": report["generated_at"],
                "purpose": "concrete quarantine candidates for governed R4.1 mutation lab, R4.2 evaluator, R4.3 shadow/canary and R4.4 human-approved promotion",
                "candidates": report["handoff_candidates"],
                "r42_r43_real_evaluation_required": True,
                "r44_human_approval_required": True,
                "automatic_activation": False,
                "automatic_install": False,
                "automatic_promotion": False,
                "automatic_stable_mutation": False,
                "network_used": False,
                "llm_used": False,
                "gpu_used": False,
            },
        )
        self._write_markdown(report)
        return report

    def self_test(self) -> dict[str, Any]:
        cfg = self.config()
        cid = "r49_selftest"
        target = "research"
        integration = SUPPORTED_DOMAINS[target]
        ref = "0" * 24
        delta = min(cfg.max_route_bias_delta, max(cfg.min_route_bias_delta, 0.04))
        source = render_candidate_source(cid, target, integration, ref, delta)
        valid = validate_candidate_source(source, candidate_id=cid, target_domain=target, integration_point=integration, resource_ref_hash=ref, route_bias_delta=delta)
        bench = _shadow_benchmark(delta, 0.82)
        passed = bool(valid.get("ok")) and not bench["unsafe_case_changed"] and bench["outputs_bounded"] and bench["shadow_gain"] >= cfg.min_shadow_gain
        return {
            "version": VERSION,
            "state": "pass" if passed else "fail",
            "source_validation": valid,
            "shadow_benchmark": bench,
            "real_handoff_consumed": False,
            "quarantine_written": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
            "stable_mutation": False,
            "project_files_modified": False,
        }

    def _write_markdown(self, report: dict[str, Any]) -> None:
        lines = [
            "# NovelFinder Validated Evolution Candidate Builder R4.9",
            "",
            f"- Candidates: `{report.get('candidate_count', 0)}`",
            f"- Shadow pass: `{report.get('shadow_pass_count', 0)}`",
            f"- Built this cycle: `{report.get('built_this_cycle', 0)}`",
            "- Production source mutation: `false`",
            "- Candidate activation/promotion: `false`",
            "- R4.2/R4.3 real evaluation required: `true`",
            "- R4.4 human approval preserved: `true`",
            "- Network / LLM / GPU: `false / false / false`",
            "",
            "## Quarantine candidates",
        ]
        for item in report.get("handoff_candidates") or []:
            lines.append(f"- {item['target_domain']} | {item['candidate_id']} | shadow_gain={item['shadow_gain']:.5f} | {item['status']}")
        _atomic_text(self.report_md_path, "\n".join(lines) + "\n")
