"""Automatic safe repairs at startup (app.py calls maybe_run_safe_repairs
once per process).

The owner's original module is not in this copy: its repair catalog and
run_safe_repairs (called by autonomous_maintenance) are missing. So this
reconstruction runs nothing, changes nothing and says so — it never reports
a maintenance run that did not happen.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

UNAVAILABLE_REASON = ("reparos automáticos indisponíveis nesta cópia: o módulo original (catálogo e "
                      "run_safe_repairs) está ausente; nada foi verificado nem alterado")


def run_safe_repairs(project_root: Path | str, *, reason: str = "manual") -> dict[str, Any]:
    """Compatibility API that fails closed while the repair catalog is absent."""
    return {
        "ran": False,
        "available": False,
        "repairs": [],
        "reason": UNAVAILABLE_REASON,
        "requested_reason": str(reason or "manual"),
    }


def maybe_run_safe_repairs(project_root: Path, minimum_interval_minutes: int = 30) -> dict[str, Any]:
    return run_safe_repairs(project_root, reason="startup")
