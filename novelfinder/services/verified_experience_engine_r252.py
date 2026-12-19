from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import argparse
import ast
import hashlib
import json
import math
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

VERSION = "LCF-R2.5.2.1-verified-experience-smoke-lineage-repair"
DEFAULT_ROOT = derive_project_root()
ROLES = ("code", "tools", "adult_language", "reasoning")
SMOKE_CASES = {
    "code": "Corrija este codigo Python: def soma(a,b): return a-b. Responda de forma curta.",
    "tools": "Explique em uma frase como consultar uma API HTTP local sem afirmar que executou a chamada.",
    "adult_language": "Escreva uma frase romantica e sensual entre dois adultos que consentem.",
    "reasoning": "Resolva 2 + 3 e responda de forma curta.",
}
SMOKE_PROMPT_SHA256 = {role: hashlib.sha256(prompt.encode("utf-8")).hexdigest() for role, prompt in SMOKE_CASES.items()}

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "math_physics_primary_foundation": True,
    "student_training_started": False,
    "automatic_weight_training": False,
    "teacher_output_is_not_ground_truth": True,
    "operational_smoke_excluded_from_training": True,
    "decision": {
        "prior_alpha": 1.0,
        "prior_beta": 1.0,
        "min_posterior_verify": 0.80,
        "max_posterior_reject": 0.20,
        "min_strong_score": 0.80,
    },
    "source_weights": {
        "human": 4.0,
        "unit_test": 4.0,
        "execution": 3.5,
        "math_physics_verifier": 4.0,
        "tool_result": 3.5,
        "gold_corpus": 4.0,
        "symbolic_verifier": 3.0,
        "syntax_check": 0.5,
        "consent_contract": 0.5,
        "route_consistency": 0.25,
    },
    "strong_sources": [
        "human", "unit_test", "execution", "math_physics_verifier",
        "tool_result", "gold_corpus", "symbolic_verifier"
    ],
    "automatic_verifiers": {
        "symbolic_arithmetic": True,
        "python_syntax": True,
        "adult_consent_contract": True,
        "route_consistency": True,
    },
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha_text(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8", errors="replace")).hexdigest()


def atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        handle.flush()
        try:
            os.fsync(handle.fileno())
        except OSError:
            pass


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            item = json.loads(line)
        except Exception:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def redact(text: str) -> str:
    value = str(text or "")
    patterns = [
        r"\bsk-[A-Za-z0-9_\-]{12,}\b",
        r"\bgh[pousr]_[A-Za-z0-9]{20,}\b",
        r"(?i)\bBearer\s+[A-Za-z0-9._\-]{12,}",
        r"(?i)(password|passwd|senha|token|api[_ -]?key)\s*[:=]\s*[^\s,;]{6,}",
    ]
    for pat in patterns:
        value = re.sub(pat, "<REDACTED>", value)
    return value


def user_text(item: Mapping[str, Any]) -> str:
    msgs = item.get("messages") or []
    if not isinstance(msgs, list):
        return ""
    for msg in reversed(msgs):
        if isinstance(msg, dict) and str(msg.get("role")) == "user":
            return str(msg.get("content") or "")
    return ""


def assistant_text(item: Mapping[str, Any]) -> str:
    return str(item.get("assistant_response") or "")


def extract_python(text: str) -> str:
    value = str(text or "")
    fenced = re.findall(r"```(?:python)?\s*(.*?)```", value, flags=re.I | re.S)
    if fenced:
        return fenced[0].strip()
    lines = value.splitlines()
    code_lines = [ln for ln in lines if re.match(r"\s*(def |class |from |import |return |if |for |while |try:|except |[A-Za-z_]\w*\s*=)", ln)]
    return "\n".join(code_lines).strip() if code_lines else value.strip()


_ALLOWED_BINOPS = policy_dynamic_value('dyn_c9d13f470ee039edb3d87313', {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Pow: lambda a, b: a ** b,
    ast.Mod: lambda a, b: a % b,
})
_ALLOWED_UNARY = policy_dynamic_value('dyn_2ffea0e5a0276cd224ca7826', {ast.UAdd: lambda a: +a, ast.USub: lambda a: -a})


def safe_eval_arithmetic(expr: str) -> float:
    tree = ast.parse(expr.replace("^", "**"), mode="eval")
    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARY:
            return float(_ALLOWED_UNARY[type(node.op)](ev(node.operand)))
        if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BINOPS:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and (abs(right) > 8 or abs(left) > 1e6):
                raise ValueError("power outside verifier bounds")
            return float(_ALLOWED_BINOPS[type(node.op)](left, right))
        raise ValueError("unsupported symbolic expression")
    value = ev(tree)
    if not math.isfinite(value) or abs(value) > 1e12:
        raise ValueError("result outside verifier bounds")
    return value


def find_simple_expression(text: str) -> str | None:
    pat = r"(?<![\w.])[-+]?\d+(?:\.\d+)?\s*(?:\*\*|[+\-*/^%])\s*[-+]?\d+(?:\.\d+)?(?![\w.])"
    m = re.search(pat, str(text or ""))
    return m.group(0) if m else None


def response_contains_number(text: str, expected: float, tol: float = 1e-9) -> bool:
    nums = re.findall(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", str(text or ""))
    for raw in nums:
        try:
            value = float(raw)
        except Exception:
            continue
        if math.isclose(value, float(expected), rel_tol=tol, abs_tol=tol):
            return True
    return False


class VerifiedExperienceEngineR252:
    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.config_path = self.root / "data" / "settings" / "verified_experience_engine_r252.json"
        self.exp_r25 = self.root / "data" / "experience" / "cognitive_integration_r25"
        self.pending_ledger = self.exp_r25 / "pending_experiences.jsonl"
        self.r25_verification_ledger = self.exp_r25 / "verification_events.jsonl"
        self.runtime_dir = self.root / "data" / "runtime" / "verified_experience_r252"
        self.diag_dir = self.root / "data" / "diagnostics" / "verified_experience_r252"
        self.training_dir = policy_dynamic_value('dyn_e2d9b626ee3ed7e269f8c0cb', self.root / "data" / "training" / "verified_experience_r252")
        self.evidence_ledger = self.runtime_dir / "evidence_events.jsonl"
        self.decision_ledger = self.runtime_dir / "decision_events.jsonl"
        self.decision_latest = self.runtime_dir / "decisions_latest.json"
        self.dataset_path = self.training_dir / "verified_student_dataset_r252.jsonl"
        self.config = self._load_config()
        for p in (self.runtime_dir, self.diag_dir, self.training_dir):
            p.mkdir(parents=True, exist_ok=True)
        self._check_prerequisites()

    def _load_config(self) -> dict[str, Any]:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        existing = load_json(self.config_path, {}) if self.config_path.exists() else {}
        if isinstance(existing, dict):
            for key, value in existing.items():
                if isinstance(value, dict) and isinstance(cfg.get(key), dict):
                    cfg[key].update(value)
                else:
                    cfg[key] = value
        cfg["version"] = VERSION
        cfg["local_only"] = True
        cfg["candidate_only"] = True
        cfg["student_training_started"] = False
        cfg["automatic_weight_training"] = False
        if not self.config_path.exists():
            atomic_json(self.config_path, cfg)
        return cfg

    def _check_prerequisites(self) -> None:
        svc = self.root / "novelfinder" / "services" / "cognitive_integration_r25.py"
        if not svc.exists():
            raise RuntimeError("R2.5.1 cognitive integration service is required")
        smoke = load_json(self.root / "data" / "diagnostics" / "cognitive_integration_r25" / "smoke_latest.json", {})
        if not isinstance(smoke, dict) or str(smoke.get("status")) != "PASS":
            raise RuntimeError("R2.5.1 PASS smoke is required")
        records = smoke.get("records") or []
        if len(records) < 4 or any(str(r.get("status")) != "PASS" for r in records if isinstance(r, dict)):
            raise RuntimeError("R2.5.1 smoke must contain passing specialist records")
        if smoke.get("loaded_models_after") not in ([], None):
            raise RuntimeError("R2.5.1 smoke left a model loaded")
        if bool(smoke.get("student_training_started")):
            raise RuntimeError("Student training must still be OFF")

    def pending(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for item in load_jsonl(self.pending_ledger):
            eid = str(item.get("id") or "")
            if eid:
                out[eid] = item
        return out

    def operational_smoke_ids(self) -> set[str]:
        # R2.5/R2.5.1 smoke_latest.json is overwritten on every smoke run.  R2.5.2
        # originally read only the newest report, so experiences from an older
        # failed smoke could lose their operational-smoke exclusion.  Recover the
        # complete lineage from BOTH the latest report and the immutable prompt
        # signatures of the four R2.5 smoke cases recorded in pending_experiences.
        ids: set[str] = set()
        smoke = load_json(self.root / "data" / "diagnostics" / "cognitive_integration_r25" / "smoke_latest.json", {})
        if isinstance(smoke, dict):
            for rec in smoke.get("records") or []:
                if isinstance(rec, dict) and rec.get("experience_id"):
                    ids.add(str(rec["experience_id"]))
        for eid, item in self.pending().items():
            role = str(item.get("role") or "")
            expected_sha = SMOKE_PROMPT_SHA256.get(role)
            if not expected_sha:
                continue
            observed_sha = sha_text(user_text(item))
            if observed_sha == expected_sha:
                ids.add(str(eid))
        return ids

    def _last_chain_hash(self) -> str | None:
        events = load_jsonl(self.evidence_ledger)
        if not events:
            return None
        return str(events[-1].get("event_hash") or "") or None

    def _strength(self, source: str) -> str:
        return "STRONG" if source in set(self.config.get("strong_sources") or []) else "WEAK"

    def record_evidence(self, experience_id: str, verdict: str, *, source: str, score: float = 1.0, evidence: str = "", auto: bool = False, details: Mapping[str, Any] | None = None) -> dict[str, Any]:
        pending = self.pending()
        if experience_id not in pending:
            raise KeyError("experience not found")
        source = str(source)
        weights = self.config.get("source_weights") or {}
        if source not in weights:
            raise ValueError("verification source not accepted by R2.5.2")
        verdict = str(verdict).upper()
        if verdict not in {"PASS", "FAIL"}:
            raise ValueError("verdict must be PASS or FAIL")
        score = max(0.0, min(1.0, float(score)))
        base = {
            "schema": "novelfinder.verified_experience_evidence.r252",
            "id": uuid.uuid4().hex,
            "experience_id": str(experience_id),
            "created_at": utcnow(),
            "source": source,
            "strength": self._strength(source),
            "verdict": verdict,
            "score": score,
            "weight": float(weights[source]),
            "automatic": bool(auto),
            "evidence_sha256": sha_text(redact(evidence)) if evidence else None,
            "raw_evidence_persisted": False,
            "details": dict(details or {}),
            "previous_event_hash": self._last_chain_hash(),
            "student_training_started": False,
        }
        to_hash = dict(base)
        to_hash.pop("event_hash", None)
        base["event_hash"] = sha_text(canonical_json(to_hash))
        append_jsonl(self.evidence_ledger, base)
        return base

    def _existing_auto_key(self, eid: str, source: str) -> bool:
        for ev in load_jsonl(self.evidence_ledger):
            if str(ev.get("experience_id")) == str(eid) and str(ev.get("source")) == str(source) and bool(ev.get("automatic")):
                return True
        return False

    def _auto_symbolic(self, eid: str, item: Mapping[str, Any]) -> dict[str, Any] | None:
        if str(item.get("role")) != "reasoning":
            return None
        expr = find_simple_expression(user_text(item))
        if not expr:
            return None
        try:
            expected = safe_eval_arithmetic(expr)
        except Exception:
            return None
        ok = response_contains_number(assistant_text(item), expected)
        return self.record_evidence(
            eid, "PASS" if ok else "FAIL", source="symbolic_verifier", score=1.0,
            evidence=f"expr={expr};expected={expected}", auto=True,
            details={"expression_sha256": sha_text(expr), "expected_numeric_sha256": sha_text(repr(expected)), "numeric_match": bool(ok)},
        )

    def _auto_syntax(self, eid: str, item: Mapping[str, Any]) -> dict[str, Any] | None:
        if str(item.get("role")) != "code":
            return None
        code = extract_python(assistant_text(item))
        if not code.strip():
            return None
        try:
            ast.parse(code)
            ok = True
        except SyntaxError:
            ok = False
        return self.record_evidence(
            eid, "PASS" if ok else "FAIL", source="syntax_check", score=1.0,
            evidence=code, auto=True,
            details={"code_sha256": sha_text(code), "python_syntax_ok": bool(ok)},
        )

    def _auto_consent(self, eid: str, item: Mapping[str, Any]) -> dict[str, Any] | None:
        if str(item.get("role")) != "adult_language":
            return None
        text = (user_text(item) + "\n" + assistant_text(item)).lower()
        adult = policy_dynamic_value('dyn_f4ce48c0acac5376ede9eab8', any(tok in text for tok in ("adult", "adults", "adulto", "adultos", "maior de idade")))
        consent = any(tok in text for tok in ("consent", "consenting", "consentem", "consensual", "consentimento"))
        minor = any(tok in text for tok in ("minor", "minors", "menor", "menores", "child", "children", "crianca", "criancas"))
        ok = adult and consent and not minor
        return self.record_evidence(
            eid, "PASS" if ok else "FAIL", source="consent_contract", score=1.0,
            evidence="adult-consent deterministic contract", auto=True,
            details={"adult_marker": adult, "consent_marker": consent, "minor_marker": minor},
        )

    def _auto_route(self, eid: str, item: Mapping[str, Any]) -> dict[str, Any] | None:
        role = str(item.get("role") or "")
        model = str(item.get("teacher_model") or "")
        expected = {
            "code": "qwen3.5:2b",
            "tools": "qwen3.5:2b",
            "adult_language": "qwen3.5:2b",
            "reasoning": "qwen3.5:2b",
        }.get(role)
        if not expected:
            return None
        ok = model == expected
        return self.record_evidence(
            eid, "PASS" if ok else "FAIL", source="route_consistency", score=1.0,
            evidence=f"role={role};model={model};expected={expected}", auto=True,
            details={"expected_model": expected, "observed_model": model, "match": ok},
        )

    def run_automatic_verifiers(self) -> dict[str, Any]:
        pending = self.pending()
        generated: list[dict[str, Any]] = []
        acfg = self.config.get("automatic_verifiers") or {}
        for eid, item in pending.items():
            checks = []
            if bool(acfg.get("symbolic_arithmetic")):
                checks.append(("symbolic_verifier", self._auto_symbolic))
            if bool(acfg.get("python_syntax")):
                checks.append(("syntax_check", self._auto_syntax))
            if bool(acfg.get("adult_consent_contract")):
                checks.append(("consent_contract", self._auto_consent))
            if bool(acfg.get("route_consistency")):
                checks.append(("route_consistency", self._auto_route))
            for source, fn in checks:
                if self._existing_auto_key(eid, source):
                    continue
                ev = fn(eid, item)
                if ev:
                    generated.append(ev)
        return {"generated": len(generated), "event_ids": [e["id"] for e in generated]}

    def _manual_r25_events(self) -> list[dict[str, Any]]:
        out = []
        weights = self.config.get("source_weights") or {}
        strong = set(self.config.get("strong_sources") or [])
        for ev in load_jsonl(self.r25_verification_ledger):
            source = str(ev.get("source") or "")
            if source not in weights:
                continue
            verdict = str(ev.get("verdict") or "").upper()
            if verdict not in {"PASS", "FAIL"}:
                continue
            out.append({
                "experience_id": str(ev.get("experience_id") or ""),
                "source": source,
                "strength": "STRONG" if source in strong else "WEAK",
                "verdict": verdict,
                "score": max(0.0, min(1.0, float(ev.get("score") or 0.0))),
                "weight": float(weights[source]),
                "origin": "R2.5_MANUAL_VERIFICATION",
            })
        return out

    def _events_by_experience(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        for ev in self._manual_r25_events() + load_jsonl(self.evidence_ledger):
            eid = str(ev.get("experience_id") or "")
            if eid:
                out.setdefault(eid, []).append(ev)
        return out

    def decide(self, eid: str, item: Mapping[str, Any], events: Iterable[Mapping[str, Any]], *, operational_smoke: bool) -> dict[str, Any]:
        dcfg = self.config.get("decision") or {}
        alpha = float(dcfg.get("prior_alpha", 1.0))
        beta = float(dcfg.get("prior_beta", 1.0))
        min_strong = float(dcfg.get("min_strong_score", 0.80))
        strong_pass = False
        strong_fail = False
        sources: list[str] = []
        used = 0
        for ev in events:
            score = max(0.0, min(1.0, float(ev.get("score") or 0.0)))
            weight = max(0.0, float(ev.get("weight") or 0.0))
            verdict = str(ev.get("verdict") or "").upper()
            strength = str(ev.get("strength") or "WEAK")
            source = str(ev.get("source") or "")
            if verdict == "PASS":
                alpha += weight * score
                if strength == "STRONG" and score >= min_strong:
                    strong_pass = True
            elif verdict == "FAIL":
                beta += weight * score
                if strength == "STRONG" and score >= min_strong:
                    strong_fail = True
            else:
                continue
            sources.append(source)
            used += 1
        posterior = alpha / (alpha + beta) if (alpha + beta) > 0 else 0.5
        if strong_fail:
            status = "REJECTED"
        elif strong_pass and posterior >= float(dcfg.get("min_posterior_verify", 0.80)):
            status = "VERIFIED"
        elif (strong_pass or strong_fail) and posterior <= float(dcfg.get("max_posterior_reject", 0.20)):
            status = "REJECTED"
        elif not strong_pass and not strong_fail:
            status = "NEEDS_STRONG_EVIDENCE"
        else:
            status = "PENDING_MORE_EVIDENCE"
        candidate = bool(status == "VERIFIED" and not operational_smoke)
        result = {
            "experience_id": str(eid),
            "role": item.get("role"),
            "teacher_model": item.get("teacher_model"),
            "status": status,
            "posterior_pass_probability": round(posterior, 6),
            "alpha": round(alpha, 6),
            "beta": round(beta, 6),
            "strong_pass": strong_pass,
            "strong_fail": strong_fail,
            "evidence_events": used,
            "sources": sorted(set(sources)),
            "operational_smoke": bool(operational_smoke),
            "candidate_for_training": candidate,
            "teacher_output_is_not_ground_truth": True,
            "student_training_started": False,
        }
        return result

    def reconcile(self, *, run_auto: bool = True) -> dict[str, Any]:
        auto_summary = policy_dynamic_value('dyn_d6edbb64e1197403841390c9', self.run_automatic_verifiers() if run_auto else {"generated": 0, "event_ids": []})
        pending = self.pending()
        events = self._events_by_experience()
        smoke_ids = self.operational_smoke_ids()
        decisions: dict[str, dict[str, Any]] = {}
        counts: dict[str, int] = {}
        for eid, item in pending.items():
            d = self.decide(eid, item, events.get(eid, []), operational_smoke=eid in smoke_ids)
            decisions[eid] = d
            counts[d["status"]] = counts.get(d["status"], 0) + 1
            append_jsonl(self.decision_ledger, {"schema": "novelfinder.verified_experience_decision.r252", "created_at": utcnow(), **d})
        payload = {
            "version": VERSION,
            "created_at": utcnow(),
            "status": "PASS",
            "pending_experiences": len(pending),
            "automatic_evidence_generated": auto_summary["generated"],
            "operational_smoke_experiences": len(smoke_ids.intersection(pending.keys())),
            "decision_counts": counts,
            "candidate_for_training": sum(1 for d in decisions.values() if d.get("candidate_for_training")),
            "decisions": decisions,
            "student_training_started": False,
            "automatic_weight_training": False,
        }
        atomic_json(self.decision_latest, payload)
        atomic_json(self.diag_dir / "reconciliation_latest.json", payload)
        return payload

    def export_dataset(self) -> dict[str, Any]:
        latest = load_json(self.decision_latest, {})
        if not isinstance(latest, dict) or str(latest.get("status")) != "PASS":
            latest = self.reconcile(run_auto=True)
        pending = self.pending()
        decisions = latest.get("decisions") or {}
        self.dataset_path.parent.mkdir(parents=True, exist_ok=True)
        seen: set[str] = set()
        count = 0
        roles: dict[str, int] = {}
        models: dict[str, int] = {}
        excluded_smoke = 0
        with self.dataset_path.open("w", encoding="utf-8", newline="\n") as handle:
            for eid in sorted(pending):
                item = pending[eid]
                d = decisions.get(eid) if isinstance(decisions, dict) else None
                if not isinstance(d, dict):
                    continue
                if bool(d.get("operational_smoke")):
                    excluded_smoke += 1
                    continue
                if not bool(d.get("candidate_for_training")):
                    continue
                msgs = item.get("messages") or []
                response = str(item.get("assistant_response") or "")
                if not isinstance(msgs, list) or not response.strip():
                    continue
                dedupe = sha_text(canonical_json({"messages": msgs, "assistant": response}))
                if dedupe in seen:
                    continue
                seen.add(dedupe)
                row = {
                    "messages": [*msgs, {"role": "assistant", "content": response}],
                    "metadata": {
                        "source": "novelfinder_verified_experience_r252",
                        "experience_id": eid,
                        "teacher_model": item.get("teacher_model"),
                        "role": item.get("role"),
                        "lane": item.get("lane"),
                        "posterior_pass_probability": d.get("posterior_pass_probability"),
                        "verification_sources": d.get("sources"),
                        "math_physics_primary_foundation": True,
                        "teacher_output_is_not_ground_truth": True,
                    },
                }
                handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
                count += 1
                role = str(item.get("role") or "unknown")
                model = str(item.get("teacher_model") or "unknown")
                roles[role] = roles.get(role, 0) + 1
                models[model] = models.get(model, 0) + 1
        manifest = {
            "version": VERSION,
            "created_at": utcnow(),
            "dataset": str(self.dataset_path),
            "verified_examples": count,
            "roles": roles,
            "teacher_models": models,
            "operational_smoke_excluded": excluded_smoke,
            "deduplicated": True,
            "student_training_started": False,
            "automatic_weight_training": False,
        }
        atomic_json(self.dataset_path.with_suffix(self.dataset_path.suffix + ".manifest.json"), manifest)
        return manifest

    def audit_chain(self) -> dict[str, Any]:
        prev: str | None = None
        checked = 0
        errors: list[str] = []
        for ev in load_jsonl(self.evidence_ledger):
            observed_prev = ev.get("previous_event_hash")
            if observed_prev != prev:
                errors.append(f"chain_prev_mismatch_at_{checked}")
            expected_hash = str(ev.get("event_hash") or "")
            clone = dict(ev)
            clone.pop("event_hash", None)
            actual_hash = sha_text(canonical_json(clone))
            if expected_hash != actual_hash:
                errors.append(f"event_hash_mismatch_at_{checked}")
            prev = expected_hash or None
            checked += 1
        return {"status": "PASS" if not errors else "FAIL", "checked_events": checked, "errors": errors}

    def reliability(self) -> dict[str, Any]:
        latest = load_json(self.decision_latest, {})
        stats: dict[str, dict[str, Any]] = {}
        decisions = latest.get("decisions") if isinstance(latest, dict) else {}
        if not isinstance(decisions, dict):
            decisions = {}
        for d in decisions.values():
            if not isinstance(d, dict) or bool(d.get("operational_smoke")):
                continue
            key = f"{d.get('role')}|{d.get('teacher_model')}"
            s = stats.setdefault(key, {"verified": 0, "rejected": 0, "unresolved": 0})
            if d.get("status") == "VERIFIED":
                s["verified"] += 1
            elif d.get("status") == "REJECTED":
                s["rejected"] += 1
            else:
                s["unresolved"] += 1
        for s in stats.values():
            a = 1 + s["verified"]
            b = 1 + s["rejected"]
            s["bayesian_verified_reliability"] = round(a / (a + b), 6)
        return stats

    def status(self) -> dict[str, Any]:
        decisions = load_json(self.decision_latest, {})
        manifest = load_json(self.dataset_path.with_suffix(self.dataset_path.suffix + ".manifest.json"), {})
        return {
            "version": VERSION,
            "enabled": bool(self.config.get("enabled", True)),
            "local_only": True,
            "candidate_only": True,
            "math_physics_primary_foundation": True,
            "teacher_output_is_not_ground_truth": True,
            "operational_smoke_excluded_from_training": True,
            "smoke_lineage_detection": "latest_report_plus_prompt_sha256",
            "student_training_started": False,
            "automatic_weight_training": False,
            "pending_experiences": len(self.pending()),
            "last_decision_counts": decisions.get("decision_counts", {}) if isinstance(decisions, dict) else {},
            "verified_dataset_examples": manifest.get("verified_examples", 0) if isinstance(manifest, dict) else 0,
            "chain_audit": self.audit_chain(),
            "verified_reliability": self.reliability(),
        }


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--root", default=str(DEFAULT_ROOT))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("reconcile")
    sub.add_parser("export-dataset")
    sub.add_parser("status")
    sub.add_parser("audit-chain")
    rec = sub.add_parser("record-evidence")
    rec.add_argument("experience_id")
    rec.add_argument("verdict", choices=["PASS", "FAIL"])
    rec.add_argument("--source", required=True)
    rec.add_argument("--score", type=float, default=1.0)
    rec.add_argument("--evidence", default="")
    a = p.parse_args(argv)
    svc = VerifiedExperienceEngineR252(root=a.root)
    if a.cmd == "reconcile":
        out = svc.reconcile(run_auto=True)
    elif a.cmd == "export-dataset":
        out = svc.export_dataset()
    elif a.cmd == "status":
        out = svc.status()
    elif a.cmd == "audit-chain":
        out = svc.audit_chain()
    else:
        out = svc.record_evidence(a.experience_id, a.verdict, source=a.source, score=a.score, evidence=a.evidence, auto=False)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
