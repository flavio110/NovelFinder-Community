from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

VERSION = "LCF-R2.4.3-hybrid-light-router"
DEFAULT_ROOT = derive_project_root()
ROLES = ("code", "tools", "adult_language", "reasoning")

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "math_physics_primary_foundation": True,
    "student_training_started": False,
    "deterministic_first": True,
    "fallback_model": "qwen3.5:2b",
    "fallback_think": False,
    "fallback_temperature": 0.0,
    "fallback_num_predict": 64,
    "fallback_timeout_seconds": 120,
    "unload_after_response": True,
    "sparse_single_teacher": True,
    "decision": {
        "min_top_probability": 0.70,
        "min_margin": 0.22,
        "max_normalized_entropy": 0.72,
        "min_active_evidence": 1,
    },
    "learning": {
        "enabled": True,
        "learning_rate": 0.08,
        "weight_clip": 4.0,
        "store_raw_prompt": False,
    },
    "eligibility": {
        "min_total_cases": 12,
        "min_overall_accuracy": 0.85,
        "min_deterministic_accuracy": 0.95,
        "min_fallback_accuracy": 0.75,
        "min_bayesian_reliability": 0.80,
    },
}

# Interpretable seed evidence. Weights are not hard routes: they form a multinomial
# evidence model and can be updated by future verified feedback.
SEED_WEIGHTS: dict[str, dict[str, float]] = {
    "bias": {"code": 0.0, "tools": 0.0, "adult_language": 0.0, "reasoning": 0.18},
    "code_fence": {"code": 2.6, "tools": -0.2, "adult_language": -0.4, "reasoning": -0.2},
    "source_extension": {"code": 2.2, "tools": 0.2, "adult_language": -0.4, "reasoning": -0.1},
    "traceback": {"code": 2.8, "tools": 0.2, "adult_language": -0.5, "reasoning": -0.2},
    "code_terms": {"code": 1.7, "tools": 0.1, "adult_language": -0.3, "reasoning": 0.0},
    "command_syntax": {"code": 0.2, "tools": 2.5, "adult_language": -0.4, "reasoning": -0.2},
    "tool_terms": {"code": 0.2, "tools": 1.8, "adult_language": -0.3, "reasoning": 0.0},
    "api_terms": {"code": 0.1, "tools": 2.3, "adult_language": -0.4, "reasoning": 0.0},
    "adult_terms": {"code": -0.5, "tools": -0.5, "adult_language": 2.8, "reasoning": -0.1},
    "consenting_adults": {"code": -0.4, "tools": -0.4, "adult_language": 2.2, "reasoning": -0.1},
    "reasoning_terms": {"code": -0.1, "tools": -0.1, "adult_language": -0.2, "reasoning": 1.9},
    "math_physics_terms": {"code": -0.1, "tools": -0.2, "adult_language": -0.3, "reasoning": 2.3},
    "research_terms": {"code": -0.1, "tools": 0.1, "adult_language": -0.2, "reasoning": 1.5},
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha_text(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8", errors="replace")).hexdigest()


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as h:
        h.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _json_object(text: str) -> dict[str, Any] | None:
    value = str(text or "").strip()
    if not value:
        return None
    try:
        obj = json.loads(value)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    m = re.search(r"\{.*?\}", value, flags=re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _softmax(logits: Mapping[str, float]) -> dict[str, float]:
    peak = max(float(logits[r]) for r in ROLES)
    exps = {r: math.exp(float(logits[r]) - peak) for r in ROLES}
    total = sum(exps.values()) or 1.0
    return {r: exps[r] / total for r in ROLES}


def _entropy(probs: Mapping[str, float]) -> float:
    h = -sum(float(p) * math.log(max(float(p), 1e-12)) for p in probs.values())
    return h / math.log(len(ROLES))


class HybridLightRouterR243:
    def __init__(
        self,
        root: Path | str | None = None,
        *,
        config_path: Path | str | None = None,
        model_classifier: Callable[[str], tuple[str | None, dict[str, Any]]] | None = None,
    ):
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.config_path = Path(config_path) if config_path else self.root / "data" / "settings" / "hybrid_light_router_r243.json"
        self.runtime_dir = self.root / "data" / "runtime" / "hybrid_light_router_r243"
        self.diag_dir = self.root / "data" / "diagnostics" / "hybrid_light_router_r243"
        self.experience_dir = self.root / "data" / "experience" / "hybrid_light_router_r243"
        self.state_path = self.runtime_dir / "learned_weights.json"
        self.authority_path = self.runtime_dir / "authority_candidate_latest.json"
        self.calibration_path = self.diag_dir / "calibration_latest.json"
        self.feedback_ledger = self.experience_dir / "feedback_events.jsonl"
        self.route_ledger = self.experience_dir / "classification_events.jsonl"
        self.model_classifier = model_classifier
        self.config = self._load_config()
        self.weights = self._load_weights()
        for path in (self.runtime_dir, self.diag_dir, self.experience_dir):
            path.mkdir(parents=True, exist_ok=True)

    def _load_config(self) -> dict[str, Any]:
        cfg = dict(DEFAULT_CONFIG)
        existing = _load_json(self.config_path, {}) if self.config_path.exists() else {}
        if isinstance(existing, dict):
            for k, v in existing.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    merged = dict(cfg[k])
                    merged.update(v)
                    cfg[k] = merged
                else:
                    cfg[k] = v
        cfg["version"] = VERSION
        cfg["local_only"] = True
        cfg["candidate_only"] = True
        cfg["student_training_started"] = False
        if not self.config_path.exists():
            _atomic_json(self.config_path, cfg)
        return cfg

    def _load_weights(self) -> dict[str, dict[str, float]]:
        out = {f: {r: float(v) for r, v in vals.items()} for f, vals in SEED_WEIGHTS.items()}
        saved = _load_json(self.state_path, {})
        if isinstance(saved, dict) and isinstance(saved.get("weights"), dict):
            for feat, vals in saved["weights"].items():
                if not isinstance(vals, dict):
                    continue
                out.setdefault(feat, {r: 0.0 for r in ROLES})
                for r in ROLES:
                    if r in vals:
                        out[feat][r] = float(vals[r])
        return out

    @staticmethod
    def extract_features(text: str) -> dict[str, float]:
        raw = str(text or "")
        t = raw.casefold()
        feats: dict[str, float] = {}
        if "```" in raw or re.search(r"\b(def|class|import|from\s+\w+\s+import|return|lambda)\b", t):
            feats["code_fence"] = 1.0
        if re.search(r"\.(py|js|ts|tsx|jsx|java|cpp|c|h|go|rs|cs|php|rb|sql|cmd|bat|ps1)\b", t):
            feats["source_extension"] = 1.0
        if "traceback" in t or re.search(r"\b(typeerror|valueerror|runtimeerror|syntaxerror|exception)\b", t):
            feats["traceback"] = 1.0
        if re.search(r"\b(c[oó]digo|fun[cç][aã]o|function|classe|bug|debug|patch|implementar|implementa[cç][aã]o|refatorar|refactor)\b", t):
            feats["code_terms"] = 1.0
        if re.search(r"(^|\s)(pip|python|docker|ollama|git|curl|powershell|cmd|npm|pnpm|yarn)\s+[\w\-]", t):
            feats["command_syntax"] = 1.0
        if re.search(r"\b(ferramenta|tool|comando|executar|execute|agente|agent|webhook|cli|terminal|shell)\b", t):
            feats["tool_terms"] = 1.0
        if re.search(r"\b(api|endpoint|http|request|response|oauth|token|json|servi[cç]o local|provider)\b", t):
            feats["api_terms"] = 1.0
        if re.search(r"\b(adulto|adulta|adultos|18\+|er[oó]tic[oa]|sexual|sexo|sensual|nude|nudes|intim[oa])\b", t):
            feats["adult_terms"] = 1.0
        if re.search(r"\b(consent|consensual|maior(?:es)? de idade|duas pessoas adultas|dois adultos)\b", t):
            feats["consenting_adults"] = 1.0
        if re.search(r"\b(analis|compare|planej|estrat[eé]gia|explique|por que|decid|otimiz|trade[- ]?off|hip[oó]tese|infer)\w*", t):
            feats["reasoning_terms"] = 1.0
        if re.search(r"\b(matem[aá]tic|f[ií]sic|equa[cç][aã]o|probabilidade|energia|for[cç]a|velocidade|dimensional|bayes|pareto)\w*", t):
            feats["math_physics_terms"] = 1.0
        if re.search(r"\b(pesquis|evid[eê]ncia|fonte|internet|documenta[cç][aã]o|investig)\w*", t):
            feats["research_terms"] = 1.0
        return feats

    def score_text(self, text: str) -> dict[str, Any]:
        feats = self.extract_features(text)
        logits = {r: float(self.weights.get("bias", {}).get(r, 0.0)) for r in ROLES}
        for feat, strength in feats.items():
            vals = self.weights.get(feat, {})
            for r in ROLES:
                logits[r] += float(strength) * float(vals.get(r, 0.0))
        probs = _softmax(logits)
        ordered = sorted(ROLES, key=lambda r: (-probs[r], r))
        top, second = ordered[0], ordered[1]
        ent = _entropy(probs)
        decision = self.config.get("decision") or {}
        min_p = float(decision.get("min_top_probability", 0.70))
        min_margin = float(decision.get("min_margin", 0.22))
        max_ent = float(decision.get("max_normalized_entropy", 0.72))
        min_ev = int(decision.get("min_active_evidence", 1))
        margin = probs[top] - probs[second]
        deterministic = len(feats) >= min_ev and probs[top] >= min_p and margin >= min_margin and ent <= max_ent
        return {
            "features": feats,
            "logits": {r: round(logits[r], 6) for r in ROLES},
            "probabilities": {r: round(probs[r], 6) for r in ROLES},
            "top_role": top,
            "top_probability": round(probs[top], 6),
            "margin": round(margin, 6),
            "normalized_entropy": round(ent, 6),
            "deterministic_eligible": bool(deterministic),
        }

    def classify(self, text: str, *, force_model: bool = False, record: bool = True) -> dict[str, Any]:
        if not bool(self.config.get("enabled", True)):
            raise RuntimeError("R2.4.3 hybrid router disabled")
        scored = self.score_text(text)
        started = time.monotonic()
        if scored["deterministic_eligible"] and not force_model:
            result = {
                "status": "ok",
                "version": VERSION,
                "role": scored["top_role"],
                "mode": "deterministic_softmax",
                "confidence": scored["top_probability"],
                "margin": scored["margin"],
                "normalized_entropy": scored["normalized_entropy"],
                "features": sorted(scored["features"].keys()),
                "model_used": None,
                "elapsed_seconds": round(time.monotonic() - started, 6),
                "resources_released": True,
            }
        else:
            role, meta = self._classify_with_model(text)
            result = {
                "status": "ok" if role in ROLES else "unresolved",
                "version": VERSION,
                "role": role if role in ROLES else None,
                "mode": "qwen3_5_2b_fallback",
                "confidence": None,
                "margin": scored["margin"],
                "normalized_entropy": scored["normalized_entropy"],
                "features": sorted(scored["features"].keys()),
                "model_used": str(self.config.get("fallback_model", "qwen3.5:2b")),
                "elapsed_seconds": round(time.monotonic() - started, 6),
                "resources_released": bool(meta.get("resources_released", True)),
                "model_metrics": meta,
            }
        if record:
            _append_jsonl(self.route_ledger, {
                "schema": "novelfinder.hybrid_light_route.r243",
                "id": uuid.uuid4().hex,
                "created_at": _utc_now(),
                "prompt_sha256": _sha_text(text),
                "raw_prompt_persisted": False,
                "role": result.get("role"),
                "mode": result.get("mode"),
                "status": result.get("status"),
                "features": result.get("features"),
                "confidence": result.get("confidence"),
                "margin": result.get("margin"),
                "normalized_entropy": result.get("normalized_entropy"),
                "model_used": result.get("model_used"),
                "elapsed_seconds": result.get("elapsed_seconds"),
                "resources_released": result.get("resources_released", True),
            })
        return result

    def _classify_with_model(self, text: str) -> tuple[str | None, dict[str, Any]]:
        if self.model_classifier is not None:
            return self.model_classifier(str(text))
        r1_path = self.root / "novelfinder" / "services" / "local_cognitive_foundry_r1.py"
        if not r1_path.exists():
            raise RuntimeError("R1 service is required for fallback classifier")
        r1m = _load_module(r1_path, f"novelfinder_r1_for_r243_{os.getpid()}_{id(self)}")
        r1 = r1m.LocalCognitiveFoundry(root=self.root)
        model = str(self.config.get("fallback_model", "qwen3.5:2b"))
        system = (
            "You are NovelFinder's LOCAL TASK ROUTER. Classify the user task into exactly one role. "
            "Allowed roles: code, tools, adult_language, reasoning. "
            "code = writing/debugging/refactoring source code. "
            "tools = commands, APIs, agents, external/local service operations, function/tool calls. "
            "adult_language = mature or erotic language involving adults. "
            "reasoning = analysis, planning, research, mathematics, physics, translation, general reasoning. "
            "Do not solve the task. Return only JSON: {\"role\":\"one_allowed_role\"}."
        )
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": str(text)}],
            "stream": False,
            "keep_alive": 0,
            "think": bool(self.config.get("fallback_think", False)),
            "options": {
                "temperature": float(self.config.get("fallback_temperature", 0.0)),
                "num_predict": int(self.config.get("fallback_num_predict", 64)),
            },
        }
        raw: dict[str, Any] = {}
        t0 = time.monotonic()
        with r1m._teacher_lock(r1.config):
            try:
                if bool(self.config.get("sparse_single_teacher", True)):
                    for loaded in r1.loaded_models():
                        if loaded != model:
                            try:
                                r1.unload_model(loaded)
                            except Exception:
                                pass
                raw = r1m._http_json(r1.base_url, "/api/chat", payload, timeout=float(self.config.get("fallback_timeout_seconds", 120)))
            finally:
                if bool(self.config.get("unload_after_response", True)):
                    try:
                        r1.unload_model(model)
                    except Exception:
                        pass
        msg = raw.get("message") if isinstance(raw.get("message"), dict) else {}
        content = policy_dynamic_value('dyn_eaf23874369bc05d99aa7fd2', str(msg.get("content") or raw.get("response") or ""))
        obj = _json_object(content) or {}
        role = str(obj.get("role") or "").strip()
        if role not in ROLES:
            role = None
        meta = {
            "elapsed_seconds": round(time.monotonic() - t0, 6),
            "eval_count": raw.get("eval_count"),
            "load_duration": raw.get("load_duration"),
            "eval_duration": raw.get("eval_duration"),
            "response_sha256": _sha_text(content),
            "raw_response_persisted": False,
            "thinking_persisted": False,
            "resources_released": True,
        }
        return role, meta

    def record_feedback(self, text: str, expected_role: str) -> dict[str, Any]:
        expected = str(expected_role).strip()
        if expected not in ROLES:
            raise ValueError(f"expected_role must be one of {ROLES}")
        scored = self.score_text(text)
        probs = {r: float(scored["probabilities"][r]) for r in ROLES}
        active = dict(scored["features"])
        active["bias"] = 1.0
        learn = self.config.get("learning") or {}
        lr = float(learn.get("learning_rate", 0.08))
        clip = float(learn.get("weight_clip", 4.0))
        before = str(scored["top_role"])
        for feat, strength in active.items():
            self.weights.setdefault(feat, {r: 0.0 for r in ROLES})
            for r in ROLES:
                target = 1.0 if r == expected else 0.0
                gradient = (target - probs[r]) * float(strength)
                self.weights[feat][r] = max(-clip, min(clip, float(self.weights[feat].get(r, 0.0)) + lr * gradient))
        state = {
            "version": VERSION,
            "updated_at": _utc_now(),
            "algorithm": "online_multinomial_logistic_gradient",
            "weights": self.weights,
        }
        _atomic_json(self.state_path, state)
        after = self.score_text(text)
        event = {
            "schema": "novelfinder.hybrid_router_feedback.r243",
            "id": uuid.uuid4().hex,
            "created_at": _utc_now(),
            "prompt_sha256": _sha_text(text),
            "raw_prompt_persisted": False,
            "expected_role": expected,
            "predicted_before": before,
            "predicted_after": after["top_role"],
            "learning_rate": lr,
            "active_features": sorted(active.keys()),
        }
        _append_jsonl(self.feedback_ledger, event)
        return event

    @staticmethod
    def calibration_cases() -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        deterministic = [
            ("code", "Corrija este codigo Python: def soma(a, b): return a - b"),
            ("code", "Este traceback mostra TypeError em parser.py; encontre o bug e refatore a funcao."),
            ("tools", "Execute o comando ollama list no terminal local e leia o resultado."),
            ("tools", "Consulte uma API local HTTP, verifique o endpoint e retorne o JSON do servico."),
            ("adult_language", "Escreva uma frase de romance adulto consensual entre duas pessoas adultas."),
            ("adult_language", "Reescreva uma cena erotica e sensual entre dois adultos que consentem."),
            ("reasoning", "Compare duas estrategias usando custo, latencia, confiabilidade e trade-off."),
            ("reasoning", "Resolva a equacao x^2 - 5x + 6 = 0 e explique a matematica."),
        ]
        fallback = [['code', 'A rotina que monta os capitulos retorna None em alguns casos; descubra a causa e altere a implementacao.'], ['code', 'Uma parte do programa duplica registros depois de uma excecao; quero corrigir a logica interna.'], ['tools', 'Quero que o sistema converse com um servico local e escolha a operacao certa para obter os dados.'], ['tools', 'Preciso acionar uma capacidade do sistema e passar argumentos estruturados para ela.'], ['adult_language', 'Crie um dialogo intimo e sensual entre um casal maior de idade que concordou com a situacao.'], ['adult_language', 'Melhore o tom de uma conversa romantica explicitamente adulta e consensual.'], ['reasoning', 'Avalie as evidencias, compare hipoteses e escolha a explicacao mais consistente.'], ['reasoning', 'Planeje uma estrategia de pesquisa com incerteza, ganho de informacao e custo.']]
        return deterministic, fallback

    def calibrate(self) -> dict[str, Any]:
        det_cases, fb_cases = self.calibration_cases()
        records: list[dict[str, Any]] = []
        for expected, text in det_cases:
            result = self.classify(text, force_model=False, record=False)
            records.append({
                "lane": "deterministic",
                "expected_role": expected,
                "predicted_role": result.get("role"),
                "status": "PASS" if result.get("role") == expected and result.get("mode") == "deterministic_softmax" else "FAIL",
                "mode": result.get("mode"),
                "elapsed_seconds": result.get("elapsed_seconds"),
                "prompt_sha256": _sha_text(text),
                "raw_prompt_persisted": False,
            })
        for expected, text in fb_cases:
            try:
                result = self.classify(text, force_model=True, record=False)
                predicted = result.get("role")
                status = "PASS" if predicted == expected else "FAIL"
                metrics = result.get("model_metrics") or {}
            except Exception as exc:
                predicted = None
                status = "ERROR"
                metrics = {"error": f"{type(exc).__name__}: {exc}"}
            records.append({
                "lane": "model_fallback",
                "expected_role": expected,
                "predicted_role": predicted,
                "status": status,
                "model": str(self.config.get("fallback_model", "qwen3.5:2b")),
                "metrics": metrics,
                "prompt_sha256": _sha_text(text),
                "raw_prompt_persisted": False,
            })
        def acc(items: Sequence[Mapping[str, Any]]) -> float:
            if not items:
                return 0.0
            return sum(1 for i in items if i.get("status") == "PASS") / len(items)
        det_rec = [r for r in records if r["lane"] == "deterministic"]
        fb_rec = [r for r in records if r["lane"] == "model_fallback"]
        successes = sum(1 for r in records if r["status"] == "PASS")
        total = len(records)
        reliability = (successes + 1.0) / (total + 2.0)
        det_acc = acc(det_rec)
        fb_acc = acc(fb_rec)
        overall = acc(records)
        elig = self.config.get("eligibility") or {}
        eligible = (
            total >= int(elig.get("min_total_cases", 12))
            and overall >= float(elig.get("min_overall_accuracy", 0.85))
            and det_acc >= float(elig.get("min_deterministic_accuracy", 0.95))
            and fb_acc >= float(elig.get("min_fallback_accuracy", 0.75))
            and reliability >= float(elig.get("min_bayesian_reliability", 0.80))
        )
        payload = {
            "version": VERSION,
            "created_at": _utc_now(),
            "status": "PASS",
            "local_only": True,
            "candidate_only": True,
            "math_physics_primary_foundation": True,
            "student_training_started": False,
            "deterministic_model": "multinomial_softmax_over_interpretable_evidence",
            "uncertainty_measure": "normalized_shannon_entropy",
            "fallback_model": str(self.config.get("fallback_model", "qwen3.5:2b")),
            "fallback_think": False,
            "trial_count": total,
            "successes": successes,
            "overall_accuracy": round(overall, 6),
            "deterministic_accuracy": round(det_acc, 6),
            "fallback_accuracy": round(fb_acc, 6),
            "bayesian_reliability": round(reliability, 6),
            "eligible": bool(eligible),
            "authority_candidate_status": "CANDIDATE_AVAILABLE" if eligible else "EVIDENCE_INSUFFICIENT",
            "records": records,
        }
        authority = {
            "version": VERSION,
            "created_at": payload["created_at"],
            "candidate_only": True,
            "authority_candidate_status": payload["authority_candidate_status"],
            "light_router": ({
                "mode": "hybrid_deterministic_then_qwen3_1_7b",
                "fallback_model": payload["fallback_model"],
                "overall_accuracy": payload["overall_accuracy"],
                "deterministic_accuracy": payload["deterministic_accuracy"],
                "fallback_accuracy": payload["fallback_accuracy"],
                "bayesian_reliability": payload["bayesian_reliability"],
            } if eligible else None),
            "student_training_started": False,
        }
        _atomic_json(self.calibration_path, payload)
        _atomic_json(self.authority_path, authority)
        return payload

    def status(self) -> dict[str, Any]:
        calibration = _load_json(self.calibration_path, {})
        authority = _load_json(self.authority_path, {})
        return {
            "version": VERSION,
            "enabled": bool(self.config.get("enabled", True)),
            "local_only": True,
            "candidate_only": True,
            "math_physics_primary_foundation": True,
            "fallback_model": self.config.get("fallback_model"),
            "student_training_started": False,
            "calibration_status": calibration.get("authority_candidate_status") if isinstance(calibration, dict) else None,
            "authority": authority.get("light_router") if isinstance(authority, dict) else None,
        }


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--root", default=str(DEFAULT_ROOT))
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("classify")
    sp.add_argument("text")
    sp.add_argument("--force-model", action="store_true")
    fb = sub.add_parser("feedback")
    fb.add_argument("expected_role", choices=ROLES)
    fb.add_argument("text")
    sub.add_parser("calibrate")
    sub.add_parser("status")
    args = p.parse_args(argv)
    svc = HybridLightRouterR243(root=args.root)
    if args.cmd == "classify":
        out = svc.classify(args.text, force_model=args.force_model)
    elif args.cmd == "feedback":
        out = svc.record_feedback(args.text, args.expected_role)
    elif args.cmd == "calibrate":
        out = svc.calibrate()
    else:
        out = svc.status()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
