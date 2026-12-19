"""
novelfinder.queue.job_throughput — JOB-06: concurrent job-processing throughput probe.

Contract invariants:
  - Under N concurrent workers sharing one WorkQueue db file, no job is claimed twice
    (duplicate_claims == 0 is a hard guarantee backed by SQLite BEGIN IMMEDIATE)
  - All PENDING jobs eventually reach a terminal state (DONE or FAILED)
    when workers run to completion
  - ThroughputProbe requires a *file-backed* db_path because SQLite :memory: creates
    a separate in-process database per connection; shared concurrency needs a file
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Set

from novelfinder.queue.work_queue import WorkQueue


@dataclass
class ThroughputReport:
    total_jobs: int
    completed: int
    failed_permanent: int
    duplicate_claims: int
    total_elapsed_ms: float

    @property
    def all_terminal(self) -> bool:
        return (self.completed + self.failed_permanent) == self.total_jobs

    @property
    def throughput_jobs_per_sec(self) -> float:
        if self.total_elapsed_ms <= 0:
            return 0.0
        return self.total_jobs / (self.total_elapsed_ms / 1000.0)


class ThroughputProbe:
    """
    Enqueues n_jobs into a file-backed WorkQueue, then launches n_workers threads
    to process them concurrently.  Returns a ThroughputReport when all threads finish.

    Usage:
        probe = ThroughputProbe(db_path="C:/tmp/nf064-load.db")
        report = probe.run(n_jobs=100, n_workers=8)
        assert report.duplicate_claims == 0
        assert report.all_terminal
    """

    def __init__(self, db_path: str) -> None:
        if db_path == ":memory:":
            raise ValueError(
                "ThroughputProbe requires a file-backed db_path; "
                ":memory: creates isolated per-connection databases."
            )
        self._db_path = db_path

    def run(
        self,
        n_jobs: int,
        n_workers: int,
        lease_duration_s: float = 30.0,
    ) -> ThroughputReport:
        secret = b"throughput-probe-nf064"
        claimed_ids: Set[str] = set()
        duplicate_count = 0
        lock = threading.Lock()
        completed = 0
        failed_permanent = 0

        # Enqueue all jobs before launching workers
        with WorkQueue(self._db_path, secret=secret) as enqueuer:
            for i in range(n_jobs):
                enqueuer.enqueue(
                    "load-test",
                    {"seq": i},
                    job_id=f"job-{i:06d}",
                    max_retries=0,  # fail immediately, no retries — keeps test fast
                )

        def worker(worker_id: str) -> None:
            nonlocal duplicate_count, completed, failed_permanent
            with WorkQueue(self._db_path, secret=secret) as q:
                while True:
                    record = q.claim(worker_id=worker_id, lease_duration_s=lease_duration_s)
                    if record is None:
                        break
                    with lock:
                        if record.job_id in claimed_ids:
                            duplicate_count += 1
                        else:
                            claimed_ids.add(record.job_id)
                    try:
                        q.complete(record.job_id, record.lease_token)
                        with lock:
                            completed += 1
                    except Exception:
                        with lock:
                            failed_permanent += 1

        start = time.monotonic()
        threads = [
            threading.Thread(target=worker, args=(f"w-{i}",), daemon=True)
            for i in range(n_workers)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60.0)
        elapsed_ms = (time.monotonic() - start) * 1000.0

        return ThroughputReport(
            total_jobs=n_jobs,
            completed=completed,
            failed_permanent=failed_permanent,
            duplicate_claims=duplicate_count,
            total_elapsed_ms=elapsed_ms,
        )
