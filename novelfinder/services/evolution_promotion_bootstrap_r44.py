from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import os
from pathlib import Path
from typing import Any


VERSION = "4.4.0"
_BOOTSTRAPPED = False


def _root(instance: Any | None = None) -> Path:
    value = getattr(instance, "root", None) if instance is not None else None
    return derive_project_root(value).resolve()


def bootstrap() -> bool:
    """Prepare one R4.4 review after the R4.3.1 canary cycle."""

    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return True
    if str(os.environ.get("NOVELFINDER_DISABLE_EVOLUTION_PROMOTION", "")).strip() == "1":
        return False
    try:
        from novelfinder.services.shadow_canary_runtime_r43 import ShadowCanaryRuntime

        current = getattr(ShadowCanaryRuntime, "run_pending", None)
        if not callable(current):
            return False
        if bool(getattr(current, "_novelfinder_r44_wrapped", False)):
            _BOOTSTRAPPED = True
            return True
        original = current

        def wrapped(self, *args, **kwargs):
            result = original(self, *args, **kwargs)
            if not isinstance(result, dict):
                return result
            try:
                from novelfinder.services.evolution_promotion_engine_r44 import (
                    EvolutionPromotionEngine,
                )

                result["evolution_promotion_r44"] = EvolutionPromotionEngine(
                    _root(self)
                ).prepare_pending(maximum=1)
            except Exception as exc:
                result["evolution_promotion_r44"] = {
                    "version": VERSION,
                    "state": "degraded",
                    "error_type": type(exc).__name__,
                    "r43_result_preserved": True,
                    "automatic_promotion": False,
                    "stable_mutation": False,
                }
            return result

        setattr(wrapped, "_novelfinder_r44_wrapped", True)
        setattr(wrapped, "_novelfinder_r44_original", original)
        ShadowCanaryRuntime.run_pending = wrapped
        _BOOTSTRAPPED = True
        return True
    except Exception:
        return False


def bootstrap_status() -> dict[str, Any]:
    enabled = policy_dynamic_value('dyn_bd6cbe5067cce188a906c47a', bootstrap())
    try:
        from novelfinder.services.shadow_canary_runtime_r43 import ShadowCanaryRuntime

        function = getattr(ShadowCanaryRuntime, "run_pending", None)
        return {
            "version": VERSION,
            "enabled": bool(enabled),
            "patched": bool(getattr(function, "_novelfinder_r44_wrapped", False)),
            "r43_original_preserved": callable(
                getattr(function, "_novelfinder_r44_original", None)
            ),
            "human_approval_required": True,
            "automatic_promotion": False,
        }
    except Exception as exc:
        return {
            "version": VERSION,
            "enabled": False,
            "patched": False,
            "r43_original_preserved": False,
            "human_approval_required": True,
            "automatic_promotion": False,
            "error_type": type(exc).__name__,
        }
