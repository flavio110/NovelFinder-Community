from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import os
from pathlib import Path
from typing import Any


VERSION = "4.1.0"
_BOOTSTRAPPED = False


def _root(instance: Any | None = None) -> Path:
    value = getattr(instance, "root", None) if instance is not None else None
    return derive_project_root(value).resolve()


def bootstrap() -> bool:
    """Attach R4.1 after R4.0 while preserving the original result on failure."""

    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return True
    if str(os.environ.get("NOVELFINDER_DISABLE_MUTATION_LAB", "")).strip() == "1":
        return False
    try:
        from novelfinder.services.evolution_control_plane_r40 import EvolutionControlPlane

        current = getattr(EvolutionControlPlane, "integrate_cycle", None)
        if not callable(current):
            return False
        if bool(getattr(current, "_novelfinder_r41_wrapped", False)):
            _BOOTSTRAPPED = True
            return True
        original = current

        def wrapped(self, context, result):
            integrated = original(self, context, result)
            if not isinstance(integrated, dict):
                return integrated
            try:
                from novelfinder.services.mutation_lab_r41 import MutationLab

                integrated["mutation_lab_r41"] = MutationLab(_root(self)).observe_control_plane_result(
                    integrated
                )
            except Exception as exc:
                integrated["mutation_lab_r41"] = {
                    "version": VERSION,
                    "state": "degraded",
                    "error_type": type(exc).__name__,
                    "control_plane_result_preserved": True,
                    "stable_mutation": False,
                }
            return integrated

        setattr(wrapped, "_novelfinder_r41_wrapped", True)
        setattr(wrapped, "_novelfinder_r41_original", original)
        EvolutionControlPlane.integrate_cycle = wrapped
        _BOOTSTRAPPED = True
        return True
    except Exception:
        return False


def bootstrap_status() -> dict[str, Any]:
    enabled = policy_dynamic_value('dyn_86f918c1e8db6a4e8e8d66b0', bootstrap())
    try:
        from novelfinder.services.evolution_control_plane_r40 import EvolutionControlPlane

        function = getattr(EvolutionControlPlane, "integrate_cycle", None)
        return {
            "version": VERSION,
            "enabled": bool(enabled),
            "patched": bool(getattr(function, "_novelfinder_r41_wrapped", False)),
            "r40_original_preserved": callable(
                getattr(function, "_novelfinder_r41_original", None)
            ),
            "direct_stable_mutation": False,
        }
    except Exception as exc:
        return {
            "version": VERSION,
            "enabled": False,
            "patched": False,
            "r40_original_preserved": False,
            "direct_stable_mutation": False,
            "error_type": type(exc).__name__,
        }
