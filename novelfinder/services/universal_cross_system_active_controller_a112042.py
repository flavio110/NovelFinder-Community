from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import functools
import inspect
import json
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

VERSION = "A1.12.0.4.4-universal-adaptive-efficiency-math-discovery"
DOMAINS = (
    "research", "translation", "vision_ocr", "audio_asr", "tts_dubbing",
    "semantic", "agents", "media", "adult_media",
)
ALPHA = 0.20
BASELINE_ALPHA = 0.05
SURPRISE_ALPHA = 0.12
LAW_FORGETTING = 0.995
MAX_LIMIT = policy_site_value('legacy.novelfinder.services.universal_cross_system_active_controller_a112042.MAX_LIMIT.L22', 'site_02a6e5be164f69c0ae77b233')
MIN_LIMIT = policy_site_value('legacy.novelfinder.services.universal_cross_system_active_controller_a112042.MIN_LIMIT.L23', 'site_049f910e629673d8af30dca5')
EVAL_CALLS = 4
PROMOTE_MARGIN = 0.02
REVERT_MARGIN = 0.05
EPS = 1e-9
_LOCK = threading.RLock()
_COND = threading.Condition(_LOCK)
_TLS = threading.local()


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(v)))


def delta_state_update(previous: float, observation: float, decay: float = 0.98, learning_rate: float = 0.20) -> dict[str, float]:
    """KDA-inspired scalar delta memory: decay prior state, then correct prediction error."""
    previous = float(previous)
    observation = float(observation)
    decay = _clamp(decay)
    learning_rate = _clamp(learning_rate)
    predicted = decay * previous
    error = observation - predicted
    updated = predicted + learning_rate * error
    return {"state": updated, "predicted": predicted, "error": error}


def channel_wise_delta(previous: Mapping[str, float], observation: Mapping[str, float], decays: Mapping[str, float], learning_rates: Mapping[str, float] | None = None) -> dict[str, dict[str, float]]:
    learning_rates = learning_rates or {}
    out: dict[str, dict[str, float]] = {}
    for key, value in observation.items():
        out[key] = delta_state_update(
            float(previous.get(key, 0.0)),
            float(value),
            float(decays.get(key, 0.98)),
            float(learning_rates.get(key, 0.20)),
        )
    return out


def prediction_surprise(observed: float, predicted: float, scale: float) -> float:
    return math.log1p(abs(float(observed) - float(predicted)) / max(abs(float(scale)), EPS))


def operational_intensity(operations: float, bytes_moved: float) -> float:
    return max(0.0, float(operations)) / max(float(bytes_moved), EPS)


def roofline_bound(operations: float, bytes_moved: float, peak_ops_per_s: float, memory_bw_bytes_per_s: float) -> dict[str, float | str]:
    intensity = operational_intensity(operations, bytes_moved)
    memory_bound_perf = max(0.0, float(memory_bw_bytes_per_s)) * intensity
    attainable = min(max(0.0, float(peak_ops_per_s)), memory_bound_perf)
    boundary = max(0.0, float(peak_ops_per_s)) / max(float(memory_bw_bytes_per_s), EPS)
    return {
        "operational_intensity": intensity,
        "attainable_ops_per_s": attainable,
        "ridge_intensity": boundary,
        "bound": "COMPUTE" if intensity >= boundary else "MEMORY",
    }


def memory_movement_cost(bytes_moved: float, relative_distance: float = 1.0) -> float:
    return max(0.0, float(bytes_moved)) * max(0.0, float(relative_distance))


def energy_delay_product(power_w: float, seconds: float) -> dict[str, float]:
    e = max(0.0, float(power_w)) * max(0.0, float(seconds))
    return {"energy_j": e, "edp": e * max(0.0, float(seconds))}


def dynamic_power_proxy(capacitance: float, voltage: float, frequency_hz: float, activity: float = 1.0) -> float:
    return max(0.0, float(activity)) * max(0.0, float(capacitance)) * max(0.0, float(voltage)) ** 2 * max(0.0, float(frequency_hz))


def thermal_rc_step(temp_c: float, ambient_c: float, power_w: float, r_th_c_per_w: float, c_th_j_per_c: float, dt_s: float) -> float:
    temp_c = float(temp_c)
    ambient_c = float(ambient_c)
    r_th = max(float(r_th_c_per_w), EPS)
    c_th = max(float(c_th_j_per_c), EPS)
    dt = max(0.0, float(dt_s))
    dtdt = (max(0.0, float(power_w)) - (temp_c - ambient_c) / r_th) / c_th
    return temp_c + dt * dtdt


def rate_distortion(rate_cost: float, distortion: float, lam: float = 1.0) -> float:
    return max(0.0, float(rate_cost)) + max(0.0, float(lam)) * max(0.0, float(distortion))


