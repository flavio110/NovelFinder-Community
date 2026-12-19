"""Idle-evicting in-process model cache.

Heavy local models (diffusion, pyannote) were loaded from scratch on every
call and never explicitly released, so each call paid the full load cost and
VRAM release depended on garbage collection timing.  This cache keeps one
instance per key, hands it out through a reference-counted ``acquire``
context manager, and evicts it after ``idle_seconds`` without use -- the
same pattern the Whisper session cache uses.  Eviction never happens while
a caller holds the model.
"""
from __future__ import annotations

import gc
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

DEFAULT_IDLE_SECONDS = 300.0


def _release_cuda_cache() -> None:
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass
    gc.collect()


class IdleModelCache:
    """One model per key, reference counted, evicted after idle timeout."""

    def __init__(
        self,
        *,
        idle_seconds: float = DEFAULT_IDLE_SECONDS,
        on_evict: Callable[[Any], None] | None = None,
        timer_factory: Callable[..., threading.Timer] = threading.Timer,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._idle_seconds = max(0.0, float(idle_seconds))
        self._on_evict = on_evict or (lambda _model: _release_cuda_cache())
        self._timer_factory = timer_factory
        self._clock = clock
        self._lock = threading.Lock()
        self._models: dict[Any, Any] = {}
        self._active: dict[Any, int] = {}
        self._timers: dict[Any, threading.Timer] = {}
        self._generations: dict[Any, int] = {}

    def _cancel_timer_locked(self, key: Any) -> None:
        timer = self._timers.pop(key, None)
        if timer is not None:
            timer.cancel()
        self._generations[key] = self._generations.get(key, 0) + 1

    def _arm_timer_locked(self, key: Any) -> None:
        self._cancel_timer_locked(key)
        generation = self._generations[key]
        timer = self._timer_factory(
            self._idle_seconds, self._expire, args=(key, generation)
        )
        timer.daemon = True
        self._timers[key] = timer
        timer.start()

    def _expire(self, key: Any, generation: int) -> None:
        model = None
        with self._lock:
            if self._generations.get(key) != generation:
                return
            self._timers.pop(key, None)
            if self._active.get(key, 0) > 0:
                # Still in use; the holder re-arms the timer on exit.
                return
            model = self._models.pop(key, None)
            self._active.pop(key, None)
        if model is not None:
            try:
                self._on_evict(model)
            except Exception:
                pass

    @contextmanager
    def acquire(self, key: Any, loader: Callable[[], Any]) -> Iterator[Any]:
        """Yield the cached model for ``key``, loading it once if needed."""
        with self._lock:
            model = self._models.get(key)
            if model is None:
                model = loader()
                self._models[key] = model
            self._cancel_timer_locked(key)
            self._active[key] = self._active.get(key, 0) + 1
        try:
            yield model
        finally:
            with self._lock:
                remaining = self._active.get(key, 1) - 1
                self._active[key] = max(0, remaining)
                if remaining <= 0 and key in self._models:
                    if self._idle_seconds <= 0:
                        model = self._models.pop(key, None)
                        self._active.pop(key, None)
                    else:
                        model = None
                        self._arm_timer_locked(key)
                else:
                    model = None
            if model is not None:
                try:
                    self._on_evict(model)
                except Exception:
                    pass

    def evict(self, key: Any) -> bool:
        """Evict ``key`` now if present and not in use. Returns success."""
        with self._lock:
            if self._active.get(key, 0) > 0 or key not in self._models:
                return False
            self._cancel_timer_locked(key)
            model = self._models.pop(key)
            self._active.pop(key, None)
        try:
            self._on_evict(model)
        except Exception:
            pass
        return True

    def cached_keys(self) -> tuple[Any, ...]:
        with self._lock:
            return tuple(self._models.keys())
