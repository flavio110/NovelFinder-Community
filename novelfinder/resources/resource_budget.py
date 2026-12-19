"""
novelfinder.resources.resource_budget — typed resource request/grant/limits types.

Conventions:
  - cpu_cores = 0    → no CPU limit (unlimited)
  - gpu_vram_mb = 0  → no GPU available; tasks requesting GPU > 0 always fail
  - ram_mb = 0       → no RAM limit (unlimited)
  - disk_mb = 0      → no disk limit (unlimited)

A ResourceGrant is the proof of allocation — pass its grant_id to release().
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class ResourceLimits:
    cpu_cores: int = 0      # 0 = unlimited
    gpu_vram_mb: int = 0    # 0 = no GPU device present
    ram_mb: int = 0          # 0 = unlimited
    disk_mb: int = 0         # 0 = unlimited

    def __post_init__(self):
        for field in ("cpu_cores", "gpu_vram_mb", "ram_mb", "disk_mb"):
            if getattr(self, field) < 0:
                raise ValueError(f"ResourceLimits.{field} must be >= 0")


@dataclass(frozen=True)
class ResourceRequest:
    cpu_cores: int = 0
    gpu_vram_mb: int = 0
    ram_mb: int = 0
    disk_mb: int = 0

    def __post_init__(self):
        for field in ("cpu_cores", "gpu_vram_mb", "ram_mb", "disk_mb"):
            if getattr(self, field) < 0:
                raise ValueError(f"ResourceRequest.{field} must be >= 0")

    def is_empty(self) -> bool:
        return not any([self.cpu_cores, self.gpu_vram_mb, self.ram_mb, self.disk_mb])


@dataclass(frozen=True)
class ResourceGrant:
    grant_id: str
    cpu_cores: int
    gpu_vram_mb: int
    ram_mb: int
    disk_mb: int
    granted_at: float

    @staticmethod
    def create(request: ResourceRequest, _now: float | None = None) -> "ResourceGrant":
        return ResourceGrant(
            grant_id=uuid.uuid4().hex,
            cpu_cores=request.cpu_cores,
            gpu_vram_mb=request.gpu_vram_mb,
            ram_mb=request.ram_mb,
            disk_mb=request.disk_mb,
            granted_at=_now if _now is not None else time.time(),
        )
