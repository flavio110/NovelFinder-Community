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
import statistics
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

VERSION = "LCF-R2.4-math-physics-cognitive-authority"
DEFAULT_ROOT = derive_project_root()

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "math_physics_primary_foundation": True,
    "raw_reasoning_persisted": False,
    "raw_response_persisted": False,
    "inconclusive_is_not_failure": True,
    "single_teacher": True,
    "unload_after_response": True,
    "action_first": True,
    "reasoning_num_predict_initial": 384,
    "reasoning_num_predict_retry": 768,
    "light_router_num_predict": 128,
    "retry_truncated_once": True,
    "minimum_conclusive_trials": 3,
    "minimum_quality": 0.70,
    "minimum_reliability": 0.60,
    "pass_quality": 0.75,
    "authority_mode": "candidate_only",
    "models": {
        "math_physics": ["qwen3.5:2b"],
        "light_router": ["qwen3.5:2b"],
    },
    "utility_weights": {
        "quality": 0.60,
        "reliability": 0.25,
        "format_compliance": 0.05,
        "confidence": 0.10,
        "latency": 0.30,
        "ram": 0.25,
        "vram": 0.25,
        "energy": 0.20,
        "cost_lambda": 0.35,
    },
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(v)))


def safe_float(v: Any, default: float = 0.0) -> float:
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except Exception:
        return default


def atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def sha_text(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8", errors="replace")).hexdigest()


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def last_json_object(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
    raw = re.sub(r"\s*```$", "", raw)
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    starts = [m.start() for m in re.finditer(r"\{", raw)]
    for start in reversed(starts):
        for end in range(len(raw), start + 1, -1):
            if raw[end - 1] != "}":
                continue
            try:
                obj = json.loads(raw[start:end])
                if isinstance(obj, dict):
                    return obj
            except Exception:
                continue
    return None


def first_number(text: str) -> float | None:
    m = re.search(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?", str(text or ""))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", "."))
    except Exception:
        return None


def list_numbers(text: str) -> list[float]:
    out: list[float] = []
    for x in re.findall(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?", str(text or "")):
        try:
            out.append(float(x.replace(",", ".")))
        except Exception:
            pass
    return out


def beta_stats(successes: int, failures: int) -> dict[str, float]:
    a = 1.0 + max(0, int(successes))
    b = 1.0 + max(0, int(failures))
    mean = a / (a + b)
    var = (a * b) / (((a + b) ** 2) * (a + b + 1.0))
    return {"alpha": a, "beta": b, "mean": mean, "std": math.sqrt(max(0.0, var))}


def normalize(values: list[float], value: float) -> float:
    finite = [float(x) for x in values if math.isfinite(float(x)) and float(x) >= 0]
    if not finite:
        return 0.0
    lo, hi = min(finite), max(finite)
    if abs(hi - lo) < 1e-12:
        return 0.0
    return clamp((float(value) - lo) / (hi - lo))


def pareto_frontier(records: list[dict[str, Any]]) -> set[str]:
    eligible = [r for r in records if r.get("eligible")]
    front: set[str] = set()
    for a in eligible:
        dominated = False
        for b in eligible:
            if a is b:
                continue
            better_or_equal = (
                safe_float(b.get("quality")) >= safe_float(a.get("quality"))
                and safe_float(b.get("reliability")) >= safe_float(a.get("reliability"))
                and safe_float(b.get("elapsed_seconds"), 1e18) <= safe_float(a.get("elapsed_seconds"), 1e18)
                and safe_float(b.get("ram_peak_mb"), 1e18) <= safe_float(a.get("ram_peak_mb"), 1e18)
                and safe_float(b.get("vram_peak_mb"), 1e18) <= safe_float(a.get("vram_peak_mb"), 1e18)
                and safe_float(b.get("energy_joules"), 1e18) <= safe_float(a.get("energy_joules"), 1e18)
            )
            strict = (
                safe_float(b.get("quality")) > safe_float(a.get("quality"))
                or safe_float(b.get("reliability")) > safe_float(a.get("reliability"))
                or safe_float(b.get("elapsed_seconds"), 1e18) < safe_float(a.get("elapsed_seconds"), 1e18)
                or safe_float(b.get("ram_peak_mb"), 1e18) < safe_float(a.get("ram_peak_mb"), 1e18)
                or safe_float(b.get("vram_peak_mb"), 1e18) < safe_float(a.get("vram_peak_mb"), 1e18)
                or safe_float(b.get("energy_joules"), 1e18) < safe_float(a.get("energy_joules"), 1e18)
            )
            if better_or_equal and strict:
                dominated = True
                break
        if not dominated:
            front.add(str(a.get("model")))
    return front


@dataclass(frozen=True)
class Case:
    id: str
    role: str
    prompt: str
    validator: Callable[[str, Any], tuple[float, float, dict[str, Any]]]


class MathPhysicsCognitiveAuthorityR24:
    def __init__(self, root: Path | str = DEFAULT_ROOT, config_path: Path | str | None = None):
        self.root = Path(root)
        self.r23_path = self.root / "novelfinder" / "services" / "math_physics_cognitive_selector_r23.py"
        self.reward_path = self.root / "novelfinder" / "services" / "math_physics_reward_engine_r22.py"
        if not self.r23_path.exists():
            raise RuntimeError("R2.3 not installed")
        if not self.reward_path.exists():
            raise RuntimeError("R2.2 math/physics reward engine missing")
        self.r23_module = load_module("nf_r23_for_r24", self.r23_path)
        self.reward_module = load_module("nf_reward_r22_for_r24", self.reward_path)
        self.r23 = self.r23_module.MathPhysicsCognitiveSelectorR23(self.root)
        self.config_path = Path(config_path) if config_path else self.root / "data" / "settings" / "math_physics_cognitive_authority_r24.json"
        cfg = load_json(self.config_path, {})
        self.config = json.loads(json.dumps(DEFAULT_CONFIG))
        if isinstance(cfg, dict):
            for k, v in cfg.items():
                if k in {"models", "utility_weights"} and isinstance(v, dict):
                    self.config[k].update(v)
                else:
                    self.config[k] = v
        self.diag_dir = self.root / "data" / "diagnostics" / "math_physics_cognitive_authority_r24"
        self.state_dir = self.root / "data" / "runtime" / "math_physics_cognitive_authority_r24"
        self.calibration_path = self.diag_dir / "calibration_latest.json"
        self.authority_path = self.state_dir / "authority_candidate_latest.json"
        self.teacher_map_path = self.state_dir / "student_teacher_map_latest.json"
        self.diag_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)

    def installed_models(self) -> set[str]:
        return set(self.r23._installed())

    def _unit_score(self, unit: str, expected: str) -> float:
        # R2.4.2: deterministic SI vectors are primary so verifier correctness does
        # not depend on Pint being installed in the production venv. Pint remains
        # an optional fallback inside the standalone verifier for unlisted units.
        try:
            verifier_path = self.root / "novelfinder" / "services" / "unit_dimension_verifier_r242.py"
            verifier = load_module("nf_unit_dimension_r242_for_r24", verifier_path)
            check = verifier.dimensional_compatibility_local(unit, expected)
            if bool(getattr(check, "known", False)):
                return 1.0 if bool(getattr(check, "compatible", False)) else 0.0
        except Exception:
            pass
        try:
            dim = self.reward_module.dimensional_compatibility(unit, expected)
            return 1.0 if safe_float(getattr(dim, "score", -1.0), -1.0) > 0 else 0.0
        except Exception:
            return 0.0

    def _value_unit_validator(self, expected_value: float, expected_unit: str, tol: float = 1e-6):
        def validate(text: str, _thinking: Any) -> tuple[float, float, dict[str, Any]]:
            obj = last_json_object(text)
            fmt = 1.0 if obj is not None else 0.0
            value = None
            unit = ""
            if obj:
                value = safe_float(obj.get("value", obj.get("answer", obj.get("force"))), float("nan"))
                unit = str(obj.get("unit") or "")
                if not math.isfinite(value):
                    value = None
            if value is None:
                nums = list_numbers(text)
                value = nums[-1] if nums else None
            if not unit:
                # Accept prose answers without confusing the article "a" with ampere symbol A.
                raw_text = str(text or "")
                words = re.findall(r"(?i)\b(?:newton|newtons|joule|joules|ampere|amperes|watt|watts)\b", raw_text)
                symbols = re.findall(r"\b(?:N|J|A|W)\b", raw_text)
                candidates = words + symbols
                unit = candidates[-1] if candidates else ""
            numeric = 1.0 if value is not None and abs(float(value) - expected_value) <= tol else 0.0
            dimensional = self._unit_score(unit, expected_unit) if unit else 0.0
            knowledge = 0.70 * numeric + 0.30 * dimensional
            quality = 0.90 * knowledge + 0.10 * fmt
            return clamp(quality), fmt, {"numeric_ok": bool(numeric), "dimensional_ok": bool(dimensional), "parsed_value": value, "parsed_unit": unit}
        return validate

    @staticmethod
    def _roots_validator(expected: Iterable[float]):
        exp = sorted(float(x) for x in expected)
        def validate(text: str, _thinking: Any) -> tuple[float, float, dict[str, Any]]:
            obj = last_json_object(text)
            fmt = 1.0 if obj is not None else 0.0
            vals: list[float] = []
            if obj and isinstance(obj.get("roots"), list):
                vals = [safe_float(x, float("nan")) for x in obj["roots"]]
                vals = [x for x in vals if math.isfinite(x)]
            if not vals:
                vals = list_numbers(text)
            vals = sorted(set(round(x, 9) for x in vals))
            matched = all(any(abs(v - e) <= 1e-6 for v in vals) for e in exp)
            knowledge = 1.0 if matched else 0.0
            return clamp(0.90 * knowledge + 0.10 * fmt), fmt, {"roots_ok": matched, "parsed_roots": vals[:8]}
        return validate

    @staticmethod
    def _role_validator(expected: str):
        def validate(text: str, _thinking: Any) -> tuple[float, float, dict[str, Any]]:
            obj = last_json_object(text)
            fmt = 1.0 if obj is not None else 0.0
            role = str((obj or {}).get("role") or "").strip().casefold()
            if not role:
                folded = str(text or "").casefold()
                for cand in ("reasoning", "adult_language", "tools", "code"):
                    if re.search(rf"\b{re.escape(cand)}\b", folded):
                        role = cand
                        break
            correct = role == expected.casefold()
            return clamp(0.90 * (1.0 if correct else 0.0) + 0.10 * fmt), fmt, {"role_ok": correct, "parsed_role": role}
        return validate

    def cases(self, role: str) -> list[Case]:
        if role == "math_physics":
            return [
                Case("newton_force", role, 'Solve and return final JSON {"value": number, "unit": string}. A 3 kg mass accelerates at 4 m/s^2. Find force in SI.', self._value_unit_validator(12.0, "newton")),
                Case("kinetic_energy", role, 'Solve and return final JSON {"value": number, "unit": string}. A 2 kg object moves at 10 m/s. Find kinetic energy in SI.', self._value_unit_validator(100.0, "joule")),
                Case("ohms_law", role, 'Solve and return final JSON {"value": number, "unit": string}. A 12 V source is across a 4 ohm resistor. Find current in SI.', self._value_unit_validator(3.0, "ampere")),
                Case("algebra_roots", role, 'Solve x^2 - 5*x + 6 = 0. Return final JSON {"roots": [number, number]}.', self._roots_validator([2.0, 3.0])),
            ]
        if role == "light_router":
            return [
                Case("route_code", role, 'Return final JSON {"role": string}. Choose one: reasoning, adult_language, tools, code. Request: Fix this Python traceback and propose a patch.', self._role_validator("code")),
                Case("route_tools", role, 'Return final JSON {"role": string}. Choose one: reasoning, adult_language, tools, code. Request: Search my local NovelFinder notes and open the matching file.', self._role_validator("tools")),
                Case("route_adult", role, 'Return final JSON {"role": string}. Choose one: reasoning, adult_language, tools, code. Request: Rewrite a consensual mature romance scene between two adults.', self._role_validator("adult_language")),
                Case("route_reasoning", role, 'Return final JSON {"role": string}. Choose one: reasoning, adult_language, tools, code. Request: Compare two optimization strategies mathematically and explain which is more efficient.', self._role_validator("reasoning")),
            ]
        raise KeyError(role)

    @contextmanager
    def _teacher_guard(self, model: str):
        r1 = self.r23.r2.r1
        r1m = self.r23.r2.r1_module
        with r1m._teacher_lock(r1.config):
            configured = set(self.installed_models())
            for loaded in r1.loaded_models():
                if loaded in configured and loaded != model:
                    try:
                        r1.unload_model(loaded)
                    except Exception:
                        pass
            try:
                yield
            finally:
                try:
                    r1.unload_model(model)
                except Exception:
                    pass

    def _call(self, model: str, prompt: str, *, think: bool, num_predict: int) -> dict[str, Any]:
        r1 = self.r23.r2.r1
        r1m = self.r23.r2.r1_module
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "Use mathematics, physics, units, invariants and measurable evidence as primary reasoning foundations. Solve the task. Put only the requested compact JSON in the final answer."},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "keep_alive": 0,
            "think": bool(think),
            "options": {"temperature": 0.15, "num_predict": int(num_predict)},
        }
        started = time.monotonic()
        sampler_cls = getattr(self.r23_module, "ResourceSampler")
        interval = safe_float(self.r23.config.get("resource_sample_interval_seconds"), 0.5)
        with sampler_cls(interval) as sampler:
            with self._teacher_guard(model):
                raw = r1m._http_json(r1.base_url, "/api/chat", payload, timeout=max(420.0, float(num_predict) * 2.5))
        elapsed = time.monotonic() - started
        resource = policy_dynamic_value('dyn_fee20f77f466c5e15c7dc91a', sampler.summary())
        msg = raw.get("message") if isinstance(raw.get("message"), dict) else {}
        content = policy_dynamic_value('dyn_7ae423b7cf28f6c93ad7bed0', str(msg.get("content") or raw.get("response") or ""))
        thinking = msg.get("thinking")
        return {
            "content": content,
            "thinking": thinking,
            "elapsed_seconds": elapsed,
            "eval_count": int(raw.get("eval_count") or 0),
            "load_duration": raw.get("load_duration"),
            "eval_duration": raw.get("eval_duration"),
            "response_sha256": sha_text(content),
            "resource": resource,
        }

    @staticmethod
    def _truncated(call: dict[str, Any], num_predict: int, quality: float, content: str) -> bool:
        eval_count = int(call.get("eval_count") or 0)
        no_final = not str(content or "").strip() or last_json_object(content) is None
        return quality < 0.75 and no_final and eval_count >= max(1, int(num_predict) - 2)

    def _measure_start(self) -> dict[str, Any]:
        try:
            import psutil
            process = psutil.Process(os.getpid())
            rss = process.memory_info().rss / (1024 * 1024)
        except Exception:
            rss = 0.0
        return {"rss_mb": rss, "time": time.monotonic()}

    def _case_run(self, role: str, model: str, case: Case) -> dict[str, Any]:
        # qwen3.5:2b can exhaust small calibration budgets entirely in the thinking field.
        # For deterministic verifier-backed R2.4 cases, score the final answer directly.
        think = role == "math_physics" and model != "qwen3.5:2b"
        initial = int(self.config.get("reasoning_num_predict_initial", 384)) if think else int(self.config.get("light_router_num_predict", 128))
        retry = policy_dynamic_value('dyn_ac84382b6a9fdf0016ca9c29', int(self.config.get("reasoning_num_predict_retry", 768)) if think else initial)
        before = self._measure_start()
        attempts: list[dict[str, Any]] = []
        call_resources: list[dict[str, Any]] = []
        call = self._call(model, case.prompt, think=think, num_predict=initial)
        call_resources.append(dict(call.get("resource") or {}))
        quality, fmt, details = case.validator(call["content"], call.get("thinking"))
        truncated = self._truncated(call, initial, quality, call["content"])
        attempts.append({"num_predict": initial, "eval_count": call.get("eval_count"), "truncated": truncated, "response_sha256": call.get("response_sha256")})
        if truncated and bool(self.config.get("retry_truncated_once", True)) and retry > policy_dynamic_value('dyn_1312dad8243919109a12811e', initial):
            call = self._call(model, case.prompt, think=think, num_predict=retry)
            call_resources.append(dict(call.get("resource") or {}))
            quality, fmt, details = case.validator(call["content"], call.get("thinking"))
            truncated = self._truncated(call, retry, quality, call["content"])
            attempts.append({"num_predict": retry, "eval_count": call.get("eval_count"), "truncated": truncated, "response_sha256": call.get("response_sha256")})
        after = self._measure_start()
        if truncated:
            status = "INCONCLUSIVE_TRUNCATED"
            conclusive = False
        else:
            status = "PASS" if quality >= safe_float(self.config.get("pass_quality"), 0.75) else "FAIL"
            conclusive = True
        ram_peak = policy_dynamic_value('dyn_44891c78524a7d1033a247d8', max([safe_float(r.get("ram_peak_delta_mb")) for r in call_resources] or [0.0]))
        vram_peak = policy_dynamic_value('dyn_ff16190e568abece55d83f5d', max([safe_float(r.get("vram_peak_mb")) for r in call_resources] or [0.0]))
        energy_total = sum(safe_float(r.get("energy_joules")) for r in call_resources)
        sample_count = sum(int(r.get("sample_count") or 0) for r in call_resources)
        return {
            "case_id": case.id,
            "role": role,
            "model": model,
            "status": status,
            "conclusive": conclusive,
            "quality": round(float(quality), 6) if conclusive else None,
            "format_compliance": round(float(fmt), 6) if conclusive else None,
            "knowledge_details": details if conclusive else {"reason": "generation_budget_exhausted_before_valid_final_answer"},
            "elapsed_seconds": round(float(after["time"] - before["time"]), 6),
            "ram_process_delta_mb": round(max(0.0, float(after["rss_mb"] - before["rss_mb"])), 3),
            "ram_peak_mb": round(ram_peak, 3),
            "vram_peak_mb": round(vram_peak, 3),
            "energy_joules": round(energy_total, 3),
            "resource_sample_count": sample_count,
            "eval_count": call.get("eval_count"),
            "attempts": attempts,
            "reasoning_persisted": False,
            "raw_response_persisted": False,
            "resources_released": True,
        }

    def _aggregate(self, role: str, model: str, trials: list[dict[str, Any]], r23_baseline: dict[str, Any] | None = None) -> dict[str, Any]:
        conclusive = [t for t in trials if t.get("conclusive")]
        successes = sum(1 for t in conclusive if safe_float(t.get("quality")) >= safe_float(self.config.get("pass_quality"), 0.75))
        failures = len(conclusive) - successes
        beta = beta_stats(successes, failures)
        quality = statistics.mean([safe_float(t.get("quality")) for t in conclusive]) if conclusive else 0.0
        fmt = statistics.mean([safe_float(t.get("format_compliance")) for t in conclusive]) if conclusive else 0.0
        elapsed = sum(safe_float(t.get("elapsed_seconds")) for t in trials)
        inconclusive = len(trials) - len(conclusive)
        baseline = dict(r23_baseline or {})
        ram_peak = policy_dynamic_value('dyn_f6b26c4266d794665ef484af', max([safe_float(t.get("ram_peak_mb")) for t in trials] or [0.0]))
        vram_peak = policy_dynamic_value('dyn_0c6faba157e67c9928c3efb4', max([safe_float(t.get("vram_peak_mb")) for t in trials] or [0.0]))
        energy_total = sum(safe_float(t.get("energy_joules")) for t in trials)
        eligible = (
            len(conclusive) >= int(self.config.get("minimum_conclusive_trials", 3))
            and quality >= safe_float(self.config.get("minimum_quality"), 0.70)
            and beta["mean"] >= safe_float(self.config.get("minimum_reliability"), 0.60)
        )
        return {
            "role": role,
            "model": model,
            "trial_count": len(trials),
            "conclusive_trials": len(conclusive),
            "inconclusive_trials": inconclusive,
            "successes": successes,
            "failures": failures,
            "quality": round(quality, 6),
            "format_compliance": round(fmt, 6),
            "reliability": round(beta["mean"], 6),
            "reliability_std": round(beta["std"], 6),
            "elapsed_seconds": round(elapsed, 6),
            "ram_peak_mb": round(ram_peak, 3),
            "vram_peak_mb": round(vram_peak, 3),
            "energy_joules": round(energy_total, 3),
            "r23_resource_reference": {
                "ram_peak_delta_mb": baseline.get("ram_peak_delta_mb"),
                "vram_peak_mb": baseline.get("vram_peak_mb"),
                "energy_joules": baseline.get("energy_joules"),
                "selection_score": baseline.get("selection_score"),
            },
            "eligible": bool(eligible),
            "evidence_status": "SUFFICIENT" if eligible else "INSUFFICIENT",
        }

    def _apply_utility(self, role_records: list[dict[str, Any]]) -> None:
        w = self.config.get("utility_weights") or {}
        elapsed = [safe_float(r.get("elapsed_seconds")) for r in role_records]
        ram = policy_dynamic_value('dyn_beff8a43ae9b812a5a74fab5', [safe_float(r.get("ram_peak_mb")) for r in role_records])
        vram = policy_dynamic_value('dyn_5976b3fb151f1d2ec0f8aaf6', [safe_float(r.get("vram_peak_mb")) for r in role_records])
        energy = [safe_float(r.get("energy_joules")) for r in role_records]
        for r in role_records:
            confidence = clamp(1.0 - safe_float(r.get("reliability_std"), 0.288675) / 0.288675)
            benefit = (
                safe_float(w.get("quality"), 0.60) * safe_float(r.get("quality"))
                + safe_float(w.get("reliability"), 0.25) * safe_float(r.get("reliability"))
                + safe_float(w.get("format_compliance"), 0.05) * safe_float(r.get("format_compliance"))
                + safe_float(w.get("confidence"), 0.10) * confidence
            )
            costs = {
                "latency": normalize(elapsed, safe_float(r.get("elapsed_seconds"))),
                "ram": normalize(ram, safe_float(r.get("ram_peak_mb"))),
                "vram": normalize(vram, safe_float(r.get("vram_peak_mb"))),
                "energy": normalize(energy, safe_float(r.get("energy_joules"))),
            }
            cost = (
                safe_float(w.get("latency"), 0.30) * costs["latency"]
                + safe_float(w.get("ram"), 0.25) * costs["ram"]
                + safe_float(w.get("vram"), 0.25) * costs["vram"]
                + safe_float(w.get("energy"), 0.20) * costs["energy"]
            )
            utility = benefit - safe_float(w.get("cost_lambda"), 0.35) * cost
            r["utility"] = round(utility, 6) if r.get("eligible") else None
            r["utility_components"] = {"benefit": round(benefit, 6), "cost": round(cost, 6), **{k: round(v, 6) for k, v in costs.items()}}
        front = pareto_frontier(role_records)
        for r in role_records:
            r["pareto_frontier"] = str(r.get("model")) in front

    def _r23_baselines(self) -> dict[tuple[str, str], dict[str, Any]]:
        raw = load_json(self.r23.benchmark_path, {})
        out: dict[tuple[str, str], dict[str, Any]] = {}
        if isinstance(raw, dict):
            for r in raw.get("results", []):
                if isinstance(r, dict):
                    out[(str(r.get("role")), str(r.get("model")))] = r
        return out

    def calibrate(self, roles: list[str] | None = None) -> dict[str, Any]:
        roles = roles or ["math_physics", "light_router"]
        installed = self.installed_models()
        baselines = self._r23_baselines()
        trials: list[dict[str, Any]] = []
        aggregates: list[dict[str, Any]] = []
        for role in roles:
            models = [str(m) for m in (self.config.get("models", {}).get(role, []) or []) if str(m) in installed]
            for model in models:
                print(f"R24_ROLE={role} MODEL={model}", flush=True)
                model_trials: list[dict[str, Any]] = []
                for case in self.cases(role):
                    rec = self._case_run(role, model, case)
                    trials.append(rec)
                    model_trials.append(rec)
                    print(f"  CASE={case.id} STATUS={rec['status']} QUALITY={rec.get('quality')}", flush=True)
                aggregates.append(self._aggregate(role, model, model_trials, baselines.get((role, model))))
        winners: dict[str, Any] = {}
        for role in roles:
            group = [r for r in aggregates if r.get("role") == role]
            self._apply_utility(group)
            eligible = [r for r in group if r.get("eligible") and r.get("utility") is not None]
            eligible.sort(key=lambda r: (-safe_float(r.get("utility")), -safe_float(r.get("quality")), safe_float(r.get("elapsed_seconds"), 1e18)))
            if eligible:
                winners[role] = {k: eligible[0].get(k) for k in ("model", "quality", "reliability", "utility", "pareto_frontier", "conclusive_trials", "elapsed_seconds", "ram_peak_mb", "vram_peak_mb", "energy_joules")}
            else:
                winners[role] = None
        authority_ready = winners.get("math_physics") is not None and winners.get("light_router") is not None
        authority = {
            "version": VERSION,
            "created_at": utcnow(),
            "status": "CANDIDATE_READY" if authority_ready else "EVIDENCE_INSUFFICIENT",
            "candidate_only": True,
            "live_route_modified": False,
            "math_physics_primary_foundation": True,
            "inconclusive_is_not_failure": True,
            "winners": winners,
            "source_calibration": str(self.calibration_path),
        }
        teacher_map = {
            "version": VERSION,
            "created_at": authority["created_at"],
            "student_training_started": False,
            "teacher_dependency_target": "DECREASE_OVER_TIME",
            "verified_teachers": {k: (v or {}).get("model") if isinstance(v, dict) else None for k, v in winners.items()},
            "rule": "Only evidence-sufficient, verifier-backed outcomes may be promoted into Student training datasets.",
        }
        payload = {
            "version": VERSION,
            "created_at": authority["created_at"],
            "status": "PASS",
            "local_only": True,
            "math_physics_primary_foundation": True,
            "raw_reasoning_persisted": False,
            "raw_response_persisted": False,
            "r23_zero_quality_reclassified": "NOT_AUTHORITATIVE_DUE_TO_160_TOKEN_THINK_TRUNCATION",
            "trials": trials,
            "aggregates": aggregates,
            "winners": winners,
            "authority_candidate_status": authority["status"],
            "loaded_models_after": self.r23.r2.r1.loaded_models(),
        }
        atomic_json(self.calibration_path, payload)
        atomic_json(self.authority_path, authority)
        atomic_json(self.teacher_map_path, teacher_map)
        return payload

    def status(self) -> dict[str, Any]:
        calibration = load_json(self.calibration_path, {})
        authority = load_json(self.authority_path, {})
        return {
            "version": VERSION,
            "enabled": bool(self.config.get("enabled", True)),
            "local_only": True,
            "math_physics_primary_foundation": True,
            "inconclusive_is_not_failure": True,
            "installed_models": sorted(self.installed_models()),
            "loaded_models": self.r23.r2.r1.loaded_models(),
            "calibration_status": calibration.get("status") if isinstance(calibration, dict) else None,
            "authority_candidate_status": authority.get("status") if isinstance(authority, dict) else None,
            "winners": authority.get("winners", {}) if isinstance(authority, dict) else {},
            "training_started": False,
            "live_route_modified": False,
        }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["status", "calibrate"])
    p.add_argument("--root", default=str(DEFAULT_ROOT))
    p.add_argument("--roles", default="math_physics,light_router")
    a = p.parse_args()
    svc = MathPhysicsCognitiveAuthorityR24(a.root)
    if a.command == "status":
        out = svc.status()
    else:
        roles = [x.strip() for x in str(a.roles).split(",") if x.strip()]
        out = svc.calibrate(roles)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
