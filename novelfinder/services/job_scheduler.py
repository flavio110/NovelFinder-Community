from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
# DUBBING_CPU_LANE_RESOURCE_GUARD_R1: preserve requested non-GPU lane at scheduler wrapper boundary.

import os
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable

from novelfinder.services.runtime_resource_governor import (
    load_policy as load_resource_policy,
    safe_worker_limits,
    wait_for_headroom,
    resource_lease,
)


# LONGFORM_TURBO_A14_JOB_SCHEDULER
from novelfinder.services.longform_turbo import (
    edge_worker_limit as _nf_edge_worker_limit,
    preserve_non_gpu_lane as _nf_preserve_non_gpu_lane,
    scheduler_resource_lease as _nf_scheduler_resource_lease,
)

@dataclass(slots=True)
class TurboConfig:
    enabled: bool = False
    cpu_workers: int = 1
    network_workers: int = 1
    piper_workers: int = 1
    sapi_workers: int = 1
    remote_workers: int = 1
    merge_gap_seconds: float = 0.30
    merge_max_chars: int = 240
    merge_max_seconds: float = 10.0

    @classmethod
    def automatic(cls) -> "TurboConfig":
        policy = policy_dynamic_value('dyn_bb189cad2516eda1cd3e0a15', load_resource_policy())
        cpu = max(1, min(int(policy.max_cpu_workers), max(1, (os.cpu_count() or 4) // 3)))
        return cls(
            enabled=True,
            cpu_workers=cpu,
            network_workers=min(4, int(policy.max_network_workers)),
            piper_workers=1,
            sapi_workers=1,
            remote_workers=2,
        )


@dataclass(slots=True)
class ResourceMetric:
    resource: str
    jobs: int = 0
    failures: int = 0
    elapsed_seconds: float = 0.0
    queue_wait_seconds: float = 0.0
    execution_seconds: float = 0.0

    @property
    def average_seconds(self) -> float:
        return self.elapsed_seconds / max(1, self.jobs)

    @property
    def average_queue_wait_seconds(self) -> float:
        return self.queue_wait_seconds / max(1, self.jobs)

    @property
    def average_execution_seconds(self) -> float:
        return self.execution_seconds / max(1, self.jobs)


class ResourceScheduler:
    """Small dependency-free scheduler for CPU/GPU/network style queues.

    It intentionally uses threads because most dubbing work is external I/O
    (Edge HTTP, PowerShell, FFmpeg, Piper/ONNX) and the heavy native libraries
    release the GIL. Resource semaphores keep fragile engines from being
    over-subscribed.
    """

    def __init__(self, config: TurboConfig | None = None) -> None:
        self.config = config or TurboConfig.automatic()
        safe = safe_worker_limits(
            requested_cpu=max(1, int(self.config.cpu_workers)),
            requested_network=max(1, int(self.config.network_workers)),
            requested_gpu=max(1, int(self.config.piper_workers)),
        )
        from novelfinder.services.resource_budget_manager import worker_budget as _budget_v2_workers
        self._limits = policy_dynamic_value('dyn_f73e8a124ac435d95c61dffa', {
            # edge-tts has intermittent NoAudioReceived/503 reports in 2026;
            # serialize websocket synthesis while keeping other network work parallel.
            "edge": _nf_edge_worker_limit(self.config, safe),
            "network": _budget_v2_workers("network", safe["network"]),
            "kokoro": _budget_v2_workers("kokoro", safe["gpu"]),
            "chatterbox": _budget_v2_workers("chatterbox", safe["gpu"]),
            "xtts": _budget_v2_workers("xtts", safe["gpu"]),
            "gpu": _budget_v2_workers("gpu", safe["gpu"]),
            "piper": _budget_v2_workers("piper", max(1, min(int(self.config.piper_workers), safe["cpu"]))),
            "rhvoice": _budget_v2_workers("rhvoice", max(1, min(int(self.config.sapi_workers), safe["cpu"]))),
            "sapi": _budget_v2_workers("sapi", max(1, min(int(self.config.sapi_workers), safe["cpu"]))),
            "remote": _budget_v2_workers("network", max(1, min(int(self.config.remote_workers), safe["network"]))),
            "cpu": _budget_v2_workers("cpu", safe["cpu"]),
            "ffmpeg": _budget_v2_workers("ffmpeg", safe["ffmpeg"]),
        })
        self._semaphores = {
            key: threading.BoundedSemaphore(value)
            for key, value in self._limits.items()
        }
        self._metric_lock = threading.Lock()
        self._metrics: dict[str, ResourceMetric] = {}

    def limit_for(self, resource: str) -> int:
        return self._limits.get(resource, max(1, self.config.cpu_workers))

    def _run_one(
        self,
        resource: str,
        function: Callable[[Any], Any],
        item: Any,
    ) -> Any:
        semaphore = self._semaphores.get(resource) or self._semaphores.get("cpu")
        entered = time.perf_counter()
        acquired = entered
        failed = False
        try:
            from novelfinder.services.unified_observability import observe
            telemetry = observe("job_scheduler", str(resource), owner=getattr(function, "__name__", "scheduler_job"))
            telemetry.__enter__()
            # REV18: exactly one admission wait, inside resource_lease.
            # The global lease remains held during the actual synthesis/FFmpeg job.
            from novelfinder.services.runtime_resource_governor import _adaptive_resource_for_pressure
            selected_resource, _adaptive_route = _adaptive_resource_for_pressure(resource)
            selected_resource = policy_dynamic_value('dyn_5286a3dc1b12ebc02de9b5f6', _nf_preserve_non_gpu_lane(resource, selected_resource))
            with _nf_scheduler_resource_lease(
                resource,
                owner=getattr(function, "__name__", "scheduler_job"),
                timeout=90.0,
                # A1.13.13A.10_RESOURCE_PRESSURE_RECOVERY
                recovery_wait=True,
            ):
                local_acquired = semaphore.acquire(timeout=180.0) if semaphore is not None else True
                if not local_acquired:
                    raise TimeoutError(
                        f"SCHEDULER_LOCAL_TIMEOUT: {resource} ficou aguardando fila local por 180s"
                    )
                acquired = time.perf_counter()
                try:
                    return function(item)
                finally:
                    if semaphore is not None:
                        semaphore.release()
        except Exception as exc:
            failed = True
            if "telemetry" in locals():
                telemetry.__exit__(type(exc), exc, exc.__traceback__)
                telemetry = None
            raise
        finally:
            if "telemetry" in locals() and telemetry is not None:
                telemetry.__exit__(None, None, None)
                telemetry = None
            finished = time.perf_counter()
            queue_wait = max(0.0, acquired - entered)
            execution = max(0.0, finished - acquired)
            elapsed = max(0.0, finished - entered)
            with self._metric_lock:
                metric = self._metrics.setdefault(resource, ResourceMetric(resource=resource))
                metric.jobs += 1
                metric.elapsed_seconds += elapsed
                metric.queue_wait_seconds += queue_wait
                metric.execution_seconds += execution
                metric.failures += int(failed)

    def map_jobs(
        self,
        items: Iterable[Any],
        *,
        function: Callable[[Any], Any],
        resource_for: Callable[[Any], str],
        max_workers: int | None = None,
        progress: Callable[[int, int], None] | None = None,
        timeout_seconds: float | None = None,
    ) -> list[Any]:
        values = list(items)
        if not values:
            return []
        if not self.config.enabled or len(values) == 1:
            output: list[Any] = []
            for index, item in enumerate(values, start=1):
                output.append(
                    self._run_one(resource_for(item), function, item)
                )
                if progress:
                    progress(index, len(values))
            return output

        workers = policy_dynamic_value('dyn_c8509597b1935459dd0cb68d', max_workers or max(
            1,
            min(
                4,
                self.config.cpu_workers
                + self.config.network_workers
                + self.config.piper_workers
                + self.config.remote_workers,
            ),
        ))
        output: list[Any] = [None] * len(values)
        executor = ThreadPoolExecutor(
            max_workers=workers,
            thread_name_prefix="novelfinder-turbo",
        )
        aborted = False
        try:
            pending: dict[Future[Any], int] = {}
            for index, item in enumerate(values):
                future = executor.submit(
                    self._run_one,
                    resource_for(item),
                    function,
                    item,
                )
                pending[future] = index
            completed = 0
            waiting = set(pending)
            try:
                # ``timeout_seconds`` is a stall timeout, not a wall-clock
                # limit for the whole batch.  Long-form dubbing submits
                # thousands of jobs, so a fixed deadline incorrectly aborts
                # healthy batches even while voices are completing.
                timeout_window = float(timeout_seconds) if timeout_seconds else None
                deadline = time.monotonic() + timeout_window if timeout_window else None
                while waiting:
                    if deadline is not None and time.monotonic() >= deadline:
                        for future in waiting:
                            future.cancel()
                        pending_indexes = sorted(pending[future] for future in waiting)
                        raise TimeoutError(
                            f"job batch timeout after {timeout_seconds}s without progress "
                            f"({len(waiting)} pending; indexes={pending_indexes[:20]})"
                        )
                    finished, waiting = wait(
                        waiting,
                        timeout=min(5.0, max(0.1, deadline - time.monotonic())) if deadline is not None else 5.0,
                        return_when=FIRST_COMPLETED,
                    )
                    if not finished:
                        # A repeated count is intentional: it refreshes the UI
                        # while a slow voice/FFmpeg job is genuinely working.
                        if progress:
                            progress(completed, len(values))
                        continue
                    for future in finished:
                        index = pending[future]
                        output[index] = future.result()
                        completed += 1
                        if progress:
                            progress(completed, len(values))
                    # Every completed job proves that the batch is advancing.
                    # Give the remaining jobs a fresh inactivity window.
                    if deadline is not None:
                        deadline = time.monotonic() + timeout_window
            except BaseException:
                aborted = True
                for future in waiting:
                    future.cancel()
                raise
        finally:
            executor.shutdown(wait=not aborted, cancel_futures=True)
        return output

    def run_with_resource_fallback(
        self,
        item: Any,
        candidates: Iterable[tuple[str, Callable[[Any], Any]]],
        *,
        on_failure: Callable[[str, BaseException], None] | None = None,
    ) -> Any:
        """Run one unit through ordered adapters, reacquiring each resource.

        Each candidate gets its own governor lease via ``_run_one``. Resource
        pauses remain visible to the governor; ordinary adapter failures move
        to the next candidate without retaining the previous resource lease.
        """
        failures: list[str] = []
        for resource, function in candidates:
            try:
                return self._run_one(str(resource), function, item)
            except Exception as exc:
                from novelfinder.services.runtime_resource_governor import ResourceGuardPause
                if isinstance(exc, ResourceGuardPause):
                    raise
                failures.append(f"{resource}:{type(exc).__name__}:{str(exc)[:300]}")
                if on_failure is not None:
                    on_failure(str(resource), exc)
        raise RuntimeError("RESOURCE_FALLBACK_EXHAUSTED: " + " | ".join(failures))

    def snapshot(self) -> dict[str, Any]:
        with self._metric_lock:
            metrics = {
                key: {
                    **asdict(value),
                    "average_seconds": round(value.average_seconds, 4),
                    "average_queue_wait_seconds": round(
                        value.average_queue_wait_seconds, 4
                    ),
                    "average_execution_seconds": round(
                        value.average_execution_seconds, 4
                    ),
                }
                for key, value in self._metrics.items()
            }
        return {
            "config": asdict(self.config),
            "limits": dict(self._limits),
            "metrics": metrics,
        }
