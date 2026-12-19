from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import os
from pathlib import Path
from typing import Any


VERSION = "4.0.1"
_BOOTSTRAPPED = False


def _root(instance: Any | None = None) -> Path:
    value = getattr(instance, "root", None) if instance is not None else None
    return derive_project_root(value).resolve()


def bootstrap() -> bool:
    """Layer R4 over the existing autopilot without replacing its implementation."""

    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return True
    if str(os.environ.get("NOVELFINDER_DISABLE_EVOLUTION_CONTROL_PLANE", "")).strip() == "1":
        return False
    try:
        from novelfinder.services.resource_intelligence_autopilot import (
            ResourceIntelligenceAutopilot,
        )

        current = getattr(ResourceIntelligenceAutopilot, "run_cycle", None)
        if not callable(current):
            return False
        if bool(getattr(current, "_novelfinder_r40_wrapped", False)):
            _BOOTSTRAPPED = True
            return True
        original = current

        def wrapped(self, *args, **kwargs):
            plane = None
            context: dict[str, Any] = {}
            try:
                from novelfinder.services.evolution_control_plane_r40 import EvolutionControlPlane

                plane = EvolutionControlPlane(_root(self))
                if plane.policy().enabled:
                    context = plane.begin_cycle()
            except Exception:
                plane = None
                context = {}
            try:
                result = original(self, *args, **kwargs)
            except Exception as exc:
                if plane is not None and context:
                    try:
                        plane.record_original_failure(context, exc)
                    except Exception:
                        pass
                raise
            if plane is not None and context and isinstance(result, dict):
                try:
                    result["evolution_control_plane_r40"] = plane.integrate_cycle(
                        context, result
                    )
                except Exception as exc:
                    result["evolution_control_plane_r40"] = {
                        "version": VERSION,
                        "state": "degraded",
                        "error_type": type(exc).__name__,
                        "original_cycle_preserved": True,
                    }
            return result

        setattr(wrapped, "_novelfinder_r40_wrapped", True)
        setattr(wrapped, "_novelfinder_r40_original", original)
        ResourceIntelligenceAutopilot.run_cycle = policy_dynamic_value('dyn_5d5e3e889dd49ea3c0d29226', wrapped)
        _BOOTSTRAPPED = True
        return True
    except Exception:
        return False


def bootstrap_status() -> dict[str, Any]:
    enabled = policy_dynamic_value('dyn_bacb07d91415da3d2d45e32c', bootstrap())
    try:
        from novelfinder.services.resource_intelligence_autopilot import (
            ResourceIntelligenceAutopilot,
        )

        function = getattr(ResourceIntelligenceAutopilot, "run_cycle", None)
        return {
            "version": VERSION,
            "enabled": bool(enabled),
            "patched": bool(getattr(function, "_novelfinder_r40_wrapped", False)),
            "original_preserved": callable(
                getattr(function, "_novelfinder_r40_original", None)
            ),
        }
    except Exception as exc:
        return {
            "version": VERSION,
            "enabled": False,
            "patched": False,
            "original_preserved": False,
            "error_type": type(exc).__name__,
        }
