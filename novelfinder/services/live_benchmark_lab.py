from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

VERSION = "A1.7.0-live-benchmark-lab"


def percentile(values: Iterable[float], q: float) -> float:
    data = sorted(float(v) for v in values)
    if not data:
        return 0.0
    q = max(0.0, min(1.0, float(q)))
    if len(data) == 1:
        return data[0]
    pos = q * (len(data) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return data[lo]
    frac = pos - lo
    return data[lo] * (1.0 - frac) + data[hi] * frac


from novelfinder.services.universal_math_operators_a11204 import ewma as _a11204_ewma_80, gradient2_ratio as _a11204_gradient2uratio_81
def ewma(previous: float | None, value: float, alpha: float=0.2) -> float: return _a11204_ewma_80(previous, value, alpha)


def real_time_factor(processing_seconds: float, audio_seconds: float) -> float:
    return max(0.0, float(processing_seconds)) / max(1e-9, float(audio_seconds))


def queue_utilization(arrival_rate: float, service_rate: float, workers: int = 1) -> float:
    # rho = lambda / (c * mu)
    return max(0.0, float(arrival_rate)) / max(
        1e-9, max(1, int(workers)) * max(1e-9, float(service_rate))
    )


def little_law_queue(arrival_rate: float, average_wait_seconds: float) -> float:
    # L = lambda * W
    return max(0.0, float(arrival_rate)) * max(0.0, float(average_wait_seconds))


def vegas_queue_estimate(concurrency: int, base_rtt: float, current_rtt: float) -> float:
    c = max(1, int(concurrency))
    base = max(1e-9, float(base_rtt))
    cur = max(base, float(current_rtt))
    return max(0.0, c * (1.0 - base / cur))


def gradient2_ratio(long_rtt: float, short_rtt: float) -> float: return _a11204_gradient2uratio_81(long_rtt, short_rtt)


from novelfinder.services.universal_math_operators_a112042 import op_a811f31f7e79 as _a112042_0_1f7e79
def deadline_slack_seconds(deadline_monotonic: float, now_monotonic: float, estimated_processing_seconds: float) -> float: return _a112042_0_1f7e79(deadline_monotonic, now_monotonic, estimated_processing_seconds)


@dataclass(slots=True)
class BenchmarkSample:
    backend: str
    language: str
    voice: str
    text_chars: int
    started_at: float
    total_seconds: float
    audio_seconds: float
    ttfa_seconds: float | None = None
    success: bool = True
    error: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def rtf(self) -> float:
        if not self.success or self.audio_seconds <= 0:
            return 0.0
        return real_time_factor(self.total_seconds, self.audio_seconds)

    @property
    def chars_per_second(self) -> float:
        if not self.success or self.total_seconds <= 0:
            return 0.0
        return self.text_chars / self.total_seconds


@dataclass(slots=True)
class BenchmarkSummary:
    backend: str
    language: str
    samples: int
    successes: int
    failures: int
    failure_rate: float
    total_p50: float
    total_p95: float
    total_p99: float
    ttfa_p50: float
    ttfa_p95: float
    ttfa_p99: float
    rtf_p50: float
    rtf_p95: float
    rtf_p99: float
    cps_p50: float
    cps_p95: float
    recommended_live: bool
    reason: str


def summarize(samples: Iterable[BenchmarkSample]) -> BenchmarkSummary:
    items = list(samples)
    backend = items[0].backend if items else ""
    language = items[0].language if items else ""
    ok = [s for s in items if s.success]
    total = [s.total_seconds for s in ok]
    ttfa = [float(s.ttfa_seconds) for s in ok if s.ttfa_seconds is not None]
    rtfs = [s.rtf for s in ok if s.audio_seconds > 0]
    cps = [s.chars_per_second for s in ok]
    failures = len(items) - len(ok)
    failure_rate = failures / max(1, len(items))
    p95_rtf = percentile(rtfs, 0.95)
    p95_ttfa = percentile(ttfa, 0.95) if ttfa else 0.0

    live = bool(ok) and failure_rate <= 0.02 and p95_rtf < 0.70
    if ttfa:
        live = live and p95_ttfa < 1.20

    reasons: list[str] = []
    if failure_rate > 0.02:
        reasons.append(f"failure_rate={failure_rate:.3f}")
    if p95_rtf >= 0.70:
        reasons.append(f"rtf_p95={p95_rtf:.3f}")
    if ttfa and p95_ttfa >= 1.20:
        reasons.append(f"ttfa_p95={p95_ttfa:.3f}s")
    if not ttfa:
        reasons.append("ttfa_not_exposed")
    if not reasons:
        reasons.append("live_thresholds_met")

    return BenchmarkSummary(
        backend=backend,
        language=language,
        samples=len(items),
        successes=len(ok),
        failures=failures,
        failure_rate=failure_rate,
        total_p50=percentile(total, 0.50),
        total_p95=percentile(total, 0.95),
        total_p99=percentile(total, 0.99),
        ttfa_p50=percentile(ttfa, 0.50) if ttfa else 0.0,
        ttfa_p95=p95_ttfa,
        ttfa_p99=percentile(ttfa, 0.99) if ttfa else 0.0,
        rtf_p50=percentile(rtfs, 0.50),
        rtf_p95=p95_rtf,
        rtf_p99=percentile(rtfs, 0.99),
        cps_p50=percentile(cps, 0.50),
        cps_p95=percentile(cps, 0.95),
        recommended_live=live,
        reason=", ".join(reasons),
    )


class LiveBenchmarkStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def append(self, sample: BenchmarkSample) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        row = asdict(sample)
        row["rtf"] = sample.rtf
        row["chars_per_second"] = sample.chars_per_second
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    def read(self) -> list[BenchmarkSample]:
        if not self.path.is_file():
            return []
        out: list[BenchmarkSample] = []
        for line in self.path.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                keep = {
                    name: row[name]
                    for name in BenchmarkSample.__dataclass_fields__
                    if name in row
                }
                out.append(BenchmarkSample(**keep))
            except Exception:
                continue
        return out


def synthetic_selftest() -> dict[str, Any]:
    assert abs(queue_utilization(7, 10, 1) - 0.7) < 1e-9
    assert abs(little_law_queue(2.0, 0.5) - 1.0) < 1e-9
    assert 1.9 <= vegas_queue_estimate(4, 0.1, 0.2) <= 2.1
    assert 0.5 <= gradient2_ratio(0.12, 0.20) <= 1.0
    assert abs(deadline_slack_seconds(10, 7, 2) - 1.0) < 1e-9
    samples = [
        BenchmarkSample(
            backend="synthetic",
            language="pt-BR",
            voice="test",
            text_chars=100,
            started_at=time.time(),
            total_seconds=0.30 + i * 0.01,
            audio_seconds=1.0,
            ttfa_seconds=0.10 + i * 0.005,
        )
        for i in range(5)
    ]
    summary = summarize(samples)
    assert summary.successes == 5
    assert summary.rtf_p95 < 0.70
    return {
        "version": VERSION,
        "percentiles": True,
        "rtf": True,
        "little_law": True,
        "vegas_queue": True,
        "gradient2": True,
        "deadline_slack": True,
        "summary": asdict(summary),
    }
