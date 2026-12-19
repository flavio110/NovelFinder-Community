"""
novelfinder.queue.job_state — job record types and state machine.

Valid transitions:
  PENDING  → RUNNING  (claim)
  RUNNING  → DONE     (complete)
  RUNNING  → PENDING  (fail with retries left)
  RUNNING  → FAILED   (fail, retries exhausted OR explicit permanent failure)
  RUNNING  → STALLED  (recover_stalled detects expired lease — internal only)
  STALLED  → PENDING  (recover_stalled requeues)
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Optional


class JobState(enum.Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"
    STALLED = "STALLED"


@dataclass(frozen=True)
class JobRecord:
    job_id: str
    kind: str
    payload: dict
    state: JobState
    created_at: float
    claimed_at: Optional[float] = None
    completed_at: Optional[float] = None
    failed_at: Optional[float] = None
    lease_expires_at: Optional[float] = None
    worker_id: Optional[str] = None
    retry_count: int = 0
    max_retries: int = 3
    error: Optional[str] = None

    def is_active(self) -> bool:
        return self.state == JobState.RUNNING

    def is_terminal(self) -> bool:
        return self.state in (JobState.DONE, JobState.FAILED)

    def has_retries_left(self) -> bool:
        return self.retry_count < self.max_retries
