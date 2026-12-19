from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from typing import Any, Callable, Iterable

VERSION = "4.7"
_BOOTSTRAPPED = False


def _wrapper_chain(start: Callable[..., Any], limit: int = 50) -> Iterable[Callable[..., Any]]:
    current: Callable[..., Any] | None = start if callable(start) else None
    seen: set[int] = set()
    depth = 0
    while current is not None and id(current) not in seen and depth < limit:
        seen.add(id(current))
        yield current
        depth += 1
        next_callable: Callable[..., Any] | None = None
        preferred = (
            "_novelfinder_r47_original",
            "_novelfinder_r46_original",
            "_novelfinder_r45_original",
            "__wrapped__",
        )
        for name in preferred:
            candidate = getattr(current, name, None)
            if callable(candidate) and id(candidate) not in seen:
                next_callable = candidate
                break
        if next_callable is None:
            for name in sorted(dir(current)):
                if not (name.startswith("_novelfinder_") and name.endswith("_original")):
                    continue
                candidate = getattr(current, name, None)
                if callable(candidate) and id(candidate) not in seen:
                    next_callable = candidate
                    break
        current = next_callable


def _find_r47_wrapper(start: Callable[..., Any]) -> Callable[..., Any] | None:
    for node in _wrapper_chain(start):
        if bool(getattr(node, "_novelfinder_r47_wrapped", False)):
            return node
    return None


def bootstrap() -> bool:
    global _BOOTSTRAPPED
    try:
        from novelfinder.services.resource_intelligence_autopilot import ResourceIntelligenceAutopilot

        current = ResourceIntelligenceAutopilot.run_cycle
        if not callable(current):
            return False
        existing = _find_r47_wrapper(current)
        if existing is not None:
            _BOOTSTRAPPED = True
            return callable(getattr(existing, "_novelfinder_r47_original", None))

        original = current

        def wrapped(self: Any, *args: Any, **kwargs: Any):
            result = original(self, *args, **kwargs)
            try:
                from novelfinder.services.self_optimization_loop_r47 import SelfOptimizationLoopR47

                loop = SelfOptimizationLoopR47(self.root)
                report = loop.run_cycle()
                if isinstance(result, dict):
                    result = dict(result)
                    result["self_optimization_loop_r47"] = {
                        "state": report.get("state"),
                        "candidate_count": int(report.get("candidate_count") or 0),
                        "active_probe_count": int(report.get("active_probe_count") or 0),
                        "validated_handoff_count": int(report.get("validated_handoff_count") or 0),
                        "closed_loop_feedback": True,
                        "automatic_probe_execution": False,
                        "stable_mutation": False,
                    }
            except Exception as exc:
                if isinstance(result, dict):
                    result = dict(result)
                    result["self_optimization_loop_r47"] = {
                        "state": "unavailable",
                        "error_type": type(exc).__name__,
                        "automatic_probe_execution": False,
                        "stable_mutation": False,
                    }
            return result

        wrapped._novelfinder_r47_wrapped = True
        wrapped._novelfinder_r47_original = original
        wrapped.__wrapped__ = original
        ResourceIntelligenceAutopilot.run_cycle = policy_dynamic_value('dyn_10adbc1dee36173473c2214b', wrapped)
        _BOOTSTRAPPED = True
        return True
    except Exception:
        return False


def bootstrap_status() -> dict[str, Any]:
    enabled = policy_dynamic_value('dyn_5a6bd1995d9c5f156f7b1ffa', bootstrap())
    try:
        from novelfinder.services.resource_intelligence_autopilot import ResourceIntelligenceAutopilot

        run_cycle = ResourceIntelligenceAutopilot.run_cycle
        chain = list(_wrapper_chain(run_cycle)) if callable(run_cycle) else []
        wrapper = _find_r47_wrapper(run_cycle) if callable(run_cycle) else None
        if bool(getattr(run_cycle, "_novelfinder_r47_wrapped", False)):
            outer = "r4.7"
        elif bool(getattr(run_cycle, "_novelfinder_r45_wrapped", False)):
            outer = "r4.5"
        elif bool(getattr(run_cycle, "_novelfinder_r46_wrapped", False)):
            outer = "r4.6"
        else:
            outer = "other_or_original"
        return {
            "version": VERSION,
            "enabled": bool(enabled),
            "patched": wrapper is not None,
            "original_preserved": bool(wrapper is not None and callable(getattr(wrapper, "_novelfinder_r47_original", None))),
            "wrapper_chain_depth": len(chain),
            "outer_wrapper": outer,
        }
    except Exception:
        return {
            "version": VERSION,
            "enabled": False,
            "patched": False,
            "original_preserved": False,
            "wrapper_chain_depth": 0,
            "outer_wrapper": "unavailable",
        }
