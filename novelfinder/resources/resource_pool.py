"""
novelfinder.resources.resource_pool — thread-safe resource allocation pool.

ResourcePool tracks one system's total resource budget and issues grants.
Allocation is checked atomically under a lock; over-limit requests return None.

GPU special rule: if limits.gpu_vram_mb == 0, no GPU device is available.
Any request with gpu_vram_mb > 0 will always fail immediately.
"""
from __future__ import annotations

import threading
from typing import Optional

from novelfinder.resources.resource_budget import (
    ResourceGrant,
    ResourceLimits,
    ResourceRequest,
)


class ResourcePool:
    """
    Tracks CPU, GPU VRAM, RAM, and disk allocations within declared limits.

    Thread-safe: acquire() and release() both hold a lock for the duration.
    """

    def __init__(self, limits: ResourceLimits) -> None:
        self._limits = limits
        self._grants: dict[str, ResourceGrant] = {}
        self._lock = threading.Lock()

    # ── allocation ────────────────────────────────────────────────────────────

    def acquire(
        self,
        request: ResourceRequest,
        *,
        _now: float | None = None,
    ) -> Optional[ResourceGrant]:
        """
        Try to allocate ``request`` from this pool.

        Returns a ResourceGrant on success, or None if the request cannot be
        satisfied (over limit, or no GPU present when GPU > 0 requested).
        """
        with self._lock:
            # GPU hard block: no device present
            if request.gpu_vram_mb > 0 and self._limits.gpu_vram_mb == 0:
                return None

            allocated = self._tally()

            # Check each bounded dimension
            if self._limits.cpu_cores > 0:
                if allocated.cpu_cores + request.cpu_cores > self._limits.cpu_cores:
                    return None
            if self._limits.gpu_vram_mb > 0:
                if allocated.gpu_vram_mb + request.gpu_vram_mb > self._limits.gpu_vram_mb:
                    return None
            if self._limits.ram_mb > 0:
                if allocated.ram_mb + request.ram_mb > self._limits.ram_mb:
                    return None
            if self._limits.disk_mb > 0:
                if allocated.disk_mb + request.disk_mb > self._limits.disk_mb:
                    return None

            grant = ResourceGrant.create(request, _now=_now)
            self._grants[grant.grant_id] = grant
            return grant

    def release(self, grant_id: str) -> bool:
        """
        Release a previously acquired grant.  Returns True if found, False if unknown.
        """
        with self._lock:
            return self._grants.pop(grant_id, None) is not None

    # ── introspection ─────────────────────────────────────────────────────────

    def _tally(self) -> ResourceRequest:
        """Sum of all active grants (must be called under lock)."""
        cpu = sum(g.cpu_cores for g in self._grants.values())
        gpu = sum(g.gpu_vram_mb for g in self._grants.values())
        ram = sum(g.ram_mb for g in self._grants.values())
        disk = sum(g.disk_mb for g in self._grants.values())
        return ResourceRequest(cpu_cores=cpu, gpu_vram_mb=gpu, ram_mb=ram, disk_mb=disk)

    def available(self) -> ResourceRequest:
        """Return how much of each resource is currently free."""
        with self._lock:
            allocated = self._tally()

            def avail(limit: int, used: int) -> int:
                if limit == 0:
                    return 0  # unlimited — not meaningful to report
                return max(0, limit - used)

            return ResourceRequest(
                cpu_cores=avail(self._limits.cpu_cores, allocated.cpu_cores),
                gpu_vram_mb=avail(self._limits.gpu_vram_mb, allocated.gpu_vram_mb),
                ram_mb=avail(self._limits.ram_mb, allocated.ram_mb),
                disk_mb=avail(self._limits.disk_mb, allocated.disk_mb),
            )

    def snapshot(self) -> dict:
        """Point-in-time view of limits, allocated, and available."""
        with self._lock:
            allocated = self._tally()
            n = len(self._grants)

        return {
            "active_grants": n,
            "limits": {
                "cpu_cores": self._limits.cpu_cores,
                "gpu_vram_mb": self._limits.gpu_vram_mb,
                "ram_mb": self._limits.ram_mb,
                "disk_mb": self._limits.disk_mb,
            },
            "allocated": {
                "cpu_cores": allocated.cpu_cores,
                "gpu_vram_mb": allocated.gpu_vram_mb,
                "ram_mb": allocated.ram_mb,
                "disk_mb": allocated.disk_mb,
            },
        }
