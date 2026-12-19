from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any

from novelfinder.services.execution_semantics import homeostasis_energy


@dataclass
class PhysicalSnapshot:
    cpu_ratio: float
    ram_pressure: float
    vram_pressure: float
    queue_pressure: float
    error_pressure: float
    sampled_at: float = 0.0

    def validate(self) -> "PhysicalSnapshot":
        vals = [self.cpu_ratio, self.ram_pressure, self.vram_pressure, self.queue_pressure, self.error_pressure]
        if any(not math.isfinite(float(v)) for v in vals):
            raise ValueError("NON_FINITE_PHYSICAL_STATE")
        if self.sampled_at <= 0:
            self.sampled_at = time.time()
        return self

    @property
    def energy(self) -> float:
        self.validate()
        return homeostasis_energy(
            cpu_ratio=self.cpu_ratio,
            ram_pressure=self.ram_pressure,
            vram_pressure=self.vram_pressure,
            queue_pressure=self.queue_pressure,
            error_pressure=self.error_pressure,
        )


def infer_action(before: PhysicalSnapshot, after_candidates: dict[str, PhysicalSnapshot]) -> tuple[str, float]:
    before_e = before.energy
    best_name = "wait"
    best_delta = 0.0
    for name, snapshot in after_candidates.items():
        delta = snapshot.energy - before_e
        if delta < best_delta:
            best_name, best_delta = str(name), float(delta)
    return best_name, best_delta


def queue_derivative(arrivals_per_s: float, departures_per_s: float) -> float:
    vals = [float(arrivals_per_s), float(departures_per_s)]
    if any(not math.isfinite(v) or v < 0 for v in vals):
        raise ValueError("INVALID_QUEUE_RATE")
    return vals[0] - vals[1]


def littles_law_wait(queue_size: float, throughput_per_s: float) -> float | None:
    q = float(queue_size)
    t = float(throughput_per_s)
    if not math.isfinite(q) or not math.isfinite(t) or q < 0 or t < 0:
        raise ValueError("INVALID_LITTLE_LAW_INPUT")
    if t == 0:
        return None
    return q / t