def information_bottleneck_proxy(compressed_information: float, relevant_information: float, beta: float = 1.0) -> float:
    return max(0.0, float(compressed_information)) - max(0.0, float(beta)) * max(0.0, float(relevant_information))


def minimum_description_length(program_cost: float, residual_cost: float) -> float:
    return max(0.0, float(program_cost)) + max(0.0, float(residual_cost))


def intelligence_utility_ratio(quality_gain: float, knowledge_gain: float, reusable_gain: float, *, energy: float = 0.0, latency: float = 0.0, memory: float = 0.0, io: float = 0.0, code_complexity: float = 0.0) -> float:
    numerator = max(0.0, float(quality_gain)) + max(0.0, float(knowledge_gain)) + max(0.0, float(reusable_gain))
    denominator = max(EPS, max(0.0, float(energy)) + max(0.0, float(latency)) + max(0.0, float(memory)) + max(0.0, float(io)) + max(0.0, float(code_complexity)))
    return numerator / denominator


def adaptive_top_k(difficulty: float, uncertainty: float, surprise: float, max_k: int, min_k: int = 1) -> int:
    max_k = max(1, int(max_k))
    min_k = max(1, min(int(min_k), max_k))
    pressure = _clamp(0.40 * _clamp(difficulty) + 0.35 * _clamp(uncertainty) + 0.25 * _clamp(surprise))
    return min_k + int(math.ceil((max_k - min_k) * pressure - 1e-12))


def sparse_capability_route(candidates: Sequence[Mapping[str, Any]], *, difficulty: float = 0.5, uncertainty: float = 0.5, surprise: float = 0.0, max_k: int = 8) -> dict[str, Any]:
    scored = []
    for row in candidates:
        compatibility = _clamp(float(row.get("compatibility", 0.0)))
        gain = _clamp(float(row.get("expected_gain", 0.0)))
        reliability = _clamp(float(row.get("reliability", 0.5)))
        information = _clamp(float(row.get("information_gain", 0.0)))
        cost = max(0.0, float(row.get("cost", 0.0)))
        score = 0.30 * compatibility + 0.25 * gain + 0.20 * reliability + 0.15 * information - 0.10 * min(1.0, cost)
        scored.append((score, dict(row)))
    scored.sort(key=lambda x: x[0], reverse=True)
    k = min(len(scored), adaptive_top_k(difficulty, uncertainty, surprise, max_k=max_k)) if scored else 0
    return {
        "k": k,
        "selected": [dict(row, route_score=score) for score, row in scored[:k]],
        "available_not_selected": max(0, len(scored) - k),
        "semantics": "SPARSE_PER_TASK_ACTIVATION_NOT_SYSTEM_DISABLE",
    }


def adaptive_precision(sensitivity: float, risk: float, memory_pressure: float) -> str:
    sensitivity = _clamp(sensitivity)
    risk = _clamp(risk)
    memory_pressure = _clamp(memory_pressure)
    critical = max(sensitivity, risk)
    if critical >= 0.80:
        return "FP16_OR_HIGHER"
    if critical >= 0.50:
        return "INT8_OR_FP16"
    if memory_pressure >= 0.70:
        return "INT4_OR_INT8_IF_VALIDATED"
    return "INT8_PREFERRED_IF_VALIDATED"


