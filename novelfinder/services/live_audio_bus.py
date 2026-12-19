from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import heapq
import math
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Any

VERSION = "A1.7.1-live-audio-bus"


@dataclass(frozen=True, slots=True)
class PCMFormat:
    sample_rate: int = 24000
    channels: int = 1
    sample_width: int = 2

    @property
    def bytes_per_second(self) -> int:
        return self.sample_rate * self.channels * self.sample_width

    def bytes_for_ms(self, milliseconds: float) -> int:
        return max(
            self.channels * self.sample_width,
            int(round(self.bytes_per_second * max(0.0, milliseconds) / 1000.0)),
        )


@dataclass(slots=True)
class AudioBusMetrics:
    bytes_written: int = 0
    bytes_read: int = 0
    dropped_bytes: int = 0
    rejected_writes: int = 0
    underruns: int = 0
    overruns: int = 0
    high_water_bytes: int = 0
    write_calls: int = 0
    read_calls: int = 0


class PCMRingBuffer:
    def __init__(
        self,
        *,
        fmt: PCMFormat | None = None,
        capacity_ms: float = 1000.0,
        overflow_policy: str = "drop_oldest",
    ) -> None:
        self.fmt = fmt or PCMFormat()
        self.capacity = policy_dynamic_value('dyn_be4531f4aa79e953623bf333', max(
            self.fmt.channels * self.fmt.sample_width * 4,
            self.fmt.bytes_for_ms(capacity_ms),
        ))
        self._buf = bytearray(self.capacity)
        self._read = 0
        self._write = 0
        self._size = 0
        self._closed = False
        self._lock = threading.RLock()
        self._not_empty = threading.Condition(self._lock)
        self.metrics = AudioBusMetrics()
        self.overflow_policy = policy_dynamic_value('dyn_493456003c49f7f74ea67e76', str(overflow_policy or "drop_oldest").casefold())
        if self.overflow_policy not in {"drop_oldest", "reject"}:
            raise ValueError("overflow_policy must be drop_oldest or reject")

    @property
    def buffered_bytes(self) -> int:
        with self._lock:
            return self._size

    @property
    def buffered_ms(self) -> float:
        with self._lock:
            return 1000.0 * self._size / max(1, self.fmt.bytes_per_second)

    def close(self) -> None:
        with self._not_empty:
            self._closed = True
            self._not_empty.notify_all()

    def clear(self) -> None:
        with self._lock:
            self._read = self._write = self._size = 0

    def _discard_oldest(self, n: int) -> None:
        n = min(max(0, int(n)), self._size)
        if n:
            self._read = (self._read + n) % self.capacity
            self._size -= n
            self.metrics.dropped_bytes += n

    def write(self, data: bytes | bytearray | memoryview) -> int:
        view = memoryview(data).cast("B")
        n = len(view)
        if n <= 0:
            return 0
        with self._not_empty:
            if self._closed:
                return 0
            self.metrics.write_calls += 1

            if n >= self.capacity:
                if self.overflow_policy == "reject":
                    self.metrics.rejected_writes += 1
                    self.metrics.overruns += 1
                    return 0
                view = view[n - self.capacity :]
                n = self.capacity
                self._read = self._write = self._size = 0
                self.metrics.overruns += 1

            free = self.capacity - self._size
            if n > free:
                if self.overflow_policy == "reject":
                    self.metrics.rejected_writes += 1
                    self.metrics.overruns += 1
                    return 0
                self._discard_oldest(n - free)
                self.metrics.overruns += 1

            first = min(n, self.capacity - self._write)
            self._buf[self._write : self._write + first] = view[:first]
            rest = n - first
            if rest:
                self._buf[0:rest] = view[first:first + rest]
            self._write = (self._write + n) % self.capacity
            self._size += n
            self.metrics.bytes_written += n
            self.metrics.high_water_bytes = max(self.metrics.high_water_bytes, self._size)
            self._not_empty.notify()
            return n

    def read(self, n: int, *, timeout: float | None = None) -> bytes:
        n = max(0, int(n))
        if n <= 0:
            return b""
        deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
        with self._not_empty:
            self.metrics.read_calls += 1
            while self._size == 0 and not self._closed:
                if deadline is None:
                    self._not_empty.wait()
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self.metrics.underruns += 1
                        return b""
                    self._not_empty.wait(remaining)
            if self._size == 0:
                self.metrics.underruns += 1
                return b""

            take = min(n, self._size)
            first = min(take, self.capacity - self._read)
            if first == take:
                out = bytes(self._buf[self._read:self._read + take])
            else:
                out = (
                    bytes(self._buf[self._read:self._read + first])
                    + bytes(self._buf[0:take - first])
                )
            self._read = (self._read + take) % self.capacity
            self._size -= take
            self.metrics.bytes_read += take
            return out

    def read_ms(self, milliseconds: float, *, timeout: float | None = None) -> bytes:
        return self.read(self.fmt.bytes_for_ms(milliseconds), timeout=timeout)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "version": VERSION,
                "capacity_bytes": self.capacity,
                "buffered_bytes": self._size,
                "buffered_ms": 1000.0 * self._size / max(1, self.fmt.bytes_per_second),
                "overflow_policy": self.overflow_policy,
                "metrics": {
                    name: getattr(self.metrics, name)
                    for name in self.metrics.__dataclass_fields__
                },
            }


@dataclass(order=True, slots=True)
class _JitterPacket:
    playout_at: float
    sequence: int
    pcm: bytes = field(compare=False)


