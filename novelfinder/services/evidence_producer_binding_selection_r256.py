from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import argparse
import hashlib
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

VERSION = "LCF-R2.5.6-evidence-producer-binding-selection"
REQUIRED_DISCOVERY_VERSION = "LCF-R2.5.5.4-real-producer-discovery-precision-headroom-hotfix"
DEFAULT_ROOT = derive_project_root()

KINDS = (
    "unit_test",
    "execution",
    "tool_result",
    "math_physics_verifier",
    "gold_corpus",
)

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "read_only_selection": True,
    "binding_activation": False,
    "source_mutation": False,
    "math_physics_primary_foundation": True,
    "student_training_started": False,
    "automatic_weight_training": False,
    "require_source_hash_match": True,
    "max_mutation_risk": 0.35,
    "mmr_redundancy_penalty": 0.18,
    "pareto_bonus": 0.03,
    "score_thresholds": {
        "unit_test": 0.90,
        "execution": 0.88,
        "tool_result": 0.88,
        "math_physics_verifier": 0.82,
        "gold_corpus": 0.90,
    },
    "selection_caps": {
        "unit_test": 8,
        "execution": 3,
        "tool_result": 4,
        "math_physics_verifier": 4,
        "gold_corpus": 1,
    },
    "minimum_selection_counts": {
        "unit_test": 5,
        "execution": 2,
        "tool_result": 2,
        "math_physics_verifier": 2,
        "gold_corpus": 1,
    },
    "unit_test_domains": {
        "cognitive": ["cognitive", "router", "foundry", "teacher", "student"],
        "resource": ["resource", "compute", "governor", "recovery", "gpu", "vram"],
        "research": ["research", "search", "strategy"],
        "translation": ["translation", "multilingual", "gold", "corpus"],
        "media_dubbing": ["dubbing", "audio", "voice", "media", "tts"],
        "evolution": ["evolution", "mutation", "candidate", "autonomy", "promotion"],
        "publishing": ["publish", "youtube", "vimeo", "tiktok", "facebook", "instagram"],
        "integrity": ["manifest", "installer", "integrity", "rollback", "backup", "stable"],
    },
}

