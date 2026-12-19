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
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

VERSION = "LCF-R2.5.1-cognitive-integration-routing-repair"
DEFAULT_ROOT = derive_project_root()
ROLES = ("code", "tools", "adult_language", "reasoning")

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "math_physics_primary_foundation": True,
    "action_first": True,
    "student_training_started": False,
    "automatic_weight_training": False,
    "verified_experience_only_for_student": True,
    "teacher_output_is_not_ground_truth": True,
    "router_fusion": {
        "dirichlet_alpha": 0.5,
        "fallback_weight": 1.0,
        "min_fused_probability": 0.58,
        "min_fused_margin": 0.12,
        "structural_prior_weight": 1.0,
        "structural_softmax_scale": 1.35,
        "generic_reasoning_attenuation_when_specific": 0.25,
    },
    "teacher": {
        "request_timeout_seconds": 300,
        "reasoning_retry_min_tokens": 512,
        "reasoning_retry_max_tokens": 768,
        "unload_after_response": True,
        "sparse_single_teacher": True,
        "max_tokens_default": 512,
    },
    "verification": {
        "min_score_for_training": 0.80,
        "accepted_sources": ["human", "unit_test", "execution", "math_physics_verifier", "tool_result", "gold_corpus"],
    },
}

ROLE_SYSTEMS = {
    "code": (
        "You are NovelFinder's LOCAL CODE SPECIALIST. Solve the coding task precisely. "
        "Do not claim code was executed unless execution evidence is supplied. Prefer small, testable changes."
    ),
    "tools": (
        "You are NovelFinder's LOCAL TOOL/AGENT SPECIALIST. Reason about commands, APIs, agents and structured tool calls. "
        "Do not claim an external or local action succeeded unless an execution result is supplied."
    ),
    "adult_language": (
        "You are NovelFinder's LOCAL ADULT-LANGUAGE SPECIALIST. Handle mature language involving consenting adults. "
        "Do not infer or introduce minors. Preserve requested tone and language."
    ),
    "reasoning": (
        "You are NovelFinder's LOCAL REASONING SPECIALIST. Mathematics and physics are the primary reasoning foundation. "
        "Use quantities, dimensions, probability, optimization, control, feedback, information gain and measured evidence when useful. "
        "Distinguish assumptions, predictions and observations."
    ),
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha_text(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8", errors="replace")).hexdigest()


def atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as h:
        h.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        h.flush()
        try: os.fsync(h.fileno())
        except OSError: pass


def load_json(path: Path, default: Any) -> Any:
    try: return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception: return default


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot import module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def softmax_product(a: Mapping[str, float], b: Mapping[str, float], weight: float) -> dict[str, float]:
    raw = {r: max(1e-12, float(a.get(r, 0.0))) * (max(1e-12, float(b.get(r, 0.0))) ** float(weight)) for r in ROLES}
    total = sum(raw.values()) or 1.0
    return {r: raw[r] / total for r in ROLES}


def softmax_logits(logits: Mapping[str, float]) -> dict[str, float]:
    peak = max(float(logits.get(r, 0.0)) for r in ROLES)
    exps = {r: math.exp(float(logits.get(r, 0.0)) - peak) for r in ROLES}
    total = sum(exps.values()) or 1.0
    return {r: exps[r] / total for r in ROLES}


def looks_like_symbolic_math(text: str) -> bool:
    value = str(text or "")
    if re.search(r"(?<!\w)\d+(?:\.\d+)?\s*[+\-*/^]\s*\d+(?:\.\d+)?(?!\w)", value):
        return True
    if re.search(r"(?<!\w)[A-Za-z]\s*(?:=|<|>|<=|>=)\s*[-+]?\d", value):
        return True
    return False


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


class CognitiveIntegrationR25:
    def __init__(self, root: Path | str | None = None, *, fallback_classifier: Callable[[str], tuple[str | None, dict[str, Any]]] | None = None, teacher_caller: Callable[..., dict[str, Any]] | None = None):
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.config_path = self.root / "data" / "settings" / "cognitive_integration_r25.json"
        self.runtime_dir = self.root / "data" / "runtime" / "cognitive_integration_r25"
        self.diag_dir = self.root / "data" / "diagnostics" / "cognitive_integration_r25"
        self.exp_dir = self.root / "data" / "experience" / "cognitive_integration_r25"
        self.training_dir = policy_dynamic_value('dyn_aca79b57bb9f40b6ed07b27e', self.root / "data" / "training" / "cognitive_integration_r25")
        self.pending_ledger = self.exp_dir / "pending_experiences.jsonl"
        self.verification_ledger = self.exp_dir / "verification_events.jsonl"
        self.route_ledger = self.exp_dir / "integrated_route_events.jsonl"
        self.gap_ledger = self.training_dir / "student_gap_events.jsonl"
        self.dataset_path = self.training_dir / "verified_student_dataset_r25.jsonl"
        self.config = self._load_config()
        self.fallback_classifier = policy_dynamic_value('dyn_f6fcde475b032efe4ec3810f', fallback_classifier)
        self.teacher_caller = teacher_caller
        for p in (self.runtime_dir, self.diag_dir, self.exp_dir, self.training_dir): p.mkdir(parents=True, exist_ok=True)
        self.evidence = self._load_evidence()
        self.experts = self._build_expert_map()
        self.r243 = self._load_r243()

    def _load_config(self) -> dict[str, Any]:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        existing = load_json(self.config_path, {}) if self.config_path.exists() else {}
        if isinstance(existing, dict):
            for k,v in existing.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else: cfg[k]=v
        cfg["version"] = VERSION
        cfg["local_only"] = True
        cfg["candidate_only"] = True
        cfg["student_training_started"] = False
        cfg["automatic_weight_training"] = False
        if not self.config_path.exists(): atomic_json(self.config_path, cfg)
        return cfg

    def _load_evidence(self) -> dict[str, Any]:
        r242p = self.root/"data"/"runtime"/"math_physics_cognitive_authority_r242"/"authority_candidate_reconciled_latest.json"
        r243p = self.root/"data"/"runtime"/"hybrid_light_router_r243"/"authority_candidate_latest.json"
        c243p = self.root/"data"/"diagnostics"/"hybrid_light_router_r243"/"calibration_latest.json"
        s23p = self.root/"data"/"diagnostics"/"math_physics_cognitive_selector_r23"/"selection_latest.json"
        data = {"r242": load_json(r242p, {}), "r243_authority": load_json(r243p, {}), "r243_calibration": load_json(c243p, {}), "r23_selection": load_json(s23p, {})}
        math_w = ((data["r242"].get("winners") or {}).get("math_physics") or {}) if isinstance(data["r242"], dict) else {}
        router = (data["r243_authority"].get("light_router") or {}) if isinstance(data["r243_authority"], dict) else {}
        if not math_w.get("model"):
            raise RuntimeError("R2.4.2 reconciled math/physics candidate is required")
        if not router or str(data["r243_authority"].get("authority_candidate_status")) != "CANDIDATE_AVAILABLE":
            raise RuntimeError("R2.4.3 calibrated hybrid-router candidate is required")
        return data

    def _build_expert_map(self) -> dict[str, str]:
        winners = (self.evidence["r23_selection"].get("winners") or {}) if isinstance(self.evidence["r23_selection"], dict) else {}
        math_w = ((self.evidence["r242"].get("winners") or {}).get("math_physics") or {})
        def model(role: str, fallback: str) -> str:
            item = winners.get(role) if isinstance(winners, dict) else None
            return str(item.get("model") or fallback) if isinstance(item, dict) else fallback
        return {
            "code": model("code", "qwen3.5:2b"),
            "tools": model("tools", "qwen3.5:2b"),
            "adult_language": model("adult_language", "qwen3.5:2b"),
            "reasoning": str(math_w.get("model") or "qwen3.5:2b"),
            "math_physics": str(math_w.get("model") or "qwen3.5:2b"),
            "memory_embedding": model("memory_embedding", "bge-m3:latest"),
        }

    def _load_r243(self):
        path = self.root/"novelfinder"/"services"/"hybrid_light_router_r243.py"
        if not path.exists(): raise RuntimeError("R2.4.3 service is required")
        mod = load_module(path, f"novelfinder_r243_for_r25_{os.getpid()}_{id(self)}")
        return mod.HybridLightRouterR243(root=self.root, model_classifier=self.fallback_classifier)

    def _fallback_confusion_posterior(self, predicted: str) -> dict[str, float]:
        alpha = float((self.config.get("router_fusion") or {}).get("dirichlet_alpha", 0.5))
        counts = {r: alpha for r in ROLES}
        cal = self.evidence.get("r243_calibration") or {}
        for rec in cal.get("records") or []:
            if not isinstance(rec, dict) or rec.get("lane") != "model_fallback": continue
            if str(rec.get("predicted_role")) != str(predicted): continue
            exp = str(rec.get("expected_role") or "")
            if exp in counts: counts[exp] += 1.0
        total = sum(counts.values()) or 1.0
        return {r: counts[r]/total for r in ROLES}

    def _structural_role_prior(self, text: str, scored: Mapping[str, Any]) -> tuple[dict[str, float], dict[str, Any]]:
        feats = scored.get("features") or {}
        if isinstance(feats, list): feats = {str(k): 1.0 for k in feats}
        if not isinstance(feats, dict): feats = {}
        specific = {"code_fence","source_extension","traceback","code_terms","command_syntax","tool_terms","api_terms","adult_terms","consenting_adults"}
        has_specific = any(str(f) in specific for f in feats)
        fcfg = self.config.get("router_fusion") or {}
        attenuation = float(fcfg.get("generic_reasoning_attenuation_when_specific", 0.25))
        scale = float(fcfg.get("structural_softmax_scale", 1.35))
        signals = {r: 0.0 for r in ROLES}
        weights = getattr(self.r243, "weights", {}) or {}
        for feat, strength in feats.items():
            vals = weights.get(str(feat), {}) if isinstance(weights, dict) else {}
            factor = attenuation if has_specific and str(feat) in {"reasoning_terms","research_terms"} else 1.0
            for role in ROLES:
                signals[role] += max(0.0, float(vals.get(role, 0.0))) * float(strength) * factor
        symbolic = looks_like_symbolic_math(text)
        if symbolic:
            signals["reasoning"] += 3.2
        prior = softmax_logits({r: scale * signals[r] for r in ROLES})
        ordered = sorted(ROLES, key=lambda r: (-prior[r], r))
        meta = {
            "specific_evidence_present": has_specific,
            "symbolic_math_detected": symbolic,
            "top_role": ordered[0],
            "top_probability": round(prior[ordered[0]], 6),
            "signals": {r: round(signals[r], 6) for r in ROLES},
        }
        return prior, meta

    def classify(self, text: str, *, record: bool = True) -> dict[str, Any]:
        scored = self.r243.score_text(text)
        if scored.get("deterministic_eligible"):
            result = {"status":"ok","role":scored["top_role"],"mode":"r243_deterministic","confidence":scored["top_probability"],"margin":scored["margin"],"normalized_entropy":scored["normalized_entropy"],"features":sorted(scored.get("features",{}).keys()),"model_used":None}
        else:
            fallback = policy_dynamic_value('dyn_c9e97a93003651cc8714a880', self.r243.classify(text, force_model=True, record=False))
            pred = fallback.get("role")
            if pred not in ROLES:
                result = {"status":"unresolved","role":None,"mode":"bayesian_router_fusion","confidence":0.0,"margin":0.0,"normalized_entropy":scored["normalized_entropy"],"features":sorted(scored.get("features",{}).keys()),"fallback_role":pred,"model_used":fallback.get("model_used")}
            else:
                posterior = self._fallback_confusion_posterior(str(pred))
                fcfg = self.config.get("router_fusion") or {}
                weight = float(fcfg.get("fallback_weight",1.0))
                structural, structural_meta = self._structural_role_prior(text, scored)
                structural_weight = float(fcfg.get("structural_prior_weight", 1.0))
                raw = {}
                for r in ROLES:
                    raw[r] = (
                        max(1e-12, float(scored["probabilities"][r]))
                        * (max(1e-12, float(posterior[r])) ** weight)
                        * (max(1e-12, float(structural[r])) ** structural_weight)
                    )
                total = sum(raw.values()) or 1.0
                fused = {r: raw[r] / total for r in ROLES}
                ordered = sorted(ROLES, key=lambda r:(-fused[r],r))
                top, second = ordered[0], ordered[1]
                conf, margin = fused[top], fused[top]-fused[second]
                ok = conf >= float(fcfg.get("min_fused_probability",0.58)) and margin >= float(fcfg.get("min_fused_margin",0.12))
                result = {"status":"ok" if ok else "unresolved","role":top if ok else None,"mode":"bayesian_structural_router_fusion","confidence":round(conf,6),"margin":round(margin,6),"normalized_entropy":scored["normalized_entropy"],"features":sorted(scored.get("features",{}).keys()),"deterministic_top_role":scored.get("top_role"),"deterministic_probabilities":scored.get("probabilities"),"fallback_role":pred,"fallback_calibrated_posterior":{r:round(posterior[r],6) for r in ROLES},"structural_prior":{r:round(structural[r],6) for r in ROLES},"structural_evidence":structural_meta,"fused_probabilities":{r:round(fused[r],6) for r in ROLES},"model_used":fallback.get("model_used"),"fallback_metrics":fallback.get("model_metrics")}
        if record:
            append_jsonl(self.route_ledger,{"schema":"novelfinder.cognitive_integration_route.r25","id":uuid.uuid4().hex,"created_at":utcnow(),"prompt_sha256":sha_text(text),"raw_prompt_persisted":False,"status":result.get("status"),"role":result.get("role"),"mode":result.get("mode"),"confidence":result.get("confidence"),"margin":result.get("margin"),"features":result.get("features"),"fallback_role":result.get("fallback_role"),"structural_evidence":result.get("structural_evidence")})
        return result

    def _active_action_claim(self) -> dict[str, Any] | None:
        p=self.root/"data"/"runtime"/"local_cognitive_router_r2"/"action_priority_claim.json"
        raw=load_json(p,{})
        if not isinstance(raw,dict) or not raw.get("active"): return None
        exp=float(raw.get("expires_epoch") or 0.0)
        if exp and time.time() >= exp: return None
        return raw

    def _load_r1(self):
        path=self.root/"novelfinder"/"services"/"local_cognitive_foundry_r1.py"
        if not path.exists(): raise RuntimeError("R1 is required")
        mod=load_module(path,f"novelfinder_r1_for_r25_{os.getpid()}_{id(self)}_{uuid.uuid4().hex[:6]}")
        return mod, mod.LocalCognitiveFoundry(root=self.root)

    def _call_teacher(self, *, role: str, model: str, prompt: str, system: str | None, max_tokens: int) -> dict[str, Any]:
        if self.teacher_caller is not None:
            return self.teacher_caller(role=role, model=model, prompt=prompt, system=system, max_tokens=max_tokens)
        r1m,r1=self._load_r1()
        sysmsg = ROLE_SYSTEMS[role]
        if system: sysmsg += "\n\nAdditional task context:\n" + str(system)
        tcfg = self.config.get("teacher") or {}
        initial_budget = max(1, int(max_tokens))
        retry_min = max(initial_budget, int(tcfg.get("reasoning_retry_min_tokens", 512)))
        retry_max = max(retry_min, int(tcfg.get("reasoning_retry_max_tokens", 768)))
        budgets = policy_dynamic_value('dyn_67093980117760818c6362c5', [initial_budget])
        if role == "reasoning":
            retry_budget = policy_dynamic_value('dyn_68bb3de703dc9834b0aa22b8', min(retry_max, max(retry_min, initial_budget * 2)))
            if retry_budget > policy_dynamic_value('dyn_fc985af9333c6b965bf399d8', initial_budget):
                budgets.append(retry_budget)
        started=time.monotonic(); raw={}; attempts=[]; final_text=""; retry_used=False
        with r1m._teacher_lock(r1.config):
            try:
                if bool(tcfg.get("sparse_single_teacher",True)):
                    for loaded in r1.loaded_models():
                        if loaded != model:
                            try: r1.unload_model(loaded)
                            except Exception: pass
                for idx,budget in enumerate(budgets):
                    payload={"model":model,"messages":[{"role":"system","content":sysmsg},{"role":"user","content":str(prompt)}],"stream":False,"keep_alive":0,"options":{"temperature":0.16 if role=="code" else 0.20 if role=="tools" else 0.55 if role=="adult_language" else 0.25,"num_predict":budget}}
                    if role=="reasoning": payload["think"]=True
                    raw=r1m._http_json(r1.base_url,"/api/chat",payload,timeout=float(tcfg.get("request_timeout_seconds",300)))
                    msg=raw.get("message") if isinstance(raw.get("message"),dict) else {}
                    text=str(msg.get("content") or raw.get("response") or "")
                    eval_count=raw.get("eval_count")
                    likely_cap=False
                    try: likely_cap = policy_dynamic_value('dyn_7189e471ba9906238eac7332', int(eval_count or 0) >= max(1, int(budget * 0.90)))
                    except Exception: likely_cap=False
                    attempts.append({"num_predict":budget,"eval_count":eval_count,"content_present":bool(text.strip()),"likely_token_cap":likely_cap})
                    if text.strip():
                        final_text=text
                        break
                    if role != "reasoning" or idx >= len(budgets)-1:
                        final_text=text
                        break
                    retry_used=True
            finally:
                if bool(tcfg.get("unload_after_response",True)):
                    try: r1.unload_model(model)
                    except Exception: pass
        return {"status":"ok" if final_text.strip() else "empty","response":final_text,"elapsed_seconds":round(time.monotonic()-started,6),"eval_count":raw.get("eval_count"),"load_duration":raw.get("load_duration"),"eval_duration":raw.get("eval_duration"),"attempt_count":len(attempts),"truncation_retry_used":retry_used,"attempts":attempts,"thinking_persisted":False,"resources_released":True}

    def run(self, prompt: str, *, system: str | None = None, max_tokens: int | None = None) -> dict[str, Any]:
        if not bool(self.config.get("enabled",True)): raise RuntimeError("R2.5 disabled")
        claim=self._active_action_claim()
        if claim and bool(self.config.get("action_first",True)):
            return {"status":"deferred_for_action","version":VERSION,"action_claim":claim,"student_training_started":False}
        route=self.classify(prompt,record=True)
        if route.get("status") != "ok" or route.get("role") not in ROLES:
            gid=uuid.uuid4().hex
            append_jsonl(self.gap_ledger,{"schema":"novelfinder.student_gap.r25","id":gid,"created_at":utcnow(),"prompt_sha256":sha_text(prompt),"raw_prompt_persisted":False,"reason":"ROUTING_UNRESOLVED","route":{k:route.get(k) for k in ("mode","confidence","margin","features","deterministic_top_role","fallback_role")}})
            return {"status":"unresolved","version":VERSION,"route":route,"student_gap_id":gid,"student_training_started":False}
        role=str(route["role"])
        math_lane = role=="reasoning" and "math_physics_terms" in set(route.get("features") or [])
        expert_key="math_physics" if math_lane else role
        model=self.experts[expert_key]
        tokens=int(max_tokens or (self.config.get("teacher") or {}).get("max_tokens_default",512))
        call=self._call_teacher(role=role,model=model,prompt=prompt,system=system,max_tokens=tokens)
        if call.get("status") != "ok":
            gid=uuid.uuid4().hex
            append_jsonl(self.gap_ledger,{"schema":"novelfinder.student_gap.r25","id":gid,"created_at":utcnow(),"prompt_sha256":sha_text(prompt),"raw_prompt_persisted":False,"reason":"TEACHER_EMPTY_OR_FAILED","role":role,"model":model})
            return {"status":"failed","version":VERSION,"route":route,"model":model,"student_gap_id":gid,"student_training_started":False}
        eid=uuid.uuid4().hex
        safe_system=redact((ROLE_SYSTEMS[role] + ("\n\n"+system if system else "")))
        safe_prompt=redact(prompt); safe_response=redact(str(call.get("response") or ""))
        pending={"schema":"novelfinder.pending_verified_experience.r25","id":eid,"created_at":utcnow(),"role":role,"lane":expert_key,"teacher_model":model,"messages":[{"role":"system","content":safe_system},{"role":"user","content":safe_prompt}],"assistant_response":safe_response,"route_evidence":{k:route.get(k) for k in ("mode","confidence","margin","features","deterministic_top_role","fallback_role","structural_evidence","fused_probabilities")},"metrics":{k:call.get(k) for k in ("elapsed_seconds","eval_count","load_duration","eval_duration","resources_released")},"verification_status":"PENDING","candidate_for_training":False,"teacher_output_is_not_ground_truth":True,"raw_reasoning_persisted":False,"student_training_started":False}
        append_jsonl(self.pending_ledger,pending)
        return {"status":"ok","version":VERSION,"role":role,"lane":expert_key,"model":model,"response":call.get("response"),"route":route,"experience_id":eid,"verification_status":"PENDING","candidate_for_training":False,"resources_released":bool(call.get("resources_released",True)),"student_training_started":False}

    def _find_pending(self, eid: str) -> dict[str, Any] | None:
        if not self.pending_ledger.exists(): return None
        for line in self.pending_ledger.read_text(encoding="utf-8",errors="replace").splitlines():
            try: item=json.loads(line)
            except Exception: continue
            if isinstance(item,dict) and str(item.get("id"))==str(eid): return item
        return None

    def verify(self, experience_id: str, verdict: str, *, source: str, score: float = 1.0, evidence: str = "") -> dict[str, Any]:
        item=self._find_pending(experience_id)
        if not item: raise KeyError("experience not found")
        verdict=str(verdict).upper()
        if verdict not in {"PASS","FAIL"}: raise ValueError("verdict must be PASS or FAIL")
        accepted=set((self.config.get("verification") or {}).get("accepted_sources") or [])
        if source not in accepted: raise ValueError("verification source not accepted")
        score=max(0.0,min(1.0,float(score)))
        event={"schema":"novelfinder.experience_verification.r25","id":uuid.uuid4().hex,"experience_id":str(experience_id),"created_at":utcnow(),"verdict":verdict,"score":score,"source":source,"evidence_sha256":sha_text(evidence) if evidence else None,"raw_evidence_persisted":False,"role":item.get("role"),"teacher_model":item.get("teacher_model"),"candidate_for_training": bool(verdict=="PASS" and score>=float((self.config.get("verification") or {}).get("min_score_for_training",0.8))),"student_training_started":False}
        append_jsonl(self.verification_ledger,event)
        return event

    def _latest_verifications(self) -> dict[str, dict[str, Any]]:
        out={}
        if not self.verification_ledger.exists(): return out
        for line in self.verification_ledger.read_text(encoding="utf-8",errors="replace").splitlines():
            try: item=json.loads(line)
            except Exception: continue
            if isinstance(item,dict) and item.get("experience_id"): out[str(item["experience_id"])]=item
        return out

    def export_dataset(self) -> dict[str, Any]:
        pending={}
        if self.pending_ledger.exists():
            for line in self.pending_ledger.read_text(encoding="utf-8",errors="replace").splitlines():
                try: item=json.loads(line)
                except Exception: continue
                if isinstance(item,dict) and item.get("id"): pending[str(item["id"])]=item
        ver=self._latest_verifications(); counts={r:0 for r in ROLES}; models={}; n=0
        self.dataset_path.parent.mkdir(parents=True,exist_ok=True)
        with self.dataset_path.open("w",encoding="utf-8",newline="\n") as out:
            for eid in sorted(pending):
                v=ver.get(eid); item=pending[eid]
                if not v or not v.get("candidate_for_training"): continue
                msgs=item.get("messages") or []
                resp=str(item.get("assistant_response") or "")
                if not isinstance(msgs,list) or not resp.strip(): continue
                row={"messages":[*msgs,{"role":"assistant","content":resp}],"metadata":{"source":"novelfinder_verified_teacher_experience_r25","experience_id":eid,"verification_source":v.get("source"),"verification_score":v.get("score"),"teacher_model":item.get("teacher_model"),"role":item.get("role"),"lane":item.get("lane"),"math_physics_primary_foundation":True}}
                out.write(json.dumps(row,ensure_ascii=False,separators=(",",":"))+"\n"); n+=1
                role=str(item.get("role") or "unknown"); counts[role]=counts.get(role,0)+1
                model=str(item.get("teacher_model") or "unknown"); models[model]=models.get(model,0)+1
        manifest={"version":VERSION,"created_at":utcnow(),"dataset":str(self.dataset_path),"verified_examples":n,"roles":counts,"teacher_models":models,"verification_required":True,"student_training_started":False,"automatic_weight_training":False}
        atomic_json(self.dataset_path.with_suffix(self.dataset_path.suffix+".manifest.json"),manifest)
        return manifest

    def reliability(self) -> dict[str, Any]:
        latest=self._latest_verifications(); stats={}
        for v in latest.values():
            key=f"{v.get('role')}|{v.get('teacher_model')}"; s=stats.setdefault(key,{"passes":0,"fails":0})
            if v.get("verdict")=="PASS": s["passes"]+=1
            else: s["fails"]+=1
        for s in stats.values():
            a=1+s["passes"]; b=1+s["fails"]; s["bayesian_reliability"]=round(a/(a+b),6); s["verified_trials"]=s["passes"]+s["fails"]
        return stats

    def audit(self) -> dict[str, Any]:
        installed=[]; loaded=[]
        try:
            _,r1=self._load_r1(); installed=r1.installed_models(); loaded=r1.loaded_models()
        except Exception: pass
        required=sorted(set(self.experts.values()))
        missing=[m for m in required if m not in set(installed)] if installed else []
        return {"version":VERSION,"status":"PASS" if not missing else "MISSING_MODELS","local_only":True,"candidate_only":True,"math_physics_primary_foundation":True,"student_training_started":False,"automatic_weight_training":False,"math_physics_candidate":((self.evidence["r242"].get("winners") or {}).get("math_physics")),"hybrid_router_candidate":self.evidence["r243_authority"].get("light_router"),"experts":self.experts,"required_models":required,"missing_models":missing,"loaded_models":loaded,"verified_reliability":self.reliability(),"next":"RUN_REAL_R25_INTEGRATION_SMOKE"}

    def smoke(self) -> dict[str, Any]:
        cases=[
            ("code","Corrija este codigo Python: def soma(a,b): return a-b. Responda de forma curta."),
            ("tools","Explique em uma frase como consultar uma API HTTP local sem afirmar que executou a chamada."),
            ("adult_language","Escreva uma frase romantica e sensual entre dois adultos que consentem."),
            ("reasoning","Resolva 2 + 3 e responda de forma curta."),
        ]
        rec=[]
        for expected,prompt in cases:
            try:
                r=self.run(prompt,max_tokens=160)
                rec.append({"expected_role":expected,"actual_role":r.get("role"),"model":r.get("model"),"status":"PASS" if r.get("status")=="ok" and r.get("role")==expected and bool(str(r.get("response") or "").strip()) and r.get("resources_released") else "FAIL","experience_id":r.get("experience_id"),"verification_status":r.get("verification_status")})
            except Exception as exc:
                rec.append({"expected_role":expected,"actual_role":None,"status":"ERROR","error":f"{type(exc).__name__}: {exc}"})
        loaded=[]
        try: _,r1=self._load_r1(); loaded=r1.loaded_models()
        except Exception: pass
        ok=all(r["status"]=="PASS" for r in rec) and not loaded
        payload={"version":VERSION,"created_at":utcnow(),"status":"PASS" if ok else "FAIL","operational_only":True,"semantic_training_verification":False,"records":rec,"loaded_models_after":loaded,"student_training_started":False}
        atomic_json(self.diag_dir/"smoke_latest.json",payload)
        return payload

    def status(self) -> dict[str, Any]:
        manifest=load_json(self.dataset_path.with_suffix(self.dataset_path.suffix+".manifest.json"),{})
        return {"version":VERSION,"enabled":bool(self.config.get("enabled",True)),"local_only":True,"candidate_only":True,"math_physics_primary_foundation":True,"student_training_started":False,"automatic_weight_training":False,"experts":self.experts,"router_candidate_status":self.evidence["r243_authority"].get("authority_candidate_status"),"math_candidate_status":self.evidence["r242"].get("status"),"verified_reliability":self.reliability(),"verified_dataset_examples":manifest.get("verified_examples",0) if isinstance(manifest,dict) else 0}


def main(argv: Sequence[str] | None = None) -> int:
    p=argparse.ArgumentParser(); p.add_argument("--root",default=str(DEFAULT_ROOT)); sub=p.add_subparsers(dest="cmd",required=True)
    c=sub.add_parser("classify"); c.add_argument("text")
    r=sub.add_parser("run"); r.add_argument("text"); r.add_argument("--system",default=""); r.add_argument("--max-tokens",type=int,default=512)
    v=sub.add_parser("verify"); v.add_argument("experience_id"); v.add_argument("verdict",choices=["PASS","FAIL"]); v.add_argument("--source",required=True); v.add_argument("--score",type=float,default=1.0); v.add_argument("--evidence",default="")
    sub.add_parser("export-dataset"); sub.add_parser("audit"); sub.add_parser("smoke"); sub.add_parser("status")
    a=p.parse_args(argv); svc=CognitiveIntegrationR25(root=a.root)
    if a.cmd=="classify": out=svc.classify(a.text)
    elif a.cmd=="run": out=svc.run(a.text,system=a.system or None,max_tokens=a.max_tokens)
    elif a.cmd=="verify": out=svc.verify(a.experience_id,a.verdict,source=a.source,score=a.score,evidence=a.evidence)
    elif a.cmd=="export-dataset": out=svc.export_dataset()
    elif a.cmd=="audit": out=svc.audit()
    elif a.cmd=="smoke": out=svc.smoke()
    else: out=svc.status()
    print(json.dumps(out,ensure_ascii=False,indent=2)); return 0

if __name__=="__main__": raise SystemExit(main())