def adaptive_batch_chunk(memory_pressure: float, queue_pressure: float, compute_pressure: float, current: int, min_value: int = 1, max_value: int = 64) -> int:
    current = max(min_value, min(max_value, int(current)))
    stress = 0.45 * _clamp(memory_pressure) + 0.25 * _clamp(compute_pressure) - 0.30 * _clamp(queue_pressure)
    if stress >= 0.35:
        return max(min_value, current // 2)
    if stress <= -0.10 and queue_pressure >= 0.30:
        return min(max_value, current + max(1, current // 4))
    return current


def resource_lagrangian(quality_loss: float, latency: float, memory: float, energy: float, io: float, *, l_quality: float = 1.0, l_latency: float = 1.0, l_memory: float = 1.0, l_energy: float = 1.0, l_io: float = 1.0) -> float:
    return (
        max(0.0, l_quality) * max(0.0, quality_loss)
        + max(0.0, l_latency) * max(0.0, latency)
        + max(0.0, l_memory) * max(0.0, memory)
        + max(0.0, l_energy) * max(0.0, energy)
        + max(0.0, l_io) * max(0.0, io)
    )


def resource_choice(*, operations: float, bytes_moved: float, cpu_peak: float, cpu_bw: float, gpu_peak: float | None = None, gpu_bw: float | None = None, transfer_bytes: float = 0.0, transfer_bw: float = 1.0) -> dict[str, Any]:
    cpu = policy_dynamic_value('dyn_2981c4d670c7ed87e46f8cec', roofline_bound(operations, bytes_moved, cpu_peak, cpu_bw))
    cpu_time = policy_dynamic_value('dyn_65da67c23dc9f1e83090b895', max(0.0, operations) / max(float(cpu["attainable_ops_per_s"]), EPS))
    result: dict[str, Any] = {"cpu": cpu, "cpu_time_proxy_s": cpu_time, "recommended": "CPU"}
    if gpu_peak is not None and gpu_bw is not None:
        gpu = policy_dynamic_value('dyn_14f341567d121d0a740b25a6', roofline_bound(operations, bytes_moved, gpu_peak, gpu_bw))
        gpu_time = policy_dynamic_value('dyn_abbcd8cfed9816a5e6d49b61', max(0.0, operations) / max(float(gpu["attainable_ops_per_s"]), EPS) + max(0.0, transfer_bytes) / max(float(transfer_bw), EPS))
        result.update({"gpu": gpu, "gpu_time_proxy_s": gpu_time})
        if gpu_time < policy_dynamic_value('dyn_dbc3face31e3a9eea9c155da', cpu_time):
            result["recommended"] = "GPU"
    return result


def speculative_verification_value(proposals: int, verifier_cost: float, proposer_cost: float, serial_verifier_cost: float) -> float:
    proposals = max(1, int(proposals))
    speculative = proposals * max(0.0, proposer_cost) + max(0.0, verifier_cost)
    serial = proposals * max(0.0, serial_verifier_cost)
    return serial - speculative


def multi_action_plan_value(expected_gains: Sequence[float], expected_costs: Sequence[float], gamma: float = 0.95) -> float:
    total = 0.0
    for i, gain in enumerate(expected_gains):
        cost = expected_costs[i] if i < len(expected_costs) else 0.0
        total += (max(0.0, float(gamma)) ** i) * (float(gain) - float(cost))
    return total


def _rls_update(theta: list[float], covariance: list[list[float]], x: list[float], y: float, forgetting: float = LAW_FORGETTING) -> tuple[list[float], list[list[float]], float]:
    """Numerically bounded RLS with automatic recovery from divergent legacy state."""
    n = len(x); cap = policy_site_value('legacy.novelfinder.services.universal_cross_system_active_controller_a112042.cap.L215', 'site_80433bff86b1f23bbf9a3bc0')
    valid = (len(theta) == n and len(covariance) == n and all(len(row) == n for row in covariance))
    values = [*theta, *(v for row in covariance for v in row), *x, float(y)] if valid else []
    if (not valid) or (not all(math.isfinite(float(v)) for v in values)) or max((abs(float(v)) for v in values), default=0.0) > cap:
        theta = [0.0] * n
        covariance = [[100.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    x = [max(-32.0, min(32.0, float(v))) for v in x]
    p = [[max(-cap, min(cap, 0.5 * (float(covariance[i][j]) + float(covariance[j][i])))) for j in range(n)] for i in range(n)]
    px = [sum(p[i][j] * x[j] for j in range(n)) for i in range(n)]
    den = max(float(forgetting), 0.90) + sum(x[i] * px[i] for i in range(n))
    if (not math.isfinite(den)) or den <= EPS:
        p = [[100.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
        px = [sum(p[i][j] * x[j] for j in range(n)) for i in range(n)]
        den = max(float(forgetting), 0.90) + sum(x[i] * px[i] for i in range(n))
    gain = [max(-10.0, min(10.0, v / den)) for v in px]
    prediction = sum(float(theta[i]) * x[i] for i in range(n)); error = max(-cap, min(cap, float(y) - prediction))
    theta_new = [max(-cap, min(cap, float(theta[i]) + gain[i] * error)) for i in range(n)]
    xp = [sum(x[k] * p[k][j] for k in range(n)) for j in range(n)]
    raw = [[(p[i][j] - gain[i] * xp[j]) / max(float(forgetting), 0.90) for j in range(n)] for i in range(n)]
    diag = [max(EPS, min(cap, float(raw[i][i]))) for i in range(n)]
    p_new=[]
    for i in range(n):
        row=[]
        for j in range(n):
            if i == j: row.append(diag[i])
            else:
                bound=0.999*math.sqrt(diag[i]*diag[j]);sym=0.5*(raw[i][j]+raw[j][i]);row.append(max(-bound,min(bound,sym)))
        p_new.append(row)
    return theta_new, p_new, error


def _default_law() -> dict[str, Any]:
    n = 4
    return {
        "theta": [0.0] * n,
        "covariance": [[100.0 if i == j else 0.0 for j in range(n)] for i in range(n)],
        "samples": 0,
        "error_ewma": None,
        "expression": "latency_ratio ~= theta0 + theta1*log1p(input_kb) + theta2*limit + theta3*wait_pressure",
    }


def _blank() -> dict[str, Any]:
    return {
        "active": 0,
        "limit": 1,
        "calls": 0,
        "success": 0,
        "fail": 0,
        "ewma_latency_ms": None,
        "ewma_wait_ms": 0.0,
        "baseline_latency_ms": None,
        "failure_posterior": 0.5,
        "energy": None,
        "last_energy": None,
        "last_action": "INIT",
        "prior_limit": 1,
        "action_start_calls": None,
        "action_start_energy": None,
        "promotions": 0,
        "reversions": 0,
        "execution_enabled": True,
        "adaptation_mode": "KEEP_USE_ADAPT_COMBINE",
        "input_kb_ewma": 0.0,
        "output_kb_ewma": 0.0,
        "delta_memory": {},
        "surprise_ewma": 0.0,
        "surprise_var_ewma": 0.0,
        "compute_tier": "FAST",
        "law": _default_law(),
        "stability_energy_semantics": "LYAPUNOV_LIKE_PROXY_NOT_JOULES",
    }


_RUNTIME = {d: _blank() for d in DOMAINS}
_GRAPH: dict[str, dict[str, int]] = {}


def _root() -> Path:
    return derive_project_root()


def _state_path() -> Path:
    return _root() / "data" / "learning" / "universal_cross_system_active_state_a112042.json"


def _safe_load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _atomic_write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _hydrate() -> None:
    doc = _safe_load(_state_path())
    domains = doc.get("domains") if isinstance(doc.get("domains"), dict) else {}
    for domain in DOMAINS:
        old = domains.get(domain) if isinstance(domains.get(domain), dict) else {}
        for key in _RUNTIME[domain]:
            if key in old and key != "active":
                _RUNTIME[domain][key] = old[key]
        if not isinstance(_RUNTIME[domain].get("law"), dict):
            _RUNTIME[domain]["law"] = _default_law()
        _RUNTIME[domain]["active"] = 0
        _RUNTIME[domain]["execution_enabled"] = True
        _RUNTIME[domain]["adaptation_mode"] = "KEEP_USE_ADAPT_COMBINE"
    graph = doc.get("graph") if isinstance(doc.get("graph"), dict) else {}
    for parent, row in graph.items():
        if parent in DOMAINS and isinstance(row, dict):
            _GRAPH[parent] = {
                child: int(count)
                for child, count in row.items()
                if child in DOMAINS and parent != child and isinstance(count, (int, float)) and count >= 0
            }


_hydrate()


def _persist(domain: str | None = None, force: bool = False) -> None:
    if domain and not force and int(_RUNTIME[domain]["calls"]) % 4:
        return
    path = _state_path()
    doc = _safe_load(path)
    doc["version"] = VERSION
    doc["updated_at_unix"] = time.time()
    doc["preserve_capability_until_supersession_proven"] = True
    doc["disable_domains_allowed"] = False
    doc["sparse_activation_semantics"] = "PER_TASK_SELECTION_ONLY"
    dd = doc.setdefault("domains", {})
    if domain:
        dd[domain] = dict(_RUNTIME[domain])
    else:
        for d in DOMAINS:
            dd[d] = dict(_RUNTIME[d])
    doc["graph"] = {a: dict(row) for a, row in _GRAPH.items()}
    doc["graph_semantics"] = "nested_runtime_calls_only_no_raw_content"
    try:
        _atomic_write(path, doc)
    except Exception:
        pass


def _stack() -> list[str]:
    stack = getattr(_TLS, "stack", None)
    if stack is None:
        stack = []
        _TLS.stack = stack
    return stack


def _record_edge(parent: str, child: str) -> None:
    if parent == child or parent not in DOMAINS or child not in DOMAINS:
        return
    row = _GRAPH.setdefault(parent, {})
    row[child] = int(row.get(child, 0)) + 1


def _size_proxy(value: Any, depth: int = 0) -> int:
    if depth > 2:
        return 0
    if value is None or isinstance(value, (bool, int, float)):
        return 8
    if isinstance(value, str):
        return len(value.encode("utf-8", errors="ignore"))
    if isinstance(value, (bytes, bytearray, memoryview)):
        return len(value)
    if isinstance(value, Path):
        try:
            return int(value.stat().st_size) if value.is_file() else len(str(value))
        except Exception:
            return len(str(value))
    if isinstance(value, Mapping):
        total = 0
        for i, (k, v) in enumerate(value.items()):
            if i >= 32:
                break
            total += _size_proxy(k, depth + 1) + _size_proxy(v, depth + 1)
        return total
    if isinstance(value, (list, tuple, set, frozenset)):
        total = 0
        for i, item in enumerate(value):
            if i >= 32:
                break
            total += _size_proxy(item, depth + 1)
        return total
    return 0


def _enter(domain: str) -> float:
    if domain not in _RUNTIME:
        return 0.0
    t0 = time.perf_counter()
    with _COND:
        while _RUNTIME[domain]["active"] >= max(MIN_LIMIT, int(_RUNTIME[domain]["limit"])):
            _COND.wait(timeout=0.25)
        stack = _stack()
        parent = stack[-1] if stack else None
        if parent:
            _record_edge(parent, domain)
        stack.append(domain)
        _RUNTIME[domain]["active"] += 1
    return (time.perf_counter() - t0) * 1000.0


def _finish_stack(domain: str) -> None:
    stack = _stack()
    if stack and stack[-1] == domain:
        stack.pop()
    elif domain in stack:
        stack.remove(domain)


def _energy(s: Mapping[str, Any]) -> float:
    fail_p = float(s.get("failure_posterior") or 0.5)
    latency = float(s.get("ewma_latency_ms") or 0.0)
    baseline = float(s.get("baseline_latency_ms") or latency or 1.0)
    wait = float(s.get("ewma_wait_ms") or 0.0)
    ratio = min(2.0, max(0.0, latency / max(baseline, EPS)))
    pressure = min(1.0, max(0.0, wait / max(wait + latency, EPS)))
    return 0.45 * fail_p + 0.35 * (ratio / 2.0) + 0.20 * pressure


def _evaluate_pending(s: dict[str, Any]) -> None:
    start = s.get("action_start_calls")
    before = s.get("action_start_energy")
    if start is None or before is None:
        return
    if int(s["calls"]) - int(start) < EVAL_CALLS:
        return
    now = float(s.get("energy") or 0.0)
    before = float(before)
    if now <= before - PROMOTE_MARGIN:
        s["promotions"] = int(s.get("promotions") or 0) + 1
        s["last_action"] = "PROMOTE_ADAPTATION"
    elif now >= before + REVERT_MARGIN:
        s["limit"] = max(MIN_LIMIT, min(MAX_LIMIT, int(s.get("prior_limit") or 1)))
        s["reversions"] = int(s.get("reversions") or 0) + 1
        s["last_action"] = "REVERT_PARAMETER_KEEP_SYSTEM"
    else:
        s["last_action"] = "KEEP_ADAPTATION_LEARNING"
    s["action_start_calls"] = None
    s["action_start_energy"] = None


def _propose(s: dict[str, Any], ok: bool) -> None:
    if s.get("action_start_calls") is not None:
        return
    fail_p = float(s.get("failure_posterior") or 0.5)
    wait = float(s.get("ewma_wait_ms") or 0.0)
    latency = float(s.get("ewma_latency_ms") or 0.0)
    pressure = wait / max(wait + latency, EPS)
    old = max(MIN_LIMIT, int(s.get("limit") or 1))
    new = old
    if (not ok) or fail_p >= 0.30:
        new = max(MIN_LIMIT, old // 2)
    elif int(s["calls"]) >= 8 and int(s["calls"]) % 8 == 0 and fail_p < 0.10 and pressure >= 0.08:
        new = min(MAX_LIMIT, old + 1)
    if new != old:
        s["prior_limit"] = old
        s["limit"] = new
        s["action_start_calls"] = int(s["calls"])
        s["action_start_energy"] = float(s.get("energy") or 0.0)
        s["last_action"] = f"ADAPT_LIMIT_{old}_TO_{new}"


def _update_delta_and_law(s: dict[str, Any], elapsed_ms: float, input_kb: float, output_kb: float) -> None:
    baseline = float(s.get("baseline_latency_ms") or elapsed_ms or 1.0)
    latency_ratio = elapsed_ms / max(baseline, EPS)
    wait = float(s.get("ewma_wait_ms") or 0.0)
    latency = float(s.get("ewma_latency_ms") or elapsed_ms or 0.0)
    wait_pressure = wait / max(wait + latency, EPS)
    observed = {
        "latency_ratio": latency_ratio,
        "failure_posterior": float(s.get("failure_posterior") or 0.5),
        "wait_pressure": wait_pressure,
        "input_kb_log": math.log1p(max(0.0, input_kb)),
    }
    previous = s.get("delta_memory") if isinstance(s.get("delta_memory"), dict) else {}
    decays = {"latency_ratio": 0.90, "failure_posterior": 0.97, "wait_pressure": 0.75, "input_kb_log": 0.98}
    updates = channel_wise_delta(previous, observed, decays, {k: 0.20 for k in observed})
    s["delta_memory"] = {k: row["state"] for k, row in updates.items()}
    local_surprise = max(prediction_surprise(row["state"], row["predicted"], max(abs(row["predicted"]), 1.0)) for row in updates.values())
    old_mean = float(s.get("surprise_ewma") or 0.0)
    new_mean = SURPRISE_ALPHA * local_surprise + (1.0 - SURPRISE_ALPHA) * old_mean
    old_var = float(s.get("surprise_var_ewma") or 0.0)
    new_var = SURPRISE_ALPHA * (local_surprise - old_mean) ** 2 + (1.0 - SURPRISE_ALPHA) * old_var
    s["surprise_ewma"] = new_mean
    s["surprise_var_ewma"] = new_var
    z = (local_surprise - new_mean) / max(math.sqrt(new_var), 0.05)
    uncertainty = min(1.0, math.sqrt(max(0.0, float(s.get("failure_posterior") or 0.5) * (1.0 - float(s.get("failure_posterior") or 0.5)))))
    if z < 0.5 and uncertainty < 0.30:
        s["compute_tier"] = "FAST"
    elif z < 2.0 and uncertainty < 0.60:
        s["compute_tier"] = "MEDIUM"
    else:
        s["compute_tier"] = "DEEP"
    law = s.get("law") if isinstance(s.get("law"), dict) else _default_law()
    theta = list(law.get("theta") or [])
    covariance = list(law.get("covariance") or [])
    x = [1.0, math.log1p(max(0.0, input_kb)), float(s.get("limit") or 1), wait_pressure]
    theta, covariance, error = _rls_update(theta, covariance, x, latency_ratio)
    law["theta"] = theta
    law["covariance"] = covariance
    law["samples"] = int(law.get("samples") or 0) + 1
    old_err = law.get("error_ewma")
    law["error_ewma"] = abs(error) if old_err is None else ALPHA * abs(error) + (1.0 - ALPHA) * float(old_err)
    law["last_prediction_error"] = error
    law["last_input"] = {"log1p_input_kb": x[1], "limit": x[2], "wait_pressure": x[3]}
    s["law"] = law
    s["input_kb_ewma"] = ALPHA * input_kb + (1.0 - ALPHA) * float(s.get("input_kb_ewma") or 0.0)
    s["output_kb_ewma"] = ALPHA * output_kb + (1.0 - ALPHA) * float(s.get("output_kb_ewma") or 0.0)


def _leave(domain: str, elapsed_ms: float, wait_ms: float, ok: bool, input_kb: float = 0.0, output_kb: float = 0.0) -> None:
    if domain not in _RUNTIME:
        return
    with _COND:
        s = _RUNTIME[domain]
        s["active"] = max(0, int(s["active"]) - 1)
        s["calls"] = int(s["calls"]) + 1
        s["success"] = int(s["success"]) + (1 if ok else 0)
        s["fail"] = int(s["fail"]) + (0 if ok else 1)
        old = s.get("ewma_latency_ms")
        s["ewma_latency_ms"] = elapsed_ms if old is None else ALPHA * elapsed_ms + (1 - ALPHA) * float(old)
        old_wait = float(s.get("ewma_wait_ms") or 0.0)
        s["ewma_wait_ms"] = ALPHA * wait_ms + (1 - ALPHA) * old_wait
        if ok:
            baseline = s.get("baseline_latency_ms")
            s["baseline_latency_ms"] = elapsed_ms if baseline is None else BASELINE_ALPHA * elapsed_ms + (1 - BASELINE_ALPHA) * float(baseline)
        s["failure_posterior"] = (int(s["fail"]) + 1) / (int(s["calls"]) + 2)
        s["last_energy"] = s.get("energy")
        s["energy"] = _energy(s)
        s["execution_enabled"] = True
        s["adaptation_mode"] = "KEEP_USE_ADAPT_COMBINE"
        _update_delta_and_law(s, elapsed_ms, input_kb, output_kb)
        _evaluate_pending(s)
        _propose(s, ok)
        _finish_stack(domain)
        _persist(domain, force=(not ok or s["last_action"] != "KEEP_ADAPTATION_LEARNING" or s["compute_tier"] == "DEEP"))
        _COND.notify_all()


def active_domain_control(domain: str):
    if domain not in DOMAINS:
        raise ValueError("unknown_domain:" + str(domain))

    def decorate(fn):
        if getattr(fn, "__a112044_domain__", None) == domain:
            return fn
        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def aw(*args, **kwargs):
                input_kb = _size_proxy(args) / 1024.0 + _size_proxy(kwargs) / 1024.0
                wait = _enter(domain)
                started = time.perf_counter()
                ok = False
                output_kb = 0.0
                try:
                    out = await fn(*args, **kwargs)
                    output_kb = _size_proxy(out) / 1024.0
                    ok = True
                    return out
                finally:
                    _leave(domain, (time.perf_counter() - started) * 1000.0, wait, ok, input_kb, output_kb)
            aw.__a112042_domain__ = domain
            aw.__a112043_domain__ = domain
            aw.__a112044_domain__ = domain
            return aw

        @functools.wraps(fn)
        def sw(*args, **kwargs):
            input_kb = _size_proxy(args) / 1024.0 + _size_proxy(kwargs) / 1024.0
            wait = _enter(domain)
            started = time.perf_counter()
            ok = False
            output_kb = 0.0
            try:
                out = fn(*args, **kwargs)
                output_kb = _size_proxy(out) / 1024.0
                ok = True
                return out
            finally:
                _leave(domain, (time.perf_counter() - started) * 1000.0, wait, ok, input_kb, output_kb)
        sw.__a112042_domain__ = domain
        sw.__a112043_domain__ = domain
        sw.__a112044_domain__ = domain
        return sw

    return decorate


def runtime_state() -> dict[str, dict[str, Any]]:
    with _LOCK:
        return {k: dict(v) for k, v in _RUNTIME.items()}


def cross_system_graph() -> dict[str, dict[str, dict[str, float | int]]]:
    with _LOCK:
        out: dict[str, dict[str, dict[str, float | int]]] = {}
        for parent, row in _GRAPH.items():
            total = sum(max(0, int(v)) for v in row.values())
            out[parent] = {
                child: {"count": int(count), "weight": (float(count) / total if total else 0.0)}
                for child, count in row.items()
            }
        return out


def diffused_energy() -> dict[str, float]:
    with _LOCK:
        energy = {d: float(_RUNTIME[d].get("energy") or 0.0) for d in DOMAINS}
        graph = cross_system_graph()
        out: dict[str, float] = {}
        for domain in DOMAINS:
            inbound = []
            for parent, row in graph.items():
                if domain in row:
                    inbound.append(energy[parent] * float(row[domain]["weight"]))
            out[domain] = 0.85 * energy[domain] + 0.15 * (sum(inbound) / len(inbound) if inbound else 0.0)
        return out


def evaluate_supersession(old_metrics: Mapping[str, Any], new_metrics: Mapping[str, Any], *, samples: int, context_coverage: float, old_unique_capability: bool, rollback_available: bool, references_remaining: int = 0) -> dict[str, Any]:
    """Decide lifecycle only. This function never deletes source itself."""
    def m(row: Mapping[str, Any], key: str, default: float = 0.0) -> float:
        try:
            return float(row.get(key, default))
        except Exception:
            return default
    old_quality = m(old_metrics, "quality")
    new_quality = m(new_metrics, "quality")
    old_latency = max(EPS, m(old_metrics, "latency", 1.0))
    new_latency = max(EPS, m(new_metrics, "latency", 1.0))
    old_memory = max(EPS, m(old_metrics, "memory", 1.0))
    new_memory = max(EPS, m(new_metrics, "memory", 1.0))
    old_code = max(EPS, m(old_metrics, "code_size", 1.0))
    new_code = max(EPS, m(new_metrics, "code_size", 1.0))
    old_reliability = _clamp(m(old_metrics, "reliability", 0.5))
    new_reliability = _clamp(m(new_metrics, "reliability", 0.5))
    dominates = (
        new_quality >= old_quality
        and new_reliability >= old_reliability
        and new_latency <= old_latency
        and new_memory <= old_memory
        and new_code <= old_code
        and (
            new_quality > old_quality
            or new_reliability > old_reliability
            or new_latency < old_latency
            or new_memory < old_memory
            or new_code < old_code
        )
    )
    if old_unique_capability:
        action = "KEEP_BOTH_ROUTE_BY_CONTEXT"
    elif not dominates:
        action = "KEEP_OR_ADAPT_COMPARE"
    elif samples < 12:
        action = "SHADOW_COMPARE"
    elif context_coverage < 0.95:
        action = "PROMOTE_CONTEXTUAL_KEEP_OLD_FALLBACK"
    elif not rollback_available:
        action = "PROMOTE_KEEP_OLD_UNTIL_ROLLBACK_EXISTS"
    elif references_remaining > 0:
        action = "PROMOTE_NEW_KEEP_COMPATIBILITY_DELEGATE"
    else:
        action = "RETIRE_CANDIDATE_DELETE_ELIGIBLE_AFTER_TRANSACTIONAL_REFERENCE_PROOF"
    return {
        "dominates": dominates,
        "action": action,
        "samples": int(samples),
        "context_coverage": _clamp(context_coverage),
        "old_unique_capability": bool(old_unique_capability),
        "rollback_available": bool(rollback_available),
        "references_remaining": max(0, int(references_remaining)),
        "source_deleted_by_this_function": False,
    }


def adaptation_snapshot() -> dict[str, Any]:
    return {
        "version": VERSION,
        "domains": runtime_state(),
        "graph": cross_system_graph(),
        "diffused_energy": diffused_energy(),
        "domains_disabled": 0,
        "sparse_activation_semantics": "PER_TASK_NOT_DISABLE",
        "supersession_semantics": "ADAPT_COMPARE_PROMOTE_FALLBACK_RETIRE_DELETE_ONLY_AFTER_PROOF",
    }


def _latest(base: Path, pattern: str) -> Path | None:
    if not base.exists():
        return None
    rows = [p for p in base.rglob(pattern) if p.is_file()]
    return max(rows, key=lambda p: p.stat().st_mtime_ns) if rows else None


def _read(path: Path | None) -> dict[str, Any]:
    return _safe_load(path) if path else {}


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except Exception:
        return None


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except Exception:
        return None


def canonical_research_state(root: Path | None = None) -> dict[str, Any]:
    base = root or _root()
    roots = [base / "data" / "diagnostics", base / "data" / "learning"]

    def pick(pattern: str) -> Path | None:
        rows = [p for r in roots if (p := _latest(r, pattern)) is not None]
        return max(rows, key=lambda p: p.stat().st_mtime_ns) if rows else None

    r36 = _read(pick("resource_autonomous_evidence_r36_last_assessment*.json"))
    report = _read(pick("resource_research_observation_r38_last_report*.json"))
    event = _read(pick("resource_research_observation_r38_last_event*.json"))
    gateway = _read(pick("resource_runtime_gateway_r34_last_call*.json"))
    failed = str(r36.get("status") or "").lower() == "failed_closed"
    missing = None if failed else _int(r36.get("missing_evidence_count"))
    gaps = _int(report.get("remaining_gap_count"))
    observed = [x for x in (missing, gaps) if x is not None]
    consistency = "INSUFFICIENT_TELEMETRY" if len(observed) < 2 else ("CONSISTENT" if len(set(observed)) == 1 else "INCONSISTENT")
    gain = _num(event.get("score_gain"))
    action = str(r36.get("recommended_action") or "").lower()
    eligible = bool(consistency == "CONSISTENT" and (gaps or 0) > 0 and gain is not None and gain <= 0.0 and action in {"continue", "replan"})
    return {
        "state_consistency": consistency,
        "r36_failed_closed": failed,
        "missing_evidence_count": missing,
        "remaining_gap_count": gaps,
        "score_gain": gain,
        "recommended_action": action or None,
        "active_rotation_eligible": eligible,
        "gateway_status": gateway.get("status"),
        "gateway_latency_ms": _num(gateway.get("latency_ms")),
        "rounds": _int(report.get("rounds_executed")),
        "executed_queries": _int(report.get("executed_queries")),
    }


def reorder_plan_with_active_math(
    base: dict[str, Any],
    learning: Mapping[str, Any] | None = None,
    *,
    root: Path | None = None,
) -> dict[str, Any]:
    """Apply the existing bounded strategy feedback only with consistent evidence.

    Insufficient or failed-closed telemetry leaves the plan untouched.
    """
    if not isinstance(base, dict) or canonical_research_state(root).get("active_rotation_eligible") is not True:
        return base
    from novelfinder.services.research_strategy_feedback_runtime_a1112 import reorder_plan_with_feedback

    return reorder_plan_with_feedback(base, learning=learning)


def self_test() -> dict[str, Any]:
    d = delta_state_update(1.0, 2.0, 0.9, 0.2)
    assert d["error"] > 1.0
    assert prediction_surprise(2.0, 1.0, 1.0) > prediction_surprise(1.1, 1.0, 1.0)
    assert adaptive_top_k(0.1, 0.1, 0.1, 8) < adaptive_top_k(1.0, 1.0, 1.0, 8)
    r = roofline_bound(1000.0, 1000.0, 10000.0, 100.0)
    assert r["bound"] == "MEMORY"
    route = sparse_capability_route([
        {"id": "a", "compatibility": 1.0, "expected_gain": 1.0, "reliability": 1.0, "information_gain": 0.5, "cost": 0.1},
        {"id": "b", "compatibility": 0.1, "expected_gain": 0.1, "reliability": 0.5, "information_gain": 0.1, "cost": 0.9},
    ], difficulty=0.1, uncertainty=0.1, surprise=0.0, max_k=2)
    assert route["selected"][0]["id"] == "a"
    old = {"quality": 0.9, "latency": 10, "memory": 10, "code_size": 100, "reliability": 0.9}
    new = {"quality": 0.91, "latency": 8, "memory": 8, "code_size": 80, "reliability": 0.91}
    s = evaluate_supersession(old, new, samples=20, context_coverage=1.0, old_unique_capability=False, rollback_available=True, references_remaining=0)
    assert s["dominates"] and s["action"].startswith("RETIRE_CANDIDATE")
    both = evaluate_supersession(old, new, samples=20, context_coverage=1.0, old_unique_capability=True, rollback_available=True)
    assert both["action"] == "KEEP_BOTH_ROUTE_BY_CONTEXT"
    theta, p, err = _rls_update([], [], [1.0, 1.0, 1.0, 0.0], 2.0)
    assert len(theta) == 4 and len(p) == 4 and math.isfinite(err)
    assert adaptation_snapshot()["domains_disabled"] == 0
    return {
        "pass": True,
        "delta_state": True,
        "adaptive_sparse_route": True,
        "roofline": True,
        "rls_math_discovery": True,
        "safe_supersession_lifecycle": True,
        "domains_disabled": 0,
    }
