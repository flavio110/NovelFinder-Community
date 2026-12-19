from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from typing import Any, Callable, Iterable

VERSION = "4.10"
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
            "_novelfinder_r410_original",
            "_novelfinder_r49_original",
            "_novelfinder_r48_original",
            "_novelfinder_r47_original",
            "_novelfinder_r46_original",
            "_novelfinder_r45_original",
            "_novelfinder_r40_original",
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


def _find_r410_wrapper(start: Callable[..., Any]) -> Callable[..., Any] | None:
    for node in _wrapper_chain(start):
        if bool(getattr(node, "_novelfinder_r410_wrapped", False)):
            return node
    return None


def bootstrap() -> bool:
    global _BOOTSTRAPPED
    try:
        from novelfinder.services.resource_intelligence_autopilot import ResourceIntelligenceAutopilot
        current = ResourceIntelligenceAutopilot.run_cycle
        if not callable(current):
            return False
        existing = _find_r410_wrapper(current)
        if existing is not None:
            _BOOTSTRAPPED = True
            return callable(getattr(existing, "_novelfinder_r410_original", None))
        original = current

        def wrapped(self: Any, *args: Any, **kwargs: Any):
            result = original(self, *args, **kwargs)
            try:
                from novelfinder.services.governed_candidate_evaluation_r410 import GovernedCandidateEvaluationR410
                report = GovernedCandidateEvaluationR410(self.root).run_cycle()
                if isinstance(result, dict):
                    result = dict(result)
                    result["governed_candidate_evaluation_r410"] = {
                        "state": report.get("state"),
                        "evaluation_count": int(report.get("evaluation_count") or 0),
                        "ready_for_binding_count": int(report.get("ready_for_binding_count") or 0),
                        "watchlist_count": int(report.get("watchlist_count") or 0),
                        "r44_prepare_eligible": False,
                        "automatic_integration_binding": False,
                        "automatic_promotion": False,
                        "stable_mutation": False,
                        "network_used": False,
                        "llm_used": False,
                        "gpu_used": False,
                    }
            except Exception as exc:
                if isinstance(result, dict):
                    result = dict(result)
                    result["governed_candidate_evaluation_r410"] = {
                        "state": "unavailable",
                        "error_type": type(exc).__name__,
                        "r44_prepare_eligible": False,
                        "automatic_integration_binding": False,
                        "automatic_promotion": False,
                        "stable_mutation": False,
                        "network_used": False,
                        "llm_used": False,
                        "gpu_used": False,
                    }
            return result

        wrapped._novelfinder_r410_wrapped = True
        wrapped._novelfinder_r410_original = original
        wrapped.__wrapped__ = original
        ResourceIntelligenceAutopilot.run_cycle = policy_dynamic_value('dyn_682153514789f14615e9d838', wrapped)
        _BOOTSTRAPPED = True
        return True
    except Exception:
        return False


def bootstrap_status() -> dict[str, Any]:
    enabled = policy_dynamic_value('dyn_bc33133509f54ad68d246aa3', bootstrap())
    try:
        from novelfinder.services.resource_intelligence_autopilot import ResourceIntelligenceAutopilot
        run_cycle = ResourceIntelligenceAutopilot.run_cycle
        chain = list(_wrapper_chain(run_cycle)) if callable(run_cycle) else []
        wrapper = _find_r410_wrapper(run_cycle) if callable(run_cycle) else None
        releases: list[str] = []
        for node in chain:
            for mark in ("r410", "r49", "r48", "r47", "r46", "r45", "r40"):
                if bool(getattr(node, f"_novelfinder_{mark}_wrapped", False)):
                    releases.append(mark)
        outer = releases[0] if releases else "other_or_original"
        return {
            "version": VERSION,
            "enabled": bool(enabled),
            "patched": wrapper is not None,
            "original_preserved": bool(wrapper is not None and callable(getattr(wrapper, "_novelfinder_r410_original", None))),
            "wrapper_chain_depth": len(chain),
            "outer_wrapper": outer,
            "wrapper_releases": releases,
        }
    except Exception:
        return {"version": VERSION, "enabled": False, "patched": False, "original_preserved": False, "wrapper_chain_depth": 0, "outer_wrapper": "unavailable", "wrapper_releases": []}