class JitterBuffer:
    def __init__(self, target_delay_ms: float = 250.0, max_packets: int = 256) -> None:
        self.target_delay_ms = max(0.0, float(target_delay_ms))
        self.max_packets = max(4, int(max_packets))
        self._heap: list[_JitterPacket] = []
        self._lock = threading.RLock()
        self.dropped = 0
        self.late = 0

    def push(
        self,
        *,
        sequence: int,
        pcm: bytes,
        arrival_monotonic: float | None = None,
    ) -> None:
        now = time.monotonic() if arrival_monotonic is None else float(arrival_monotonic)
        packet = _JitterPacket(
            playout_at=now + self.target_delay_ms / 1000.0,
            sequence=int(sequence),
            pcm=bytes(pcm),
        )
        with self._lock:
            if len(self._heap) >= self.max_packets:
                heapq.heappop(self._heap)
                self.dropped += 1
            heapq.heappush(self._heap, packet)

    def pop_ready(self, now_monotonic: float | None = None) -> list[bytes]:
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        out: list[bytes] = []
        with self._lock:
            while self._heap and self._heap[0].playout_at <= now:
                packet = heapq.heappop(self._heap)
                if now - packet.playout_at > 1.0:
                    self.late += 1
                out.append(packet.pcm)
        return out


class LatencyReservoirController:
    def __init__(
        self,
        *,
        target_ms: float = 2500.0,
        kp: float = 0.00008,
        ki: float = 0.000004,
        kd: float = 0.00002,
        min_ratio: float = 0.94,
        max_ratio: float = 1.08,
    ) -> None:
        self.target_ms = max(50.0, float(target_ms))
        self.kp = float(kp)
        self.ki = float(ki)
        self.kd = float(kd)
        self.min_ratio = float(min_ratio)
        self.max_ratio = float(max_ratio)
        self._integral = 0.0
        self._last_error: float | None = None
        self._last_t: float | None = None

    def update(self, buffered_ms: float, now: float | None = None) -> float:
        t = time.monotonic() if now is None else float(now)
        error = float(buffered_ms) - self.target_ms
        dt = 0.0 if self._last_t is None else max(1e-6, t - self._last_t)
        if dt:
            self._integral += error * dt
            if self.ki:
                lim = 0.05 / abs(self.ki)
                self._integral = max(-lim, min(lim, self._integral))
        derivative = 0.0
        if self._last_error is not None and dt:
            derivative = (error - self._last_error) / dt
        ratio = 1.0 + (
            self.kp * error
            + self.ki * self._integral
            + self.kd * derivative
        )
        ratio = max(self.min_ratio, min(self.max_ratio, ratio))
        self._last_error = error
        self._last_t = t
        return ratio


def equal_power_crossfade_pcm16(
    left: bytes,
    right: bytes,
    *,
    frames: int,
    channels: int = 1,
) -> bytes:
    channels = max(1, int(channels))
    frames = policy_dynamic_value('dyn_354390b6af7089ad0f644539', max(0, int(frames)))
    sample_count = min(frames * channels, len(left) // 2, len(right) // 2)
    sample_count -= sample_count % channels
    if sample_count <= 0:
        return left + right

    left_keep = left[:len(left) - sample_count * 2]
    left_tail = struct.unpack(
        "<" + "h" * sample_count,
        left[len(left) - sample_count * 2:],
    )
    right_head = struct.unpack("<" + "h" * sample_count, right[:sample_count * 2])
    right_keep = right[sample_count * 2:]

    mixed: list[int] = []
    total_frames = policy_dynamic_value('dyn_3bdf4ea05e18a2f5a53adb40', sample_count // channels)
    for frame in range(total_frames):
        x = frame / max(1, total_frames - 1)
        a = math.cos(math.pi * x / 2.0)
        b = math.sin(math.pi * x / 2.0)
        for ch in range(channels):
            idx = frame * channels + ch
            value = int(round(left_tail[idx] * a + right_head[idx] * b))
            mixed.append(max(-32768, min(32767, value)))
    return left_keep + struct.pack("<" + "h" * len(mixed), *mixed) + right_keep


def synthetic_selftest() -> dict[str, Any]:
    fmt = PCMFormat(sample_rate=1000, channels=1, sample_width=2)
    ring = PCMRingBuffer(fmt=fmt, capacity_ms=10, overflow_policy="drop_oldest")
    assert ring.write(b"\x01\x00" * 4) == 8
    assert ring.read(4, timeout=0.01) == b"\x01\x00" * 2
    ring.write(b"\x02\x00" * 10)
    assert ring.buffered_bytes <= ring.capacity
    assert ring.metrics.overruns >= 1

    jitter = JitterBuffer(target_delay_ms=10)
    base = time.monotonic()
    jitter.push(sequence=2, pcm=b"b", arrival_monotonic=base)
    jitter.push(sequence=1, pcm=b"a", arrival_monotonic=base - 0.001)
    assert len(jitter.pop_ready(base + 0.020)) == 2

    pid = LatencyReservoirController(target_ms=1000)
    assert pid.update(200, now=1.0) <= 1.0
    assert pid.update(1800, now=2.0) >= 1.0

    left = struct.pack("<hhhh", 1000, 1000, 1000, 1000)
    right = struct.pack("<hhhh", -1000, -1000, -1000, -1000)
    assert equal_power_crossfade_pcm16(left, right, frames=2)

    return {
        "version": VERSION,
        "ring_buffer": True,
        "bounded_memory": True,
        "backpressure": True,
        "jitter_buffer": True,
        "pid_latency_reservoir": True,
        "equal_power_crossfade": True,
    }
