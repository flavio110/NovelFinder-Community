from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from threading import RLock
import time
from .models import Lease


class StaleFenceError(RuntimeError): pass
class LeaseBusy(RuntimeError): pass


class LeaseManager:
    def __init__(self) -> None:
        self._lock = RLock()
        self._active: dict[str, Lease] = {}
        self._generation: dict[str, int] = {}

    def acquire(self, resource: str, owner: str, ttl_s: float = 30.0) -> Lease:
        now = time.time(); resource = policy_dynamic_value('dyn_7af9b23fae3bb69601f6dfd9', str(resource))
        with self._lock:
            cur = self._active.get(resource)
            if cur and cur.active and cur.expires_at > now:
                raise LeaseBusy(f"resource busy: {resource}")
            gen = self._generation.get(resource, 0) + 1
            self._generation[resource] = gen
            lease = Lease(resource=resource, owner=owner, generation=gen, expires_at=now + max(1.0, ttl_s))
            self._active[resource] = lease
            return lease

    def heartbeat(self, lease: Lease, ttl_s: float = 30.0) -> None:
        now = time.time()
        with self._lock:
            cur = self._active.get(lease.resource)
            if not cur or cur.lease_id != lease.lease_id or cur.generation != lease.generation:
                raise StaleFenceError("stale lease")
            cur.heartbeat_at = now; cur.expires_at = now + max(1.0, ttl_s)

    def assert_fence(self, resource: str, generation: int) -> None:
        with self._lock:
            if generation != self._generation.get(resource, 0):
                raise StaleFenceError("stale generation")

    def release(self, lease: Lease) -> None:
        with self._lock:
            cur = self._active.get(lease.resource)
            if cur and cur.lease_id == lease.lease_id:
                cur.active = False
                self._active.pop(lease.resource, None)
