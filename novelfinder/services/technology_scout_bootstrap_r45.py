from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

from typing import Any

VERSION = "4.5"
_BOOTSTRAPPED = False


def bootstrap() -> bool:
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return True
    try:
        from novelfinder.services.resource_intelligence_autopilot import ResourceIntelligenceAutopilot
        original = ResourceIntelligenceAutopilot.run_cycle
        if bool(getattr(original, "_novelfinder_r45_wrapped", False)):
            _BOOTSTRAPPED = True
            return True

        def wrapped(self: Any, *args: Any, **kwargs: Any):
            result = original(self, *args, **kwargs)
            try:
                from novelfinder.services.technology_scout_r45 import TechnologyScoutR45
                scout = TechnologyScoutR45(self.root)
                scout_result = scout.scan(allow_network=None, force=False)
                if isinstance(result, dict):
                    result = dict(result)
                    result["technology_scout_r45"] = {
                        "state": scout_result.get("state"),
                        "network_used": bool(scout_result.get("network_used")),
                        "discovered_this_scan": int(scout_result.get("discovered_this_scan") or 0),
                        "handoff_count": len(scout_result.get("handoff") or []),
                    }
            except Exception as exc:
                if isinstance(result, dict):
                    result = dict(result)
                    result["technology_scout_r45"] = {"state": "unavailable", "error_type": type(exc).__name__}
            return result

        wrapped._novelfinder_r45_wrapped = True
        wrapped._novelfinder_r45_original = original
        ResourceIntelligenceAutopilot.run_cycle = policy_dynamic_value('dyn_3177e0295dfb3f3aaa95da29', wrapped)
        _BOOTSTRAPPED = True
        return True
    except Exception:
        return False


def bootstrap_status() -> dict[str, Any]:
    enabled = policy_dynamic_value('dyn_c57057eece48e3f8da10854a', bootstrap())
    try:
        from novelfinder.services.resource_intelligence_autopilot import ResourceIntelligenceAutopilot
        run_cycle = ResourceIntelligenceAutopilot.run_cycle
        return {
            "version": VERSION,
            "enabled": bool(enabled),
            "patched": bool(getattr(run_cycle, "_novelfinder_r45_wrapped", False)),
            "original_preserved": callable(getattr(run_cycle, "_novelfinder_r45_original", None)),
        }
    except Exception:
        return {"version": VERSION, "enabled": False, "patched": False, "original_preserved": False}
