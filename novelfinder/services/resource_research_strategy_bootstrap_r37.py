from __future__ import annotations
from typing import Any

VERSION = "3.7"
_BOOTSTRAPPED = False


def bootstrap() -> bool:
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return True
    try:
        from novelfinder.services import autonomous_research as module
        from novelfinder.services.resource_research_strategy_learning_r37 import install_strategy_learning_r37
        ok = bool(install_strategy_learning_r37(module))
        if ok:
            _BOOTSTRAPPED = True
        return ok
    except Exception:
        return False


def bootstrap_status() -> dict[str, Any]:
    try:
        from novelfinder.services import autonomous_research as module
        cls = getattr(module, "AutonomousResearchAgent", None)
        methods = {}
        for name in ("observe_round", "plan_round", "report"):
            methods[name] = bool(getattr(getattr(cls, name, None), "_novelfinder_r37_wrapped", False)) if cls else False
        r36 = bool(getattr(getattr(cls, "plan_round", None), "_novelfinder_r36_wrapped", False)) if cls else False
        r35 = bool(getattr(getattr(cls, "plan_round", None), "_novelfinder_r35_wrapped", False)) if cls else False
        # R36 marker can be underneath R37. Walk originals.
        fn = getattr(cls, "plan_round", None) if cls else None
        depth = 0
        while callable(fn) and depth < 8:
            if bool(getattr(fn, "_novelfinder_r36_wrapped", False)):
                r36 = True
            if bool(getattr(fn, "_novelfinder_r35_wrapped", False)):
                r35 = True
            fn = getattr(fn, "_novelfinder_r37_original", None) or getattr(fn, "_novelfinder_r36_original", None) or getattr(fn, "_novelfinder_r35_original", None)
            depth += 1
        return {"version": VERSION, "enabled": bootstrap(), "patched": all(methods.values()), "methods": methods, "r36_preserved_under_r37": r36, "r35_preserved_under_r37": r35}
    except Exception:
        return {"version": VERSION, "enabled": False, "patched": False, "methods": {}, "r36_preserved_under_r37": False, "r35_preserved_under_r37": False}
