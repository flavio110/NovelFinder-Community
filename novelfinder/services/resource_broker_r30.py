from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from typing import Any, Dict, List, Optional, Tuple

from .resource_catalog_r30 import ResourceCatalogR30

VERSION = "3.0"


class ResourceBrokerR30:
    def __init__(self, catalog: Optional[ResourceCatalogR30] = None) -> None:
        self.catalog = catalog or ResourceCatalogR30()

    def rank(self, capability: str, *, limit: int = 50, allow_unready: bool = False) -> List[Dict[str, Any]]:
        rows = self.catalog.list_resources(capability=capability, ready_only=not allow_unready, limit=1000)
        ranked: List[Tuple[float, Dict[str, Any]]] = []
        for row in rows:
            score = self._score(row)
            item = {
                "resource_id": row["resource_id"],
                "name": row["name"],
                "provider": row.get("provider"),
                "kind": row["kind"],
                "ready": row["ready"],
                "score": round(score, 6),
                "reliability": row.get("reliability"),
                "quality": row.get("quality"),
                "latency_ms": row.get("latency_ms"),
                "estimated_cost": row.get("estimated_cost"),
                "local": row.get("local"),
            }
            ranked.append((score, item))
        ranked.sort(key=lambda x: (-x[0], x[1]["name"].lower()))
        return [item for _, item in ranked[: max(1, min(int(limit), 100))]]

    def select(self, capability: str, *, allow_unready: bool = False) -> Optional[Dict[str, Any]]:
        candidates = self.rank(capability, limit=20, allow_unready=allow_unready)
        selected = candidates[0] if candidates else None
        self.catalog.record_broker_run(capability, selected.get("resource_id") if selected else None, candidates)
        return selected

    @staticmethod
    def _score(row: Dict[str, Any]) -> float:
        reliability = float(row.get("reliability", 0.5) or 0.5)
        quality = float(row.get("quality", 0.5) or 0.5)
        verify = float(row.get("verification_score", 0.0) or 0.0)
        latency = row.get("latency_ms")
        cost = row.get("estimated_cost")
        score = reliability * 0.35 + quality * 0.3 + verify * 0.25
        if row.get("local"):
            score += 0.08
        if row.get("ready"):
            score += 0.08
        if latency is not None:
            score -= min(float(latency) / 100000.0, 0.08)
        if cost is not None:
            score -= min(max(float(cost), 0.0), 1.0) * 0.08
        return max(0.0, min(score, 1.0))
