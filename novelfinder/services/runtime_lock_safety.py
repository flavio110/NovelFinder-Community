from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import inspect
import threading
from typing import Any

VERSION = "0.9.11.4-r7.2.3.43-runtime-lock-patch"


class TimeoutRLock:
    """RLock adapter whose plain acquire() has a finite default timeout."""

    def __init__(self, original: Any, default_timeout: float = 2.0):
        self._original = original
        self._default_timeout = policy_dynamic_value('dyn_6cb03361f5a708ee05a3a7f3', float(default_timeout))

    def acquire(self, blocking: bool = True, timeout: float = 2.0):
        if not blocking:
            return self._original.acquire(False)
        effective = self._default_timeout if timeout is None or timeout < 0.0 else timeout
        return self._original.acquire(True, effective)

    def release(self):
        return self._original.release()

    def __enter__(self):
        if not self.acquire():
            raise TimeoutError("LOCK_TIMEOUT: não foi possível adquirir o lock.")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False

    def __getattr__(self, name: str):
        return getattr(self._original, name)


def protect_object_locks(obj: Any, *, timeout: float = 2.0) -> int:
    """Wrap obvious private locks on an already-created manager instance."""
    changed = 0
    for name in ("_lock", "_gpu_lock", "_resource_lock"):
        try:
            current = getattr(obj, name)
        except Exception:
            continue
        if current is None or isinstance(current, TimeoutRLock):
            continue
        if hasattr(current, "acquire") and hasattr(current, "release"):
            try:
                setattr(obj, name, TimeoutRLock(current, timeout))
                changed += 1
            except Exception:
                pass
    return changed
