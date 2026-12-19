
from __future__ import annotations
from pathlib import Path
import json

class UniversalAIRouter:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        from novelfinder.services.universal_ai_discovery_fabric_a5 import UniversalAIDiscoveryFabric
        self.fabric=UniversalAIDiscoveryFabric(self.root)

    def select(self,capabilities,local_first=True):
        rows=self.fabric.route(capabilities,local_first=local_first)
        return rows[0] if rows else None

    def explain(self,capabilities):
        rows=self.fabric.route(capabilities,local_first=True)
        return {
          "required_capabilities":list(capabilities),
          "selected":rows[0] if rows else None,
          "alternatives":rows[1:10]
        }
