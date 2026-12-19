from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from typing import Any, Callable, Iterable

VERSION = "4.6"
_BOOTSTRAPPED = False


def _wrapper_chain(start: Callable[..., Any], limit: int = 50) -> Iterable[Callable[..., Any]]:
    """Walk NovelFinder wrapper chains without assuming which release is outermost."""
    current: Callable[..., Any] | None = start if callable(start) else None
    seen: set[int] = set()
    depth = 0
    while current is not None and id(current) not in seen and depth < limit:
        seen.add(id(current))
        yield current
        depth += 1
        next_callable: Callable[..., Any] | None = None
        preferred = (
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


def _find_r46_wrapper(start: Callable[..., Any]) -> Callable[..., Any] | None:
    for node in _wrapper_chain(start):
        if bool(getattr(node, "_novelfinder_r46_wrapped", False)):
            return node
    return None


def bootstrap() -> bool:
    global _BOOTSTRAPPED
    try:
        from novelfinder.services.resource_intelligence_autopilot import ResourceIntelligenceAutopilot

        current = ResourceIntelligenceAutopilot.run_cycle
        if not callable(current):
            return False

        existing = _find_r46_wrapper(current)
        if existing is not None:
            _BOOTSTRAPPED = True
            return callable(getattr(existing, "_novelfinder_r46_original", None))

        original = current

        def wrapped(self: Any, *args: Any, **kwargs: Any):
            result = original(self, *args, **kwargs)
            try:
                from novelfinder.services.cross_domain_learning_r46 import CrossDomainLearningR46

                learner = CrossDomainLearningR46(self.root)
                cross = learner.run_cycle()
                if isinstance(result, dict):
                    result = dict(result)
                    result["cross_domain_learning_r46"] = {
                        "state": cross.get("state"),
                        "evidence_count": int(cross.get("evidence_count") or 0),
                        "transfer_count": int(cross.get("transfer_count") or 0),
                        "eligible_count": int(cross.get("eligible_count") or 0),
                        "automatic_apply": False,
                        "stable_mutation": False,
                    }
            except Exception as exc:
                if isinstance(result, dict):
                    result = dict(result)
                    result["cross_domain_learning_r46"] = {
                        "state": "unavailable",
                        "error_type": type(exc).__name__,
                        "automatic_apply": False,
                        "stable_mutation": False,
                    }
            return result

        wrapped._novelfinder_r46_wrapped = True
        wrapped._novelfinder_r46_original = original
        wrapped.__wrapped__ = original
        ResourceIntelligenceAutopilot.run_cycle = policy_dynamic_value('dyn_55f40cd696d8bd23b441e509', wrapped)
        _BOOTSTRAPPED = True
        return True
    except Exception:
        return False


def bootstrap_status() -> dict[str, Any]:
    enabled = policy_dynamic_value('dyn_9177a7a403a5829e0744992c', bootstrap())
    try:
        from novelfinder.services.resource_intelligence_autopilot import ResourceIntelligenceAutopilot

        run_cycle = ResourceIntelligenceAutopilot.run_cycle
        chain = list(_wrapper_chain(run_cycle)) if callable(run_cycle) else []
        r46_wrapper = _find_r46_wrapper(run_cycle) if callable(run_cycle) else None
        return {
            "version": VERSION,
            "enabled": bool(enabled),
            "patched": r46_wrapper is not None,
            "original_preserved": bool(
                r46_wrapper is not None
                and callable(getattr(r46_wrapper, "_novelfinder_r46_original", None))
            ),
            "wrapper_chain_depth": len(chain),
            "outer_wrapper": (
                "r4.6" if bool(getattr(run_cycle, "_novelfinder_r46_wrapped", False))
                else "r4.5" if bool(getattr(run_cycle, "_novelfinder_r45_wrapped", False))
                else "other_or_original"
            ),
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
