"""Cooperative replacement of the cached continuous worker only."""
from __future__ import annotations

import importlib
from pathlib import Path
import threading
import time
from typing import Any

VERSION = "bounded-continuous-20261201"
_LOCK = threading.RLock()


class _StoppingController:
    """Retain the legacy handle without allowing its ensure_running to restart it."""

    def __init__(self, legacy: Any, root: Path) -> None:
        self._legacy = legacy
        self._root = root
        self._suspended = False

    def _ready(self) -> Any:
        return upgrade_controller(self._legacy, self._root, wait_seconds=0)

    def settings(self) -> dict[str, Any]:
        with _LOCK:
            target = self._ready()
            return self._legacy.settings() if target is self else target.settings()

    def configure(self, settings: dict[str, Any]) -> dict[str, Any]:
        with _LOCK:
            target = self._ready()
            if target is not self:
                return target.configure(settings)
            previous = self._legacy.settings()
            saved = self._legacy.configure(settings)
            # A legacy configure cannot authorize its old implementation to restart.
            self._legacy._stop.set()
            self._legacy._wake.set()
            if settings.get("enabled") and not previous.get("enabled"):
                self._suspended = False
            return saved

    def ensure_running(self) -> None:
        with _LOCK:
            if self._suspended:
                return
            target = self._ready()
            if target is not self:
                target.ensure_running()

    def wake(self) -> None:
        with _LOCK:
            target = self._ready()
            if target is not self:
                target.wake()
                return
            self._legacy._update({"last_wake": time.time()})
            self._legacy._stop.set()
            self._legacy._wake.set()

    def status(self) -> dict[str, Any]:
        with _LOCK:
            target = self._ready()
            if target is not self:
                return target.status()
            return {**self._legacy.status(), "state": "migrating",
                    "migration_pending": True,
                    "message": "Concluindo o último ciclo do controlador anterior; reinício legado bloqueado."}

    def stop(self, wait_seconds: float = 2.0) -> dict[str, Any]:
        with _LOCK:
            self._suspended = True
            self._legacy._stop.set()
            self._legacy._wake.set()
            target = upgrade_controller(self._legacy, self._root, wait_seconds=min(1.0, wait_seconds))
            if target is not self:
                return target.stop(wait_seconds=wait_seconds)
            return {"stopped": False, "pending_cycle": True,
                    "last_outcome": self._legacy.status().get("last_outcome")}

    def restart(self, wait_seconds: float = 2.0) -> dict[str, Any]:
        with _LOCK:
            self._suspended = False
            target = upgrade_controller(self._legacy, self._root, wait_seconds=min(1.0, wait_seconds))
            if target is not self:
                return target.restart(wait_seconds=wait_seconds)
            return {"stopped": False, "pending_cycle": True}


def upgrade_controller(controller: Any, project_root: Path, *, wait_seconds: float = 0.1) -> Any:
    """Stop the legacy cycle, then replace it without losing the cached handle.

    While the old thread finishes, a facade intercepts configure/ensure/wake.
    The legacy implementation can never restart in the return-to-rerun window.
    """
    with _LOCK:
        if isinstance(controller, _StoppingController):
            controller = controller._legacy
        replacement = getattr(controller, "_bounded_replacement", None)
        if replacement is not None:
            return replacement
        if getattr(controller, "implementation_version", "") == VERSION:
            return controller
        stop = getattr(controller, "_stop", None)
        wake = getattr(controller, "_wake", None)
        thread = getattr(controller, "_thread", None)
        if stop is None or wake is None:
            return controller
        stop.set()
        wake.set()
        if thread is not None:
            if thread is not threading.current_thread():
                thread.join(timeout=max(0.0, min(1.0, wait_seconds)))
            if thread.is_alive():
                proxy = getattr(controller, "_bounded_migration_proxy", None)
                if proxy is None:
                    proxy = _StoppingController(controller, project_root)
                    controller._bounded_migration_proxy = proxy
                return proxy
        from novelfinder.services import continuous_learning
        module = continuous_learning
        if getattr(module.ContinuousLearningController, "implementation_version", "") != VERSION:
            module = importlib.reload(module)
        replacement = module.install_continuous_learning(project_root)
        proxy = getattr(controller, "_bounded_migration_proxy", None)
        if proxy is not None and proxy._suspended:
            replacement._suspended = True
        controller._bounded_replacement = replacement
        return replacement
