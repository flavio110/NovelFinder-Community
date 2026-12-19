from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from typing import Any

VERSION = "3.8"
_BOOTSTRAPPED = False


def _walk_markers(fn: Any) -> dict[str, bool]:
    found = {"r35": False, "r36": False, "r37": False, "r38": False}
    depth = 0
    while callable(fn) and depth < 12:
        for key in tuple(found):
            if bool(getattr(fn, f"_novelfinder_{key}_wrapped", False)):
                found[key] = True
        fn = (
            getattr(fn, "_novelfinder_r38_original", None)
            or getattr(fn, "_novelfinder_r37_original", None)
            or getattr(fn, "_novelfinder_r36_original", None)
            or getattr(fn, "_novelfinder_r35_original", None)
        )
        depth += 1
    return found


def bootstrap() -> bool:
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return True
    try:
        # Ensure the R3.7 wrapper chain exists first, even in a cold process.
        from novelfinder.services.resource_research_strategy_bootstrap_r37 import bootstrap as bootstrap_r37
        if not bootstrap_r37():
            return False
        from novelfinder.services import autonomous_research as module
        from novelfinder.services.resource_research_observation_ledger_r38 import install_observation_ledger_r38
        ok = bool(install_observation_ledger_r38(module))
        if ok:
            _BOOTSTRAPPED = True
        return ok
    except Exception:
        return False


def bootstrap_status() -> dict[str, Any]:
    enabled = policy_dynamic_value('dyn_57a71283fd2043aef6fe03ec', bootstrap())
    try:
        from novelfinder.services import autonomous_research as module
        cls = getattr(module, "AutonomousResearchAgent", None)
        observe = getattr(cls, "observe_round", None) if cls else None
        report = getattr(cls, "report", None) if cls else None
        plan = getattr(cls, "plan_round", None) if cls else None
        observe_marks = _walk_markers(observe)
        report_marks = _walk_markers(report)
        plan_marks = _walk_markers(plan)
        return {
            "version": VERSION,
            "enabled": bool(enabled),
            "patched": bool(observe_marks["r38"] and report_marks["r38"]),
            "methods": {
                "observe_round": observe_marks["r38"],
                "report": report_marks["r38"],
                "plan_round_modified_by_r38": plan_marks["r38"],
            },
            "r37_preserved_under_r38": bool(observe_marks["r37"] and report_marks["r37"]),
            "r36_preserved_under_r38": bool(observe_marks["r36"] and report_marks["r36"]),
            "r35_preserved_under_r38": bool(plan_marks["r35"]),
            "r37_plan_chain_preserved": bool(plan_marks["r37"] and plan_marks["r36"] and plan_marks["r35"]),
        }
    except Exception:
        return {
            "version": VERSION,
            "enabled": False,
            "patched": False,
            "methods": {},
            "r37_preserved_under_r38": False,
            "r36_preserved_under_r38": False,
            "r35_preserved_under_r38": False,
            "r37_plan_chain_preserved": False,
        }
