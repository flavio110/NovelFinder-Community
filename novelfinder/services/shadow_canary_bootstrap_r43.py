from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import os
from pathlib import Path
from typing import Any


VERSION = "4.3.1"
_BOOTSTRAPPED = False


def _root(instance: Any | None = None) -> Path:
    value = getattr(instance, "root", None) if instance is not None else None
    return derive_project_root(value).resolve()


def bootstrap() -> bool:
    """Attach one economical R4.3 canary after the R4.2 evaluation."""

    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return True
    if str(os.environ.get("NOVELFINDER_DISABLE_SHADOW_CANARY", "")).strip() == "1":
        return False
    try:
        from novelfinder.services.autonomous_evaluator_r42 import AutonomousEvaluator

        current = getattr(AutonomousEvaluator, "run_pending", None)
        if not callable(current):
            return False
        if bool(getattr(current, "_novelfinder_r43_wrapped", False)):
            _BOOTSTRAPPED = True
            return True
        original = current

        def wrapped(self, *args, **kwargs):
            result = original(self, *args, **kwargs)
            if not isinstance(result, dict):
                return result
            try:
                from novelfinder.services.shadow_canary_runtime_r43 import ShadowCanaryRuntime

                result["shadow_canary_r43"] = ShadowCanaryRuntime(_root(self)).run_pending(
                    maximum=1
                )
            except Exception as exc:
                result["shadow_canary_r43"] = {
                    "version": VERSION,
                    "state": "degraded",
                    "error_type": type(exc).__name__,
                    "r42_result_preserved": True,
                    "stable_mutation": False,
                }
            return result

        setattr(wrapped, "_novelfinder_r43_wrapped", True)
        setattr(wrapped, "_novelfinder_r43_original", original)
        AutonomousEvaluator.run_pending = wrapped
        _BOOTSTRAPPED = True
        return True
    except Exception:
        return False


def bootstrap_status() -> dict[str, Any]:
    enabled = policy_dynamic_value('dyn_c283f85ff6b323eed618b259', bootstrap())
    try:
        from novelfinder.services.autonomous_evaluator_r42 import AutonomousEvaluator

        function = getattr(AutonomousEvaluator, "run_pending", None)
        return {
            "version": VERSION,
            "enabled": bool(enabled),
            "patched": bool(getattr(function, "_novelfinder_r43_wrapped", False)),
            "r42_original_preserved": callable(
                getattr(function, "_novelfinder_r43_original", None)
            ),
            "stable_mutation": False,
        }
    except Exception as exc:
        return {
            "version": VERSION,
            "enabled": False,
            "patched": False,
            "r42_original_preserved": False,
            "stable_mutation": False,
            "error_type": type(exc).__name__,
        }
