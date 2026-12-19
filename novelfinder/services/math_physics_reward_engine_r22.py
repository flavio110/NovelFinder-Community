from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import ast
import math
from dataclasses import dataclass
from typing import Any

VERSION = "R2.2-math-physics-reward-1"


@dataclass(frozen=True)
class RewardResult:
    score: float
    components: dict[str, float]
    notes: list[str]


def _clamp(value: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(value)))


def normalized_prediction_reward(predicted: float, observed: float, scale: float | None = None) -> float:
    predicted = float(predicted)
    observed = float(observed)
    denom = max(abs(float(scale if scale is not None else observed)), 1e-9)
    relative_error = abs(predicted - observed) / denom
    return _clamp(1.0 - 2.0 * relative_error)


def resource_utility(metrics: dict[str, Any]) -> RewardResult:
    """Dimensionless utility for adaptive selection.

    Positive terms reward quality/reliability/information gain. Cost terms penalize
    latency, memory pressure, energy proxy and errors. Inputs are expected to be
    normalized to [0,1] by the caller where practical.
    """
    quality = _clamp(float(metrics.get("quality", 0.0)), 0.0, 1.0)
    reliability = _clamp(float(metrics.get("reliability", 0.0)), 0.0, 1.0)
    info = _clamp(float(metrics.get("information_gain", 0.0)), 0.0, 1.0)
    latency = _clamp(float(metrics.get("latency_cost", 0.0)), 0.0, 1.0)
    ram = policy_dynamic_value('dyn_245e5c7d0074442ecc0ba5fd', _clamp(float(metrics.get("ram_cost", 0.0)), 0.0, 1.0))
    vram = policy_dynamic_value('dyn_3ada5771cef6ae68c313200a', _clamp(float(metrics.get("vram_cost", 0.0)), 0.0, 1.0))
    energy = _clamp(float(metrics.get("energy_cost", 0.0)), 0.0, 1.0)
    errors = _clamp(float(metrics.get("error_rate", 0.0)), 0.0, 1.0)

    benefit = 0.44 * quality + 0.31 * reliability + 0.25 * info
    cost = 0.25 * latency + 0.18 * ram + 0.22 * vram + 0.15 * energy + 0.20 * errors
    score = _clamp(benefit - cost)
    return RewardResult(
        score=score,
        components={
            "benefit": benefit,
            "cost": cost,
            "quality": quality,
            "reliability": reliability,
            "information_gain": info,
            "latency_cost": latency,
            "ram_cost": ram,
            "vram_cost": vram,
            "energy_cost": energy,
            "error_rate": errors,
        },
        notes=["dimensionless_adaptive_utility", "weights_are_initial_priors_and_must_be_relearned_from_measurements"],
    )


_ALLOWED_FUNCS = {"sqrt", "sin", "cos", "tan", "exp", "log", "abs"}
_ALLOWED_BINOPS = policy_dynamic_value('dyn_1bf058aedb91c913a78323c6', (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow))
_ALLOWED_UNARY = policy_dynamic_value('dyn_b2dc84efcf4bcbdf8472d4b1', (ast.UAdd, ast.USub))


def _validate_math_ast(node: ast.AST) -> None:
    if isinstance(node, ast.Expression):
        _validate_math_ast(node.body)
        return
    if isinstance(node, ast.Constant):
        if not isinstance(node.value, (int, float)):
            raise ValueError("non-numeric constant")
        return
    if isinstance(node, ast.Name):
        if not node.id.isidentifier() or node.id.startswith("_"):
            raise ValueError("invalid symbol")
        return
    if isinstance(node, ast.BinOp) and isinstance(node.op, _ALLOWED_BINOPS):
        _validate_math_ast(node.left)
        _validate_math_ast(node.right)
        return
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, _ALLOWED_UNARY):
        _validate_math_ast(node.operand)
        return
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _ALLOWED_FUNCS:
        if node.keywords:
            raise ValueError("keywords not allowed")
        for arg in node.args:
            _validate_math_ast(arg)
        return
    raise ValueError(f"unsupported math syntax: {type(node).__name__}")


def _ast_to_sympy(node: ast.AST, sp: Any, symbols: dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _ast_to_sympy(node.body, sp, symbols)
    if isinstance(node, ast.Constant):
        return sp.Rational(str(node.value)) if isinstance(node.value, float) else sp.Integer(node.value)
    if isinstance(node, ast.Name):
        return symbols.setdefault(node.id, sp.Symbol(node.id, real=True))
    if isinstance(node, ast.UnaryOp):
        value = _ast_to_sympy(node.operand, sp, symbols)
        return value if isinstance(node.op, ast.UAdd) else -value
    if isinstance(node, ast.BinOp):
        a = _ast_to_sympy(node.left, sp, symbols)
        b = _ast_to_sympy(node.right, sp, symbols)
        if isinstance(node.op, ast.Add): return a + b
        if isinstance(node.op, ast.Sub): return a - b
        if isinstance(node.op, ast.Mult): return a * b
        if isinstance(node.op, ast.Div): return a / b
        if isinstance(node.op, ast.Pow): return a ** b
    if isinstance(node, ast.Call):
        fn_map = {
            "sqrt": sp.sqrt, "sin": sp.sin, "cos": sp.cos, "tan": sp.tan,
            "exp": sp.exp, "log": sp.log, "abs": sp.Abs,
        }
        return fn_map[node.func.id](*[_ast_to_sympy(a, sp, symbols) for a in node.args])
    raise ValueError("unreachable")


def symbolic_equivalence(left: str, right: str) -> RewardResult:
    import sympy as sp

    try:
        lt = ast.parse(str(left), mode="eval")
        rt = ast.parse(str(right), mode="eval")
        _validate_math_ast(lt)
        _validate_math_ast(rt)
        symbols: dict[str, Any] = {}
        le = _ast_to_sympy(lt, sp, symbols)
        re = _ast_to_sympy(rt, sp, symbols)
        equivalent = bool(sp.simplify(le - re) == 0)
        return RewardResult(1.0 if equivalent else -0.4, {"symbolic_equivalence": 1.0 if equivalent else 0.0}, [])
    except Exception as exc:
        return RewardResult(-0.25, {"symbolic_equivalence": 0.0}, [f"parse_or_verify_error:{type(exc).__name__}"])


def dimensional_compatibility(unit_a: str, unit_b: str) -> RewardResult:
    try:
        import pint
        ureg = pint.UnitRegistry()
        qa = 1 * ureg.parse_units(str(unit_a))
        qb = 1 * ureg.parse_units(str(unit_b))
        compatible = qa.dimensionality == qb.dimensionality
        return RewardResult(1.0 if compatible else -1.0, {"dimensional_compatibility": 1.0 if compatible else 0.0}, [])
    except Exception as exc:
        return RewardResult(-0.25, {"dimensional_compatibility": 0.0}, [f"unit_verify_error:{type(exc).__name__}"])
