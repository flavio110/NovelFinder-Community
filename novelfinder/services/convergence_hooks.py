from __future__ import annotations

from pathlib import Path

from .convergence_kernel import ProgressVector


def file_progress(path: str | Path | None, *, completed: int = 0, produced: int = 0,
                  checkpoint_seq: int = 0, heartbeat_seq: int = 0, queue_remaining: int = 0) -> ProgressVector:
    size = 0
    if path:
        try:
            size = Path(path).stat().st_size
        except OSError:
            size = 0
    return ProgressVector(completed_units=completed, produced_units=produced, output_bytes=size,
                          checkpoint_seq=checkpoint_seq, heartbeat_seq=heartbeat_seq,
                          queue_remaining=queue_remaining)


def semantic_context_key(*, stage: str, language: str = "", backend: str = "", duration_seconds: float = 0.0) -> str:
    if duration_seconds <= 60:
        bucket = "short_le_60s"
    elif duration_seconds <= 360:
        bucket = "medium_60_360s"
    else:
        bucket = "long_gt_360s"
    return f"{stage}|{language}|{backend}|{bucket}"
