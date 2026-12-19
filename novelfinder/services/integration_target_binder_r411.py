from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from novelfinder.services.validated_evolution_candidate_builder_r49 import (
    SUPPORTED_DOMAINS,
    render_candidate_source,
    validate_candidate_source,
)

import ast
from contextlib import closing
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "4.11"
STATUS_BOUND = "bound_waiting_domain_shadow"
STATUS_WATCH = "binding_watchlist"
R410_READY = "evaluated_waiting_integration_binding"
_CANDIDATE_ID_RE = re.compile(r"r49_[0-9a-f]{24}\Z")

TARGETS: dict[str, tuple[tuple[str, tuple[str, ...], str], ...]] = {
    "translation": (
        ("novelfinder/services/local_translation.py", ("translation_backend_status", "translate_m2m100_batch"), "translation_backend_router"),
        ("novelfinder/services/translation.py", ("translation_backend_status", "translate_segments", "translate_text"), "translation_orchestrator"),
    ),
    "research": (
        ("novelfinder/services/search.py", ("web_search", "rank_queries", "diversify_queries"), "research_search_orchestrator"),
        ("novelfinder/services/resource_research_bridge_r34.py", ("synthesize_research", "research_bridge_status"), "research_local_reasoning_bridge"),
        ("novelfinder/services/autonomous_research.py", ("research_gaps",), "research_planner"),
    ),
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".r411.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def _atomic_json(path: Path, payload: Any) -> None:
    _atomic_text(path, json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _candidate_folder(root: Path, candidate_id: str) -> Path | None:
    if _CANDIDATE_ID_RE.fullmatch(candidate_id) is None:
        return None
    try:
        resolved_root = root.resolve()
        folder = (resolved_root / candidate_id).resolve()
    except (OSError, RuntimeError):
        return None
    if folder.parent != resolved_root or folder.name != candidate_id:
        return None
    return folder


def _safe_child_file(parent: Path, name: str) -> Path | None:
    try:
        resolved_parent = parent.resolve()
        path = (resolved_parent / name).resolve()
    except (OSError, RuntimeError):
        return None
    if path.parent != resolved_parent or path.name != name:
        return None
    return path


@dataclass(frozen=True)
class IntegrationBinderConfig:
    enabled: bool = False
    automatic_binding: bool = False
    max_candidates_per_cycle: int = 4
    semantic_equivalence_runs: int = 5
    subprocess_timeout_seconds: float = 0.5
    generate_production_patch: bool = False
    automatic_patch_apply: bool = False
    automatic_candidate_activation: bool = False
    automatic_install: bool = False
    automatic_promotion: bool = False
    automatic_stable_mutation: bool = False
    network_enabled: bool = False
    llm_enabled: bool = False
    gpu_enabled: bool = False
    use_private_credentials: bool = False
    allow_paid_api: bool = False

    @classmethod
    def from_mapping(cls, value: dict[str, Any] | None) -> "IntegrationBinderConfig":
        data = dict(value or {})
        kwargs = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        # enabled/automatic_binding/subprocess_timeout_seconds default to an
        # unresolved policy id when no override sets them; every other
        # sentinel-backed field below is forced to a concrete value
        # regardless, so only these three need a safe fallback before use.
        kwargs.setdefault("enabled", False)
        kwargs.setdefault("automatic_binding", False)
        kwargs.setdefault("subprocess_timeout_seconds", 0.5)
        cfg = cls(**kwargs)
        try:
            max_candidates = max(1, min(8, int(cfg.max_candidates_per_cycle)))
        except Exception:
            max_candidates = 4
        try:
            runs = max(3, min(12, int(cfg.semantic_equivalence_runs)))
        except Exception:
            runs = 5
        try:
            timeout = policy_dynamic_value('dyn_03e89b80cba2eabeb6f9a1b4', max(0.5, min(5.0, float(cfg.subprocess_timeout_seconds))))
        except Exception:
            # the previous fallback here was itself an unresolved policy id
            timeout = 0.5
        return cls(
            enabled=bool(cfg.enabled),
            automatic_binding=bool(cfg.automatic_binding),
            max_candidates_per_cycle=max_candidates,
            semantic_equivalence_runs=runs,
            subprocess_timeout_seconds=timeout,
            generate_production_patch=False,
            automatic_patch_apply=False,
            automatic_candidate_activation=False,
            automatic_install=False,
            automatic_promotion=False,
            automatic_stable_mutation=False,
            network_enabled=False,
            llm_enabled=False,
            gpu_enabled=False,
            use_private_credentials=False,
            allow_paid_api=False,
        )


def render_binding_adapter(
    *,
    candidate_id: str,
    target_domain: str,
    integration_point: str,
    target_path: str,
    target_symbol: str,
    baseline_sha256: str,
    candidate_source_sha256: str,
    route_bias_delta: float,
) -> str:
    delta = format(float(route_bias_delta), ".12g")
    return "\n".join([
        "# NovelFinder R4.11 quarantine integration binding adapter",
        "# Pure policy mirror. No imports, I/O, network, external execution, eval or production mutation.",
        f"CANDIDATE_ID = {candidate_id!r}",
        f"TARGET_DOMAIN = {target_domain!r}",
        f"INTEGRATION_POINT = {integration_point!r}",
        f"TARGET_PATH = {target_path!r}",
        f"TARGET_SYMBOL = {target_symbol!r}",
        f"BASELINE_SHA256 = {baseline_sha256!r}",
        f"CANDIDATE_SOURCE_SHA256 = {candidate_source_sha256!r}",
        f"ROUTE_BIAS_DELTA = {float(route_bias_delta)!r}",
        "",
        "def apply_bound_bias(base_score, local, verified, confidence):",
        "    base = max(0.0, min(1.0, float(base_score)))",
        "    trust = max(0.0, min(1.0, float(confidence)))",
        "    gate = 1.0 if bool(local) and bool(verified) else 0.0",
        f"    return max(0.0, min(1.0, base + {delta} * gate * trust))",
        "",
    ])


_FORBIDDEN = (
    ast.Import, ast.ImportFrom, ast.With, ast.AsyncWith, ast.ClassDef, ast.Lambda,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Await,
    ast.Yield, ast.YieldFrom, ast.Global, ast.Nonlocal, ast.Delete, ast.While,
    ast.For, ast.AsyncFor, ast.Try, ast.Raise,
)


def validate_binding_adapter(source: str) -> dict[str, Any]:
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        return {"ok": False, "reason": "syntax_error", "detail": str(exc)}
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    if [n.name for n in funcs] != ["apply_bound_bias"]:
        return {"ok": False, "reason": "unexpected_functions"}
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
        "source_sha256": _sha_bytes(source.encode("utf-8")),
        "ast_nodes": sum(1 for _ in ast.walk(tree)),
        "imports": 0,
        "file_io": 0,
        "network": 0,
        "subprocess": 0,
        "production_mutation": 0,
    }


def _symbol_info(path: Path, names: tuple[str, ...]) -> dict[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8-sig")
        tree = ast.parse(text, filename=str(path))
    except Exception:
        return None
    lines = text.splitlines(keepends=True)
    for wanted in names:
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == wanted:
                start = int(node.lineno)
                end = int(getattr(node, "end_lineno", node.lineno))
                src = "".join(lines[start - 1:end])
                return {
                    "symbol": wanted,
                    "line_start": start,
                    "line_end": end,
                    "symbol_sha256": _sha_bytes(src.encode("utf-8")),
                    "file_sha256": _sha_file(path),
                    "parse_ok": True,
                }
    return None


def _candidate_source_contract(
    source: str, *, candidate_id: str, manifest: dict[str, Any]
) -> dict[str, Any]:
    try:
        return validate_candidate_source(
            source,
            candidate_id=candidate_id,
            target_domain=str(manifest.get("target_domain") or ""),
            integration_point=str(manifest.get("integration_point") or ""),
            resource_ref_hash=str(manifest.get("resource_ref_hash") or ""),
            route_bias_delta=float(manifest.get("route_bias_delta")),
        )
    except (TypeError, ValueError, OverflowError) as exc:
        return {"ok": False, "reason": "candidate_manifest_invalid", "detail": type(exc).__name__}


class IntegrationTargetBinderR411:
    """Binds R4.10-evaluated candidates to live consumer anchors without mutating them.

    R4.11 records the exact live file/symbol and baseline hashes, creates a pure
    quarantine adapter semantically equivalent to the R4.9 policy, and emits a
    patch *plan*. It intentionally does not generate/apply a production patch.
    A later domain-specific shadow stage must validate the bound consumer before
    R4.4 can prepare anything for human approval.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.settings = self.root / "data/settings/integration_target_binder_r411.json"
        self.evolution = self.root / "data/evolution"
        self.r410_handoff = self.evolution / "governed_candidate_evaluation_r410_handoff.json"
        self.r49_root = self.evolution / "r49_quarantine"
        self.binding_root = self.evolution / "r411_integration_bindings"
        self.db_path = self.root / "data/learning/integration_target_binder_r411.sqlite"
        self.report_path = self.root / "data/learning/integration_target_binder_r411.json"
        self.handoff_path = self.evolution / "integration_target_binder_r411_handoff.json"
        self._ensure_db()

    def config(self) -> IntegrationBinderConfig:
        return IntegrationBinderConfig.from_mapping(_read_json(self.settings))

    def _connection(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_db(self) -> None:
        with closing(self._connection()) as conn, conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS integration_bindings_r411(
                    candidate_id TEXT PRIMARY KEY,
                    target_domain TEXT NOT NULL,
                    integration_point TEXT NOT NULL,
                    target_path TEXT NOT NULL,
                    target_symbol TEXT NOT NULL,
                    baseline_sha256 TEXT NOT NULL,
                    symbol_sha256 TEXT NOT NULL,
                    candidate_source_sha256 TEXT NOT NULL,
                    route_bias_delta REAL NOT NULL,
                    binding_fingerprint TEXT NOT NULL,
                    semantic_equivalence INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    bundle_path TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_r411_status ON integration_bindings_r411(status,target_domain)")

    def _r410_candidates(self) -> list[dict[str, Any]]:
        data = _read_json(self.r410_handoff)
        rows: list[dict[str, Any]] = []
        for row in data.get("candidates") or []:
            if not isinstance(row, dict):
                continue
            candidate_id = str(row.get("candidate_id") or "")
            if _CANDIDATE_ID_RE.fullmatch(candidate_id) is None:
                continue
            if str(row.get("status") or "") != R410_READY:
                continue
            if not (row.get("r41_passed") and row.get("r42_passed") and row.get("r43_passed")):
                continue
            domain = str(row.get("target_domain") or "")
            if domain not in TARGETS:
                continue
            rows.append(dict(row))
        return rows

    def _r410_bundle(self, row: dict[str, Any]) -> tuple[dict[str, Any], Path | None]:
        value = str(row.get("bundle_path") or "").strip()
        candidate_id = str(row.get("candidate_id") or "")
        folder = _candidate_folder(self.evolution / "r410_governed_evaluation", candidate_id)
        if folder is None:
            return {}, None
        local = _safe_child_file(folder, "r410_bundle.json")
        if local is None:
            return {}, None
        candidates: list[Path] = []
        if value:
            try:
                provided = Path(value).resolve()
            except (OSError, RuntimeError):
                provided = Path()
            if provided == local and provided.is_file():
                candidates.append(provided)
        if local.is_file() and local not in candidates:
            candidates.append(local)
        for p in candidates:
            data = _read_json(p)
            if data and str(data.get("candidate_id") or "") == candidate_id:
                return data, p
        return {}, None

    def _r49_candidate(self, candidate_id: str) -> tuple[dict[str, Any], str, Path | None]:
        folder = _candidate_folder(self.r49_root, candidate_id)
        if folder is None:
            return {}, "", None
        manifest_path = _safe_child_file(folder, "candidate.json")
        source_path = _safe_child_file(folder, "candidate.py")
        if manifest_path is None or source_path is None:
            return {}, "", None
        manifest = _read_json(manifest_path)
        if not manifest or str(manifest.get("candidate_id") or "") != candidate_id or not source_path.is_file():
            return {}, "", None
        try:
            source = source_path.read_text(encoding="utf-8-sig")
        except OSError:
            return {}, "", None
        return manifest, source, source_path

    def _select_target(self, domain: str) -> dict[str, Any] | None:
        for rel, symbols, role in TARGETS.get(domain, ()):
            path = self.root / rel
            if not path.is_file():
                continue
            info = _symbol_info(path, symbols)
            if not info:
                continue
            return {
                "target_path": rel,
                "target_role": role,
                **info,
            }
        return None

    def _binding_fingerprint(self, *, candidate_id: str, candidate_sha: str, r410_sha: str, target: dict[str, Any], route_bias_delta: float) -> str:
        raw = "|".join([
            VERSION,
            candidate_id,
            candidate_sha,
            r410_sha,
            str(target.get("target_path") or ""),
            str(target.get("symbol") or ""),
            str(target.get("file_sha256") or ""),
            str(target.get("symbol_sha256") or ""),
            format(float(route_bias_delta), ".12g"),
        ])
        return _sha_bytes(raw.encode("utf-8"))

    def _semantic_equivalence(self, candidate_path: Path, adapter_path: Path, cfg: IntegrationBinderConfig) -> dict[str, Any]:
        helper = r'''import json,sys
cp,ap,runs=sys.argv[1],sys.argv[2],int(sys.argv[3])
def load(path):
    ns={"__builtins__":{"max":max,"min":min,"float":float,"bool":bool}}
    src=open(path,"r",encoding="utf-8-sig").read()
    exec(compile(src,path,"exec"),ns,ns)
    return ns
c=load(cp); a=load(ap)
cases=[(0.0,True,True,0.0),(0.2,True,True,0.5),(0.42,True,True,0.75),(0.55,True,True,0.82),(0.68,True,True,0.95),(0.54,False,True,0.9),(0.54,True,False,0.9),(0.96,True,True,1.0),(1.0,True,True,1.0),(0.5,False,False,1.0)]
errors=[]; obs=0; maxdiff=0.0
for _ in range(runs):
  for case in cases:
    x=float(c["adjust_score"](*case)); y=float(a["apply_bound_bias"](*case)); obs+=1; d=abs(x-y); maxdiff=max(maxdiff,d)
    if d>1e-12: errors.append({"case":case,"candidate":x,"adapter":y,"diff":d})
print(json.dumps({"passed":not errors,"runs":runs,"observations":obs,"errors":len(errors),"max_abs_diff":maxdiff,"isolated_python":True,"network_used":False,"llm_used":False,"gpu_used":False}))
'''
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-S", "-c", helper, str(candidate_path), str(adapter_path), str(cfg.semantic_equivalence_runs)],
                cwd=str(self.root), capture_output=True, text=True, timeout=cfg.subprocess_timeout_seconds,
            )
        except Exception as exc:
            return {"passed": False, "reason": type(exc).__name__, "errors": 1, "runs": 0, "observations": 0}
        if proc.returncode != 0:
            return {"passed": False, "reason": "subprocess_failed", "returncode": proc.returncode, "stderr": (proc.stderr or "")[-500:], "errors": 1, "runs": 0, "observations": 0}
        try:
            value = json.loads(proc.stdout)
            return value if isinstance(value, dict) else {"passed": False, "reason": "invalid_json", "errors": 1}
        except Exception:
            return {"passed": False, "reason": "invalid_json", "errors": 1}

    def scan(self) -> dict[str, Any]:
        rows = []
        for row in self._r410_candidates():
            cid = str(row.get("candidate_id") or "")
            domain = str(row.get("target_domain") or "")
            bundle, bundle_path = self._r410_bundle(row)
            manifest, source, source_path = self._r49_candidate(cid)
            target = self._select_target(domain)
            source_contract = _candidate_source_contract(source, candidate_id=cid, manifest=manifest) if source else {"ok": False, "reason": "candidate_missing"}
            expected_sha = str(bundle.get("source_sha256") or row.get("source_sha256") or manifest.get("source_sha256") or "")
            actual_sha = _sha_bytes(source.encode("utf-8")) if source else ""
            candidate_ok = bool(source and source_path and source_contract.get("ok") and expected_sha and actual_sha == expected_sha and str(manifest.get("source_sha256") or "") == actual_sha)
            rows.append({
                "candidate_id": cid,
                "target_domain": domain,
                "net_gain": round(float(row.get("net_gain") or (bundle.get("evaluation") or {}).get("net_gain") or 0.0), 8),
                "r410_bundle_present": bool(bundle_path),
                "candidate_source_valid": candidate_ok,
                "target_resolved": bool(target),
                "target_path": target.get("target_path") if target else None,
                "target_symbol": target.get("symbol") if target else None,
                "baseline_sha256": target.get("file_sha256") if target else None,
                "integration_point": manifest.get("integration_point"),
                "route_bias_delta": manifest.get("route_bias_delta"),
            })
        cfg = self.config()
        return {
            "version": VERSION,
            "state": "ready" if cfg.enabled else "disabled",
            "candidate_count": len(rows),
            "bindable_count": sum(1 for r in rows if r["r410_bundle_present"] and r["candidate_source_valid"] and r["target_resolved"]),
            "candidates": rows,
            "automatic_binding": bool(cfg.automatic_binding),
            "generate_production_patch": False,
            "automatic_patch_apply": False,
            "r44_prepare_eligible": False,
            "r44_block_reason": "bound_domain_shadow_not_run",
            "production_source_mutation": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
        }

    def _existing(self, candidate_id: str) -> dict[str, Any] | None:
        with closing(self._connection()) as conn, conn:
            row = conn.execute("SELECT * FROM integration_bindings_r411 WHERE candidate_id=?", (candidate_id,)).fetchone()
        return dict(row) if row else None

    def _bind_one(self, row: dict[str, Any]) -> dict[str, Any]:
        cfg = self.config()
        cid = str(row.get("candidate_id") or "")
        domain = str(row.get("target_domain") or "")
        binding_folder = _candidate_folder(self.binding_root, cid)
        if binding_folder is None:
            return {"candidate_id": cid, "target_domain": domain, "status": STATUS_WATCH, "reason": "candidate_id_or_binding_path_invalid"}
        bundle, bundle_path = self._r410_bundle(row)
        if not bundle or bundle_path is None:
            return {"candidate_id": cid, "target_domain": domain, "status": STATUS_WATCH, "reason": "r410_bundle_missing"}
        if str(bundle.get("status") or "") != R410_READY or not (bundle.get("r41_passed") and bundle.get("r42_passed") and bundle.get("r43_passed")):
            return {"candidate_id": cid, "target_domain": domain, "status": STATUS_WATCH, "reason": "r410_not_ready"}
        manifest, source, candidate_path = self._r49_candidate(cid)
        if not manifest or not source or candidate_path is None:
            return {"candidate_id": cid, "target_domain": domain, "status": STATUS_WATCH, "reason": "r49_candidate_missing"}
        if str(manifest.get("target_domain") or "") != domain or str(manifest.get("integration_point") or "") != SUPPORTED_DOMAINS.get(domain):
            return {"candidate_id": cid, "target_domain": domain, "status": STATUS_WATCH, "reason": "candidate_target_contract_mismatch"}
        source_contract = _candidate_source_contract(source, candidate_id=cid, manifest=manifest)
        source_sha = _sha_bytes(source.encode("utf-8"))
        if not source_contract.get("ok") or source_sha != str(manifest.get("source_sha256") or "") or source_sha != str(bundle.get("source_sha256") or ""):
            return {"candidate_id": cid, "target_domain": domain, "status": STATUS_WATCH, "reason": "candidate_source_hash_or_contract_mismatch"}
        try:
            route_bias_delta = float(manifest.get("route_bias_delta"))
        except Exception:
            return {"candidate_id": cid, "target_domain": domain, "status": STATUS_WATCH, "reason": "route_bias_delta_invalid"}
        if not (0.0 < route_bias_delta <= 0.12):
            return {"candidate_id": cid, "target_domain": domain, "status": STATUS_WATCH, "reason": "route_bias_delta_out_of_bounds"}
        integration_point = str(manifest.get("integration_point") or "")
        if not integration_point.startswith("resource_router."):
            return {"candidate_id": cid, "target_domain": domain, "status": STATUS_WATCH, "reason": "integration_point_not_resource_router"}
        target = self._select_target(domain)
        if not target:
            return {"candidate_id": cid, "target_domain": domain, "status": STATUS_WATCH, "reason": "safe_target_not_resolved"}
        r410_sha = _sha_file(bundle_path)
        fingerprint = self._binding_fingerprint(candidate_id=cid, candidate_sha=source_sha, r410_sha=r410_sha, target=target, route_bias_delta=route_bias_delta)
        previous = self._existing(cid)
        folder = binding_folder
        manifest_path = folder / "binding_manifest.json"
        if previous and str(previous.get("binding_fingerprint") or "") == fingerprint and str(previous.get("status") or "") == STATUS_BOUND and manifest_path.is_file():
            cached = _read_json(manifest_path)
            if cached:
                cached["cache_hit"] = True
                return cached

        folder.mkdir(parents=True, exist_ok=True)
        adapter_path = folder / "binding_adapter.py"
        adapter_source = render_binding_adapter(
            candidate_id=cid,
            target_domain=domain,
            integration_point=integration_point,
            target_path=str(target["target_path"]),
            target_symbol=str(target["symbol"]),
            baseline_sha256=str(target["file_sha256"]),
            candidate_source_sha256=source_sha,
            route_bias_delta=route_bias_delta,
        )
        adapter_validation = validate_binding_adapter(adapter_source)
        if not adapter_validation.get("ok"):
            return {"candidate_id": cid, "target_domain": domain, "status": STATUS_WATCH, "reason": "adapter_validation_failed"}
        _atomic_text(adapter_path, adapter_source)
        equivalence = self._semantic_equivalence(candidate_path, adapter_path, cfg)
        passed = bool(equivalence.get("passed"))
        status = STATUS_BOUND if passed else STATUS_WATCH
        now = utc_now()
        patch_plan = {
            "version": VERSION,
            "candidate_id": cid,
            "target_domain": domain,
            "integration_point": integration_point,
            "target_path": str(target["target_path"]),
            "target_role": str(target["target_role"]),
            "target_symbol": str(target["symbol"]),
            "target_line_start": int(target["line_start"]),
            "target_line_end": int(target["line_end"]),
            "baseline_sha256": str(target["file_sha256"]),
            "symbol_sha256": str(target["symbol_sha256"]),
            "candidate_source_sha256": source_sha,
            "r410_bundle_sha256": r410_sha,
            "route_bias_delta": route_bias_delta,
            "binding_adapter": str(adapter_path),
            "binding_adapter_sha256": _sha_file(adapter_path),
            "semantic_equivalence": equivalence,
            "production_patch_generated": False,
            "patch_generation_deferred_reason": "domain_specific_bound_shadow_required",
            "next_stage": "r4.12_bound_domain_shadow_and_patch_synthesis",
            "r44_prepare_eligible": False,
            "r44_block_reason": "bound_domain_shadow_not_run",
            "production_source_mutation": False,
            "automatic_patch_apply": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
        }
        _atomic_json(folder / "binding_patch_plan.json", patch_plan)
        binding = {
            **patch_plan,
            "generated_at": now,
            "status": status,
            "binding_fingerprint": fingerprint,
            "r41_passed": True,
            "r42_passed": True,
            "r43_passed": True,
            "real_outcomes": int(row.get("real_outcomes") or (bundle.get("evaluation") or {}).get("real_outcomes") or 0),
            "unique_probes": int(row.get("unique_probes") or (bundle.get("evaluation") or {}).get("unique_probes") or 0),
            "real_success_rate": round(float(row.get("real_success_rate") or (bundle.get("evaluation") or {}).get("success_rate") or 0.0), 6),
            "net_gain": round(float(row.get("net_gain") or (bundle.get("evaluation") or {}).get("net_gain") or 0.0), 8),
        }
        _atomic_json(manifest_path, binding)
        with closing(self._connection()) as conn, conn:
            old = conn.execute("SELECT created_at FROM integration_bindings_r411 WHERE candidate_id=?", (cid,)).fetchone()
            created = str(old[0]) if old else now
            conn.execute(
                """INSERT OR REPLACE INTO integration_bindings_r411(
                    candidate_id,target_domain,integration_point,target_path,target_symbol,baseline_sha256,symbol_sha256,
                    candidate_source_sha256,route_bias_delta,binding_fingerprint,semantic_equivalence,status,bundle_path,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (cid, domain, integration_point, str(target["target_path"]), str(target["symbol"]), str(target["file_sha256"]),
                 str(target["symbol_sha256"]), source_sha, route_bias_delta, fingerprint, int(passed), status, str(folder), created, now),
            )
        return binding

    def bindings(self, status: str | None = None, limit: int = 1) -> list[dict[str, Any]]:
        where = ""
        args: list[Any] = []
        if status:
            where = "WHERE status=?"
            args.append(status)
        args.append(max(1, min(100, int(limit))))
        with closing(self._connection()) as conn, conn:
            rows = conn.execute(
                f"SELECT * FROM integration_bindings_r411 {where} ORDER BY target_domain,candidate_id LIMIT ?", args
            ).fetchall()
        out = []
        for row in rows:
            out.append({
                "candidate_id": str(row["candidate_id"]),
                "target_domain": str(row["target_domain"]),
                "integration_point": str(row["integration_point"]),
                "target_path": str(row["target_path"]),
                "target_symbol": str(row["target_symbol"]),
                "baseline_sha256": str(row["baseline_sha256"]),
                "symbol_sha256": str(row["symbol_sha256"]),
                "candidate_source_sha256": str(row["candidate_source_sha256"]),
                "route_bias_delta": round(float(row["route_bias_delta"]), 6),
                "semantic_equivalence": bool(row["semantic_equivalence"]),
                "status": str(row["status"]),
                "bundle_path": str(row["bundle_path"]),
                "consumer_action": "run_r412_bound_domain_shadow_before_patch_synthesis",
                "r44_prepare_eligible": False,
            })
        return out

    def summary(self) -> dict[str, Any]:
        with closing(self._connection()) as conn, conn:
            row = conn.execute(
                """SELECT COUNT(*) AS total,
                    SUM(CASE WHEN status=? THEN 1 ELSE 0 END) AS bound,
                    SUM(CASE WHEN status=? THEN 1 ELSE 0 END) AS watch
                   FROM integration_bindings_r411""",
                (STATUS_BOUND, STATUS_WATCH),
            ).fetchone()
        cfg = self.config()
        bound = self.bindings(STATUS_BOUND, cfg.max_candidates_per_cycle)
        return {
            "version": VERSION,
            "state": "ready" if cfg.enabled else "disabled",
            "binding_count": int((row["total"] if row else 0) or 0),
            "bound_waiting_domain_shadow_count": int((row["bound"] if row else 0) or 0),
            "watchlist_count": int((row["watch"] if row else 0) or 0),
            "handoff_bindings": bound,
            "automatic_binding": bool(cfg.automatic_binding),
            "production_patch_generated": False,
            "production_source_mutation": False,
            "r44_prepare_eligible": False,
            "r44_block_reason": "bound_domain_shadow_not_run",
            "r44_human_approval_preserved": True,
            "automatic_patch_apply": False,
            "automatic_install": False,
            "automatic_promotion": False,
            "automatic_stable_mutation": False,
            "network_used": False,
            "llm_used": False,
            "gpu_used": False,
        }

    def run_cycle(self) -> dict[str, Any]:
        cfg = self.config()
        results: list[dict[str, Any]] = []
        if cfg.enabled and cfg.automatic_binding:
            for row in self._r410_candidates()[: cfg.max_candidates_per_cycle]:
                results.append(self._bind_one(row))
        report = self.summary()
        report["generated_at"] = utc_now()
        report["bound_this_cycle"] = sum(1 for r in results if r.get("status") == STATUS_BOUND and not r.get("cache_hit"))
        report["cache_hits_this_cycle"] = sum(1 for r in results if r.get("cache_hit"))
        report["cycle_results"] = [
            {
                "candidate_id": r.get("candidate_id"),
                "target_domain": r.get("target_domain"),
                "target_path": r.get("target_path"),
                "target_symbol": r.get("target_symbol"),
                "status": r.get("status"),
                "semantic_equivalence": bool((r.get("semantic_equivalence") or {}).get("passed") if isinstance(r.get("semantic_equivalence"), dict) else r.get("semantic_equivalence")),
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
                "purpose": "bind R4.10-evaluated candidates to exact live consumer anchors; domain-specific bound shadow remains mandatory before source patch synthesis and R4.4 prepare",
                "bindings": report["handoff_bindings"],
                "next_stage": "r4.12_bound_domain_shadow_and_patch_synthesis",
                "production_patch_generated": False,
                "r44_prepare_eligible": False,
                "r44_block_reason": "bound_domain_shadow_not_run",
                "r44_human_approval_required": True,
                "automatic_patch_apply": False,
                "automatic_install": False,
                "automatic_promotion": False,
                "automatic_stable_mutation": False,
                "network_used": False,
                "llm_used": False,
                "gpu_used": False,
            },
        )
        return report

    def self_test(self) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="nf-r411-selftest-") as td:
            root = Path(td)
            candidate_id = "r49_" + "e" * 24
            resource_ref_hash = "a" * 24
            (root / "data/settings").mkdir(parents=True, exist_ok=True)
            (root / "data/evolution/r49_quarantine" / candidate_id).mkdir(parents=True, exist_ok=True)
            (root / "data/evolution/r410_governed_evaluation" / candidate_id).mkdir(parents=True, exist_ok=True)
            target = root / "novelfinder/services/local_translation.py"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("def translation_backend_status():\n    return {'recommended_engine':'m2m100'}\n", encoding="utf-8")
            delta = 0.04
            source = render_candidate_source(
                candidate_id,
                "translation",
                SUPPORTED_DOMAINS["translation"],
                resource_ref_hash,
                delta,
            )
            source_path = root / "data/evolution/r49_quarantine" / candidate_id / "candidate.py"
            source_path.write_text(source, encoding="utf-8")
            source_sha = _sha_bytes(source.encode("utf-8"))
            _atomic_json(root / "data/evolution/r49_quarantine" / candidate_id / "candidate.json", {
                "candidate_id": candidate_id, "target_domain": "translation",
                "integration_point": SUPPORTED_DOMAINS["translation"], "resource_ref_hash": resource_ref_hash,
                "route_bias_delta": delta,
                "source_sha256": source_sha,
            })
            bundle_path = root / "data/evolution/r410_governed_evaluation" / candidate_id / "r410_bundle.json"
            _atomic_json(bundle_path, {
                "candidate_id": candidate_id, "target_domain": "translation", "source_sha256": source_sha,
                "status": R410_READY, "r41_passed": True, "r42_passed": True, "r43_passed": True,
                "evaluation": {"net_gain": 0.08, "real_outcomes": 2, "unique_probes": 2},
            })
            _atomic_json(root / "data/evolution/governed_candidate_evaluation_r410_handoff.json", {
                "candidates": [{
                    "candidate_id": candidate_id, "target_domain": "translation", "status": R410_READY,
                    "r41_passed": True, "r42_passed": True, "r43_passed": True,
                    "real_outcomes": 2, "unique_probes": 2, "real_success_rate": 1.0, "net_gain": 0.08,
                    "bundle_path": str(bundle_path),
                }]
            })
            _atomic_json(root / "data/settings/integration_target_binder_r411.json", {"enabled": True, "automatic_binding": True})
            service = IntegrationTargetBinderR411(root)
            first = service.run_cycle()
            second = service.run_cycle()
            binding = first.get("handoff_bindings") or []
            ok = bool(
                first.get("bound_waiting_domain_shadow_count") == 1
                and binding
                and binding[0].get("target_path") == "novelfinder/services/local_translation.py"
                and binding[0].get("target_symbol") == "translation_backend_status"
                and second.get("cache_hits_this_cycle") == 1
            )
            return {
                "version": VERSION,
                "state": "pass" if ok else "fail",
                "bound_count": first.get("bound_waiting_domain_shadow_count"),
                "cache_hits_second_cycle": second.get("cache_hits_this_cycle"),
                "production_patch_generated": False,
                "production_source_mutation": False,
                "network_used": False,
                "llm_used": False,
                "gpu_used": False,
                "real_candidate_consumed": False,
            }


__all__ = [
    "IntegrationBinderConfig", "IntegrationTargetBinderR411", "render_binding_adapter",
    "validate_binding_adapter", "STATUS_BOUND", "STATUS_WATCH", "VERSION",
]
