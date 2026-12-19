from __future__ import annotations
from collections import defaultdict
from collections.abc import Callable
from threading import RLock
from .models import Observation
from .timebase import CanonicalTimeline


class ObservationBus:
    def __init__(self, timeline: CanonicalTimeline | None = None) -> None:
        self.timeline = timeline or CanonicalTimeline()
        self._lock = RLock()
        self._subs: dict[str, list[Callable[[Observation], None]]] = defaultdict(list)
        self._history: list[Observation] = []

    def subscribe(self, kind: str, callback: Callable[[Observation], None]) -> None:
        with self._lock:
            self._subs[str(kind)].append(callback)

    def publish(self, obs: Observation) -> Observation:
        obs.validate()
        obs.start_s = self.timeline.to_canonical(obs.source, obs.start_s)
        obs.end_s = self.timeline.to_canonical(obs.source, obs.end_s)
        with self._lock:
            self._history.append(obs)
            callbacks = list(self._subs.get(obs.kind, ())) + list(self._subs.get("*", ()))
        for cb in callbacks:
            cb(obs)
        return obs

    def history(self, *, kind: str | None = None) -> list[Observation]:
        with self._lock:
            if kind is None:
                return list(self._history)
            return [x for x in self._history if x.kind == kind]
