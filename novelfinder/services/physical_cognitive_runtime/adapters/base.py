from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

@dataclass(slots=True)
class CapabilityResult:
    ok: bool
    observations: list[dict[str,Any]]
    metrics: dict[str,Any]
    error: str=""

class CapabilityAdapter(ABC):
    name="base"
    @abstractmethod
    def available(self) -> bool: ...
    @abstractmethod
    def run(self, **kwargs) -> CapabilityResult: ...