NETWORK_IMPORTS = {"requests", "urllib", "httpx", "webbrowser", "googleapiclient"}
RISK_TERMS = (
    "publish", "youtube", "vimeo", "tiktok", "facebook", "instagram",
    "installer", "repair", "self_heal", "promotion", "mutation",
    "autonomous_code_worker", "resource_acquisition", "forge", "signup",
    "access_executor", "simplelogin", "dubbing",
)
FIRST_WAVE_POSITIVE_TERMS = (
    "probe", "doctor", "canary", "verifier", "benchmark", "evidence",
    "resolver", "failure_learning", "compute_broker",
)
TOKEN_STOP = {
    "test", "tests", "novelfinder", "services", "devtools", "python", "main",
    "class", "return", "from", "with", "self", "true", "false", "none",
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def norm_path(value: str) -> str:
    return str(value or "").replace("\\", "/").lstrip("./")


def safe_under(root: Path, rel: str) -> Path | None:
    try:
        p = (root / Path(norm_path(rel))).resolve()
        p.relative_to(root.resolve())
        return p
    except Exception:
        return None


def _features(candidate: Mapping[str, Any]) -> dict[str, float]:
    raw = candidate.get("features") if isinstance(candidate.get("features"), dict) else {}
    return {
        "semantic_strength": clamp01(float(raw.get("semantic_strength") or 0.0)),
        "structured_output": clamp01(float(raw.get("structured_output") or 0.0)),
        "outcome_observability": clamp01(float(raw.get("outcome_observability") or 0.0)),
        "determinism_prior": clamp01(float(raw.get("determinism_prior") or 0.0)),
        "mutation_risk": clamp01(float(raw.get("mutation_risk") or 1.0)),
        "observability": clamp01(float(raw.get("observability") or 0.0)),
    }


def _python_parse_ok(candidate: Mapping[str, Any]) -> bool:
    if str(candidate.get("file_type") or "").casefold() != ".py":
        return True
    symbols = candidate.get("python_symbols") if isinstance(candidate.get("python_symbols"), dict) else {}
    return symbols.get("parse_ok") is True


def _scope_authority(candidate: Mapping[str, Any]) -> float:
    path = norm_path(str(candidate.get("source_path") or "")).casefold()
    kind = str(candidate.get("kind") or "")
    if kind == "unit_test" and (path.startswith("tests/") or path.startswith("devtools/test_")):
        return 1.0
    if kind in {"execution", "tool_result", "math_physics_verifier", "gold_corpus"} and path.startswith("novelfinder/services/"):
        return 1.0
    if kind == "gold_corpus" and path.startswith((
        "data/gold/", "data/corpus/", "data/corpora/", "data/fixtures/",
        "data/evaluation/", "data/benchmarks/",
    )):
        return 1.0
    return 0.0


def _symbol_text(candidate: Mapping[str, Any]) -> str:
    symbols = candidate.get("python_symbols") if isinstance(candidate.get("python_symbols"), dict) else {}
    values = [str(candidate.get("source_path") or "")]
    values.extend(str(x) for x in symbols.get("functions") or [])
    values.extend(str(x) for x in symbols.get("classes") or [])
    return " ".join(values).casefold()


def _side_effect_risk(candidate: Mapping[str, Any]) -> float:
    path = norm_path(str(candidate.get("source_path") or "")).casefold()
    symbols = candidate.get("python_symbols") if isinstance(candidate.get("python_symbols"), dict) else {}
    imports = {str(x).casefold() for x in symbols.get("imports") or []}
    risk = 0.0
    if NETWORK_IMPORTS & imports:
        risk = max(risk, 0.35)
    if any(term in path for term in RISK_TERMS):
        risk = max(risk, 0.55)
    kind = str(candidate.get("kind") or "")
    if kind == "unit_test":
        risk *= 0.15
    elif kind in {"tool_result", "math_physics_verifier", "gold_corpus"}:
        # These first-wave plans observe a result; they do not execute the producer.
        risk *= 0.35
    return round(clamp01(risk), 6)


def _suitability_adjustment(candidate: Mapping[str, Any]) -> float:
    path = norm_path(str(candidate.get("source_path") or "")).casefold()
    kind = str(candidate.get("kind") or "")
    value = 0.0
    if any(term in path for term in FIRST_WAVE_POSITIVE_TERMS):
        value += 0.06
    if any(term in path for term in RISK_TERMS):
        value -= 0.08
    if kind == "unit_test":
        value += 0.04
    if kind == "math_physics_verifier":
        value += 0.05
    if kind == "gold_corpus":
        value += 0.05
    return value


def binding_utility(candidate: Mapping[str, Any]) -> dict[str, Any]:
    f = _features(candidate)
    score = clamp01(float(candidate.get("score") or 0.0))
    authority = _scope_authority(candidate)
    side_effect = _side_effect_risk(candidate)
    positive = (
        0.30 * score
        + 0.18 * f["determinism_prior"]
        + 0.17 * f["outcome_observability"]
        + 0.12 * f["observability"]
        + 0.08 * f["structured_output"]
        + 0.07 * f["semantic_strength"]
        + 0.08 * authority
    )
    penalty = 0.15 * f["mutation_risk"] + 0.12 * side_effect
    utility = positive - penalty + _suitability_adjustment(candidate)
    return {
        "binding_utility": round(utility, 6),
        "positive_evidence": round(positive, 6),
        "risk_penalty": round(penalty, 6),
        "scope_authority": round(authority, 6),
        "side_effect_risk": side_effect,
    }


def candidate_tokens(candidate: Mapping[str, Any]) -> set[str]:
    toks = set(re.findall(r"[a-z][a-z0-9]{2,}", _symbol_text(candidate)))
    return {x for x in toks if x not in TOKEN_STOP and not x.isdigit()}


def jaccard(a: Mapping[str, Any], b: Mapping[str, Any]) -> float:
    aa = candidate_tokens(a)
    bb = candidate_tokens(b)
    union = aa | bb
    if not union:
        return 0.0
    return len(aa & bb) / len(union)


def candidate_domains(candidate: Mapping[str, Any], config: Mapping[str, Any]) -> list[str]:
    text = _symbol_text(candidate)
    out: list[str] = []
    for domain, terms in (config.get("unit_test_domains") or {}).items():
        if any(str(term).casefold() in text for term in terms):
            out.append(str(domain))
    return out or ["general"]


def path_domain_hits(candidate: Mapping[str, Any], terms: Iterable[str]) -> int:
    path = norm_path(str(candidate.get("source_path") or "")).casefold()
    return sum(1 for term in terms if str(term).casefold() in path)


def all_domain_hits(candidate: Mapping[str, Any], terms: Iterable[str]) -> int:
    text = _symbol_text(candidate)
    return sum(1 for term in terms if str(term).casefold() in text)


def _dominates(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    fa = _features(a)
    fb = _features(b)
    va = (
        clamp01(float(a.get("score") or 0.0)),
        fa["determinism_prior"],
        fa["outcome_observability"],
        fa["observability"],
        1.0 - fa["mutation_risk"],
        1.0 - _side_effect_risk(a),
    )
    vb = (
        clamp01(float(b.get("score") or 0.0)),
        fb["determinism_prior"],
        fb["outcome_observability"],
        fb["observability"],
        1.0 - fb["mutation_risk"],
        1.0 - _side_effect_risk(b),
    )
    return all(x >= y - 1e-12 for x, y in zip(va, vb)) and any(x > y + 1e-12 for x, y in zip(va, vb))


def pareto_frontier(candidates: list[dict[str, Any]]) -> set[str]:
    frontier: set[str] = set()
    for candidate in candidates:
        if not any(other is not candidate and _dominates(other, candidate) for other in candidates):
            frontier.add(str(candidate.get("candidate_id") or ""))
    return frontier


def _eligible(candidate: Mapping[str, Any], config: Mapping[str, Any]) -> tuple[bool, str]:
    kind = str(candidate.get("kind") or "")
    if kind not in KINDS:
        return False, "unknown_kind"
    if str(candidate.get("state") or "") != "READY_CANDIDATE":
        return False, "not_ready"
    if str(candidate.get("precision_gate") or "") != "PASS":
        return False, "precision_gate_not_pass"
    threshold = float((config.get("score_thresholds") or {}).get(kind, 1.0))
    if float(candidate.get("score") or 0.0) < threshold:
        return False, "below_kind_threshold"
    if not _python_parse_ok(candidate):
        return False, "python_parse_not_ok"
    if _scope_authority(candidate) < 1.0:
        return False, "outside_first_wave_authority_scope"
    if norm_path(str(candidate.get("source_path") or "")).casefold() == "app.py":
        return False, "app_py_not_first_wave"
    if _features(candidate)["mutation_risk"] > float(config.get("max_mutation_risk", 0.35)):
        return False, "mutation_risk_too_high"
    return True, "eligible"


def _selection_class(kind: str) -> str:
    return {
        "unit_test": "SHADOW_TEST_POOL_CANDIDATE",
        "execution": "SAFE_WRAPPER_CANDIDATE",
        "tool_result": "POST_RESULT_HOOK_REVIEW",
        "math_physics_verifier": "VERIFIER_WRAPPER_CANDIDATE",
        "gold_corpus": "REFERENCE_ADAPTER_CANDIDATE",
    }[kind]


class EvidenceProducerBindingSelectionR256:
    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.discovery_path = self.root / "data" / "diagnostics" / "real_producer_discovery_r255" / "discovery_latest.json"
        self.config_path = self.root / "data" / "settings" / "evidence_producer_binding_selection_r256.json"
        self.runtime_dir = self.root / "data" / "runtime" / "evidence_producer_binding_selection_r256"
        self.diag_dir = self.root / "data" / "diagnostics" / "evidence_producer_binding_selection_r256"
        self.plan_path = self.runtime_dir / "binding_plan_candidate.json"
        self.latest_path = self.diag_dir / "selection_latest.json"
        self.config = self._load_config()

    def _load_config(self) -> dict[str, Any]:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        old = load_json(self.config_path, {}) if self.config_path.exists() else {}
        if isinstance(old, dict):
            # User-adjustable numerical caps/thresholds are accepted, architecture hard stops are not.
            for key in ("score_thresholds", "selection_caps", "minimum_selection_counts", "unit_test_domains"):
                if isinstance(old.get(key), dict):
                    cfg[key].update(old[key])
            for key in ("max_mutation_risk", "mmr_redundancy_penalty", "pareto_bonus"):
                if key in old:
                    cfg[key] = old[key]
        cfg.update({
            "version": VERSION,
            "local_only": True,
            "candidate_only": True,
            "read_only_selection": True,
            "binding_activation": False,
            "source_mutation": False,
            "student_training_started": False,
            "automatic_weight_training": False,
            "require_source_hash_match": True,
        })
        return cfg

    def _load_discovery(self) -> dict[str, Any]:
        data = load_json(self.discovery_path, {})
        if not isinstance(data, dict):
            raise RuntimeError("R2.5.5.4 discovery_latest.json is missing or invalid")
        if str(data.get("version") or "") != REQUIRED_DISCOVERY_VERSION:
            raise RuntimeError("R2.5.5.4 discovery version mismatch")
        if str(data.get("status") or "") != "PASS":
            raise RuntimeError("R2.5.5.4 discovery must PASS before binding selection")
        if bool(data.get("activation_performed")):
            raise RuntimeError("discovery unexpectedly reports activation")
        if bool(data.get("student_training_started")):
            raise RuntimeError("Student training must remain off")
        if data.get("r254_service_expected") is not True:
            raise RuntimeError("R2.5.4 adapter expectation is not proven")
        return data

    def _source_hash_status(self, candidate: Mapping[str, Any]) -> tuple[str, str | None]:
        path = safe_under(self.root, str(candidate.get("source_path") or ""))
        if path is None:
            return "PATH_ESCAPE", None
        if not path.is_file():
            return "MISSING", None
        current = sha_file(path)
        expected = str(candidate.get("source_sha256") or "").casefold()
        if not expected:
            return "NO_EXPECTED_SHA", current
        return ("MATCH" if current.casefold() == expected else "DRIFT"), current

    def _prepare_rows(self, discovery: Mapping[str, Any], *, verify_hashes: bool) -> tuple[list[dict[str, Any]], dict[str, int], list[dict[str, Any]]]:
        candidates = discovery.get("binding_candidates") if isinstance(discovery.get("binding_candidates"), list) else []
        rows: list[dict[str, Any]] = []
        rejected = {"not_eligible": 0, "source_drift_or_missing": 0}
        audit: list[dict[str, Any]] = []
        for raw in candidates:
            if not isinstance(raw, dict):
                continue
            ok, reason = _eligible(raw, self.config)
            if not ok:
                rejected["not_eligible"] += 1
                continue
            hash_status = "NOT_CHECKED"
            current_sha = None
            if verify_hashes:
                hash_status, current_sha = self._source_hash_status(raw)
                if hash_status != "MATCH":
                    rejected["source_drift_or_missing"] += 1
                    audit.append({
                        "candidate_id": raw.get("candidate_id"),
                        "source_path": raw.get("source_path"),
                        "status": hash_status,
                        "expected_sha256": raw.get("source_sha256"),
                        "current_sha256": current_sha,
                    })
                    continue
            row = dict(raw)
            row["source_hash_status"] = hash_status
            row["source_hash_verified"] = hash_status == "MATCH" if verify_hashes else False
            row["utility"] = binding_utility(row)
            row["domains"] = candidate_domains(row, self.config)
            rows.append(row)
        return rows, rejected, audit

    def _mmr_pick(self, pool: list[dict[str, Any]], selected: list[dict[str, Any]], frontier: set[str]) -> tuple[dict[str, Any], float, float]:
        lam = float(self.config.get("mmr_redundancy_penalty", 0.18))
        bonus = float(self.config.get("pareto_bonus", 0.03))
        best: dict[str, Any] | None = None
        best_score = -1e9
        best_similarity = 0.0
        for row in pool:
            similarity = max((jaccard(row, old) for old in selected), default=0.0)
            mmr = float(row["utility"]["binding_utility"]) + (bonus if str(row.get("candidate_id")) in frontier else 0.0) - lam * similarity
            key = (mmr, float(row.get("score") or 0.0), -len(str(row.get("source_path") or "")))
            if best is None or key > (best_score, float(best.get("score") or 0.0), -len(str(best.get("source_path") or ""))):
                best = row
                best_score = mmr
                best_similarity = similarity
        if best is None:
            raise RuntimeError("MMR selection pool unexpectedly empty")
        return best, round(best_score, 6), round(best_similarity, 6)

    def _select_unit_tests(self, pool: list[dict[str, Any]], cap: int, frontier: set[str]) -> list[dict[str, Any]]:
        selected: list[dict[str, Any]] = []
        used: set[str] = set()
        domains = self.config.get("unit_test_domains") or {}
        # Coverage pass: path intent dominates incidental symbol mentions.
        for domain, terms in domains.items():
            choices = [x for x in pool if str(x.get("candidate_id")) not in used and domain in x.get("domains", [])]
            if not choices:
                continue
            choices.sort(key=lambda x: (
                -path_domain_hits(x, terms),
                -all_domain_hits(x, terms),
                -(float(x["utility"]["binding_utility"]) + (float(self.config.get("pareto_bonus", 0.03)) if str(x.get("candidate_id")) in frontier else 0.0)),
                str(x.get("source_path") or ""),
            ))
            pick = choices[0]
            pick = dict(pick)
            pick["coverage_domain"] = domain
            pick["mmr_score"] = round(float(pick["utility"]["binding_utility"]) + (float(self.config.get("pareto_bonus", 0.03)) if str(pick.get("candidate_id")) in frontier else 0.0), 6)
            pick["max_similarity_to_selected"] = round(max((jaccard(pick, old) for old in selected), default=0.0), 6)
            selected.append(pick)
            used.add(str(pick.get("candidate_id")))
            if len(selected) >= cap:
                return selected
        while len(selected) < cap:
            remaining = [x for x in pool if str(x.get("candidate_id")) not in used]
            if not remaining:
                break
            pick, mmr, similarity = self._mmr_pick(remaining, selected, frontier)
            pick = dict(pick)
            pick["coverage_domain"] = "mmr_fill"
            pick["mmr_score"] = mmr
            pick["max_similarity_to_selected"] = similarity
            selected.append(pick)
            used.add(str(pick.get("candidate_id")))
        return selected

    def _select_generic(self, pool: list[dict[str, Any]], cap: int, frontier: set[str], globally_used_paths: set[str]) -> list[dict[str, Any]]:
        selected: list[dict[str, Any]] = []
        local_used: set[str] = set()
        while len(selected) < cap:
            remaining = [
                x for x in pool
                if str(x.get("candidate_id")) not in local_used
                and norm_path(str(x.get("source_path") or "")).casefold() not in globally_used_paths
            ]
            if not remaining:
                break
            pick, mmr, similarity = self._mmr_pick(remaining, selected, frontier)
            pick = dict(pick)
            pick["mmr_score"] = mmr
            pick["max_similarity_to_selected"] = similarity
            selected.append(pick)
            local_used.add(str(pick.get("candidate_id")))
            globally_used_paths.add(norm_path(str(pick.get("source_path") or "")).casefold())
        return selected

    def select(self, *, verify_hashes: bool = True, persist: bool = True) -> dict[str, Any]:
        discovery = self._load_discovery()
        rows, rejected, source_audit = self._prepare_rows(discovery, verify_hashes=verify_hashes)
        by_kind: dict[str, list[dict[str, Any]]] = {kind: [] for kind in KINDS}
        for row in rows:
            by_kind[str(row.get("kind"))].append(row)
        frontiers = {kind: pareto_frontier(pool) for kind, pool in by_kind.items()}

        selected_by_kind: dict[str, list[dict[str, Any]]] = {kind: [] for kind in KINDS}
        globally_used_paths: set[str] = set()

        # Specialized evidence gets path ownership before generic tool-result classification.
        for kind in ("math_physics_verifier", "gold_corpus", "execution", "tool_result"):
            cap = policy_dynamic_value('dyn_af82d041c35afb219b413825', int((self.config.get("selection_caps") or {}).get(kind, 0)))
            chosen = self._select_generic(by_kind[kind], cap, frontiers[kind], globally_used_paths)
            selected_by_kind[kind] = chosen

        unit_cap = policy_dynamic_value('dyn_f93cd69134060594e3e0c1a1', int((self.config.get("selection_caps") or {}).get("unit_test", 0)))
        unit_chosen = self._select_unit_tests(by_kind["unit_test"], unit_cap, frontiers["unit_test"])
        selected_by_kind["unit_test"] = unit_chosen

        flat: list[dict[str, Any]] = []
        for kind in KINDS:
            for index, row in enumerate(selected_by_kind[kind], 1):
                item = {
                    "selection_rank_within_kind": index,
                    "candidate_id": row.get("candidate_id"),
                    "source_path": row.get("source_path"),
                    "source_sha256": row.get("source_sha256"),
                    "source_hash_verified": bool(row.get("source_hash_verified")) if verify_hashes else False,
                    "kind": kind,
                    "selection_class": _selection_class(kind),
                    "recommended_r254_adapter": row.get("recommended_r254_adapter"),
                    "binding_strategy_from_discovery": row.get("binding_strategy"),
                    "discovery_score": row.get("score"),
                    "binding_utility": row["utility"]["binding_utility"],
                    "positive_evidence": row["utility"]["positive_evidence"],
                    "risk_penalty": row["utility"]["risk_penalty"],
                    "side_effect_risk": row["utility"]["side_effect_risk"],
                    "scope_authority": row["utility"]["scope_authority"],
                    "pareto_frontier": str(row.get("candidate_id")) in frontiers[kind],
                    "mmr_score": row.get("mmr_score"),
                    "max_similarity_to_selected": row.get("max_similarity_to_selected"),
                    "domains": row.get("domains") or [],
                    "coverage_domain": row.get("coverage_domain"),
                    "binding_active": False,
                    "source_mutation": False,
                    "student_training_started": False,
                }
                flat.append(item)

        kind_counts = {kind: len(selected_by_kind[kind]) for kind in KINDS}
        minimums = {kind: int((self.config.get("minimum_selection_counts") or {}).get(kind, 0)) for kind in KINDS}
        coverage_ok = all(kind_counts.get(kind, 0) >= minimums.get(kind, 0) for kind in KINDS)
        result = {
            "version": VERSION,
            "created_at": utcnow(),
            "status": "PASS" if coverage_ok else "INSUFFICIENT_COVERAGE",
            "local_only": True,
            "candidate_only": True,
            "read_only_selection": True,
            "binding_activation": False,
            "source_mutation": False,
            "student_training_started": False,
            "automatic_weight_training": False,
            "math_physics_primary_foundation": True,
            "discovery_version": discovery.get("version"),
            "discovery_sha256": sha_file(self.discovery_path),
            "discovery_project_fingerprint_sha256": discovery.get("project_fingerprint_sha256"),
            "discovery_candidate_count": discovery.get("candidate_count"),
            "discovery_precision_rejected_count": discovery.get("precision_rejected_count"),
            "eligible_pool_count": len(rows),
            "eligible_pool_kind_counts": {kind: len(by_kind[kind]) for kind in KINDS},
            "source_hash_audit_enabled": bool(verify_hashes),
            "source_hash_exclusions": rejected["source_drift_or_missing"],
            "eligibility_exclusions": rejected["not_eligible"],
            "selected_count": len(flat),
            "selected_kind_counts": kind_counts,
            "pareto_frontier_counts": {kind: len(frontiers[kind]) for kind in KINDS},
            "selection_caps": dict(self.config.get("selection_caps") or {}),
            "minimum_selection_counts": minimums,
            "coverage_ok": coverage_ok,
            "score_thresholds": dict(self.config.get("score_thresholds") or {}),
            "selection_algorithm": {
                "risk_adjusted_linear_utility": True,
                "pareto_frontier_bonus": True,
                "mmr_jaccard_redundancy_penalty": True,
                "unit_test_domain_coverage": True,
                "python_parse_required": True,
                "authoritative_scope_required": True,
                "source_hash_required": bool(verify_hashes),
                "app_py_first_wave": False,
                "devtools_non_test_first_wave": False,
            },
            "source_audit_exclusions": source_audit[:50],
            "selected": flat,
            "next": "AUDIT_SELECTION_THEN_PREPARE_R2_5_7_SHADOW_BINDINGS",
        }
        if persist:
            atomic_json(self.latest_path, result)
            atomic_json(self.plan_path, {
                "schema": "novelfinder.binding_plan_candidate.r256",
                "version": VERSION,
                "created_at": result["created_at"],
                "discovery_sha256": result["discovery_sha256"],
                "selected_count": result["selected_count"],
                "bindings": flat,
                "binding_activation": False,
                "source_mutation": False,
                "student_training_started": False,
            })
        return result

    def audit(self) -> dict[str, Any]:
        plan = load_json(self.plan_path, {})
        latest = load_json(self.latest_path, {})
        errors: list[dict[str, Any]] = []
        if not isinstance(plan, dict) or str(plan.get("version") or "") != VERSION:
            return {"version": VERSION, "status": "NO_SELECTION", "errors": ["binding_plan_candidate missing"], "binding_active_count": 0, "student_training_started": False}
        if not isinstance(latest, dict) or str(latest.get("status") or "") != "PASS":
            errors.append({"error": "selection_latest_missing_or_not_pass"})
        discovery = self._load_discovery()
        current_discovery_sha = sha_file(self.discovery_path)
        if str(plan.get("discovery_sha256") or "").casefold() != current_discovery_sha.casefold():
            errors.append({"error": "discovery_sha_drift", "current": current_discovery_sha, "expected": plan.get("discovery_sha256")})
        checked = 0
        for binding in plan.get("bindings") or []:
            if not isinstance(binding, dict):
                continue
            checked += 1
            p = safe_under(self.root, str(binding.get("source_path") or ""))
            if p is None or not p.is_file():
                errors.append({"candidate_id": binding.get("candidate_id"), "source_path": binding.get("source_path"), "error": "missing_or_escape"})
                continue
            current = sha_file(p)
            if current.casefold() != str(binding.get("source_sha256") or "").casefold():
                errors.append({"candidate_id": binding.get("candidate_id"), "source_path": binding.get("source_path"), "error": "source_hash_drift", "current_sha256": current, "expected_sha256": binding.get("source_sha256")})
            if bool(binding.get("binding_active")) or bool(binding.get("source_mutation")):
                errors.append({"candidate_id": binding.get("candidate_id"), "error": "unexpected_activation_or_mutation"})
        return {
            "version": VERSION,
            "status": "PASS" if not errors else "DRIFT_OR_INVALID",
            "checked_selected_bindings": checked,
            "selected_count": int(plan.get("selected_count") or 0),
            "binding_active_count": 0,
            "source_mutation_count": 0,
            "discovery_status": discovery.get("status"),
            "errors": errors,
            "student_training_started": False,
            "automatic_weight_training": False,
        }

    def status(self) -> dict[str, Any]:
        latest = load_json(self.latest_path, {})
        audit = self.audit() if self.plan_path.exists() else {"status": "NO_SELECTION", "checked_selected_bindings": 0, "errors": []}
        return {
            "version": VERSION,
            "enabled": True,
            "local_only": True,
            "candidate_only": True,
            "binding_activation": False,
            "source_mutation": False,
            "math_physics_primary_foundation": True,
            "selection_status": latest.get("status") if isinstance(latest, dict) else None,
            "selected_count": latest.get("selected_count", 0) if isinstance(latest, dict) else 0,
            "selected_kind_counts": latest.get("selected_kind_counts", {}) if isinstance(latest, dict) else {},
            "eligible_pool_count": latest.get("eligible_pool_count", 0) if isinstance(latest, dict) else 0,
            "audit": audit,
            "student_training_started": False,
            "automatic_weight_training": False,
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["select", "audit", "status"])
    parser.add_argument("--root", default=str(DEFAULT_ROOT))
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    service = EvidenceProducerBindingSelectionR256(args.root)
    if args.command == "select":
        payload = service.select(verify_hashes=True, persist=True)
        if args.summary:
            payload = {
                "version": payload.get("version"),
                "status": payload.get("status"),
                "discovery_candidate_count": payload.get("discovery_candidate_count"),
                "eligible_pool_count": payload.get("eligible_pool_count"),
                "eligible_pool_kind_counts": payload.get("eligible_pool_kind_counts"),
                "eligibility_exclusions": payload.get("eligibility_exclusions"),
                "source_hash_exclusions": payload.get("source_hash_exclusions"),
                "selected_count": payload.get("selected_count"),
                "selected_kind_counts": payload.get("selected_kind_counts"),
                "coverage_ok": payload.get("coverage_ok"),
                "selected": [
                    {
                        "kind": row.get("kind"),
                        "source_path": row.get("source_path"),
                        "binding_utility": row.get("binding_utility"),
                        "pareto_frontier": row.get("pareto_frontier"),
                        "selection_class": row.get("selection_class"),
                    }
                    for row in payload.get("selected") or []
                ],
                "binding_activation": False,
                "source_mutation": False,
                "student_training_started": False,
                "next": payload.get("next"),
            }
    elif args.command == "audit":
        payload = service.audit()
    else:
        payload = service.status()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if str(payload.get("status") or payload.get("audit", {}).get("status") or "PASS") in {"PASS", "NO_SELECTION"} else 4


if __name__ == "__main__":
    raise SystemExit(main())
