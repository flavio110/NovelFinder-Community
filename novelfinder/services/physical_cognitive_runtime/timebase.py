from __future__ import annotations
from dataclasses import dataclass


@dataclass(slots=True)
class ClockTransform:
    scale: float = 1.0
    offset: float = 0.0

    def to_canonical(self, t: float) -> float:
        return float(self.scale) * float(t) + float(self.offset)

    def from_canonical(self, t: float) -> float:
        if self.scale == 0:
            raise ZeroDivisionError("clock transform scale cannot be zero")
        return (float(t) - float(self.offset)) / float(self.scale)


class CanonicalTimeline:
    def __init__(self) -> None:
        self._transforms: dict[str, ClockTransform] = {}

    def set_transform(self, sensor: str, *, scale: float = 1.0, offset: float = 0.0) -> None:
        if abs(scale) < 1e-12:
            raise ValueError("scale too small")
        self._transforms[str(sensor)] = ClockTransform(scale, offset)

    def to_canonical(self, sensor: str, t: float) -> float:
        return self._transforms.get(str(sensor), ClockTransform()).to_canonical(t)
