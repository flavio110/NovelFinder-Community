from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from typing import Any, Callable, Iterable

VERSION = "4.9"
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
            "_novelfinder_r49_original",
            "_novelfinder_r48_original",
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


def _find_r49_wrapper(start: Callable[..., Any]) -> Callable[..., Any] | None:
    for node in _wrapper_chain(start):
        if bool(getattr(node, "_novelfinder_r49_wrapped", False)):
            return node
    return None


def bootstrap() -> bool:
    global _BOOTSTRAPPED
    try:
        from novelfinder.services.resource_intelligence_autopilot import ResourceIntelligenceAutopilot
        current = ResourceIntelligenceAutopilot.run_cycle
        if not callable(current):
            return False
        existing = _find_r49_wrapper(current)
        if existing is not None:
            _BOOTSTRAPPED = True
            return callable(getattr(existing, "_novelfinder_r49_original", None))
        original = current

        def wrapped(self: Any, *args: Any, **kwargs: Any):
            result = original(self, *args, **kwargs)
            try:
                from novelfinder.services.validated_evolution_candidate_builder_r49 import ValidatedEvolutionCandidateBuilderR49
                report = ValidatedEvolutionCandidateBuilderR49(self.root).run_cycle()
                if isinstance(result, dict):
                    result = dict(result)
                    result["validated_evolution_candidate_builder_r49"] = {
                        "state": report.get("state"),
                        "candidate_count": int(report.get("candidate_count") or 0),
                        "shadow_pass_count": int(report.get("shadow_pass_count") or 0),
                        "built_this_cycle": int(report.get("built_this_cycle") or 0),
                        "automatic_candidate_activation": False,
                        "automatic_promotion": False,
                        "stable_mutation": False,
                        "network_used": False,
                        "llm_used": False,
                        "gpu_used": False,
                    }
            except Exception as exc:
                if isinstance(result, dict):
                    result = dict(result)
                    result["validated_evolution_candidate_builder_r49"] = {
                        "state": "unavailable",
                        "error_type": type(exc).__name__,
                        "automatic_candidate_activation": False,
                        "automatic_promotion": False,
                        "stable_mutation": False,
                        "network_used": False,
                        "llm_used": False,
                        "gpu_used": False,
                    }
            return result

        wrapped._novelfinder_r49_wrapped = True
        wrapped._novelfinder_r49_original = original
        wrapped.__wrapped__ = original
        ResourceIntelligenceAutopilot.run_cycle = policy_dynamic_value('dyn_086275322139908c88429781', wrapped)
        _BOOTSTRAPPED = True
        return True
    except Exception:
        return False


def bootstrap_status() -> dict[str, Any]:
    enabled = policy_dynamic_value('dyn_264963be7d6ed4fec60769f7', bootstrap())
    try:
        from novelfinder.services.resource_intelligence_autopilot import ResourceIntelligenceAutopilot
        run_cycle = ResourceIntelligenceAutopilot.run_cycle
        chain = list(_wrapper_chain(run_cycle)) if callable(run_cycle) else []
        wrapper = _find_r49_wrapper(run_cycle) if callable(run_cycle) else None
        outer = "other_or_original"
        for release in ("r49", "r48", "r47", "r46", "r45"):
            if bool(getattr(run_cycle, f"_novelfinder_{release}_wrapped", False)):
                outer = release.replace("r", "r4.", 1) if release != "r49" else "r4.9"
                break
        return {
            "version": VERSION,
            "enabled": bool(enabled),
            "patched": wrapper is not None,
            "original_preserved": bool(wrapper is not None and callable(getattr(wrapper, "_novelfinder_r49_original", None))),
            "wrapper_chain_depth": len(chain),
            "outer_wrapper": outer,
        }
    except Exception:
        return {"version": VERSION, "enabled": False, "patched": False, "original_preserved": False, "wrapper_chain_depth": 0, "outer_wrapper": "unavailable"}
