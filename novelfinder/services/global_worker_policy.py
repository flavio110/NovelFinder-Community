"""Global worker-count policy (currently unused by app.py; kept import-safe)."""
from __future__ import annotations

import os


VERSION = "1.0-cpu-capped-worker-policy"


def effective_workers(requested: int = 1, *, kind: str = "cpu") -> int:
    """Cap requested worker count to available CPU count."""
    cpu_count = os.cpu_count() or 1
    return max(1, min(int(requested), cpu_count))


def diagnostics(root=None) -> dict[str, object]:
    """Read-only worker policy summary; does not probe or start any workers."""
    cpu_count = os.cpu_count() or 1
    kinds = ("cpu", "network", "gpu", "io")
    return {
        "version": VERSION,
        "available": True,
        "cpu_count": cpu_count,
        "worker_cap": cpu_count,
        "effective_workers_by_kind": {
            kind: effective_workers(cpu_count, kind=kind) for kind in kinds
        },
        "note": "kind is descriptive only; the current policy caps all worker kinds by logical CPU count",
    }
