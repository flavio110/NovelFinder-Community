from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Callable, Dict, Optional

from .resource_catalog_r30 import ResourceCatalogR30, sanitize_mapping

VERSION = "3.0"


class ResourceBenchmarkR30:
    def __init__(self, catalog: Optional[ResourceCatalogR30] = None) -> None:
        self.catalog = catalog or ResourceCatalogR30()

    def run_callable(
        self,
        resource_id: str,
        fn: Callable[[], Any],
        *,
        quality_fn: Optional[Callable[[Any], float]] = None,
        cost: Optional[float] = None,
        signature_payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        started = time.perf_counter()
        success = False
        error = None
        output = None
        try:
            output = fn()
            success = True
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        wall_ms = (time.perf_counter() - started) * 1000.0
        quality = None
        if success and quality_fn is not None:
            try:
                quality = max(0.0, min(float(quality_fn(output)), 1.0))
            except Exception:
                quality = None
        sig_src = sanitize_mapping(signature_payload or {"resource_id": resource_id, "wall_bucket": int(wall_ms // 100)})
        signature = hashlib.sha256(json.dumps(sig_src, sort_keys=True).encode("utf-8")).hexdigest()
        self.catalog.record_observation(
            resource_id,
            "benchmark",
            success=success,
            wall_ms=wall_ms,
            quality=quality,
            cost=cost,
            details={"error": error},
            signature=signature,
        )
        if success:
            current = self.catalog.get(resource_id) or {}
            reliability = min(0.99, float(current.get("reliability", 0.5) or 0.5) + 0.03)
            fields = {"reliability": reliability, "latency_ms": wall_ms}
            if quality is not None:
                fields["quality"] = quality
            self.catalog.set_state(resource_id, **fields)
        else:
            current = self.catalog.get(resource_id) or {}
            reliability = max(0.05, float(current.get("reliability", 0.5) or 0.5) - 0.08)
            self.catalog.set_state(resource_id, reliability=reliability)
        return {
            "resource_id": resource_id,
            "success": success,
            "wall_ms": round(wall_ms, 3),
            "quality": quality,
            "cost": cost,
            "error": error,
            "output_type": type(output).__name__ if success else None,
        }
