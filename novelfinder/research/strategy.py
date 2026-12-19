"""
novelfinder.research.strategy — budget-controlled search strategy.

``run_search_strategy`` executes a search gateway up to ``SearchBudget.max_attempts``
times, stopping early when:
  - A result is found (``StopReason.FOUND``).
  - The attempt budget is exhausted (``StopReason.BUDGET_EXHAUSTED``).
  - The deadline is exceeded before the next attempt (``StopReason.DEADLINE_EXCEEDED``).

Every attempt is recorded in ``SearchStrategyOutcome.attempts``, including
failed (``NetworkSearchError``) attempts. The error description is stored so
callers can distinguish transient failures from definitive negatives (RES-02).

``best_result`` is the first successful non-None response. ``None`` here means
"no positive result found" — it does NOT mean "work definitively not found",
because network errors may have prevented a real answer from arriving.
"""
from __future__ import annotations

import enum
import time
from dataclasses import dataclass
from typing import Callable, Optional

from novelfinder.research.gateway import NetworkSearchError, SearchGateway


class StopReason(enum.Enum):
    FOUND = "found"
    BUDGET_EXHAUSTED = "budget_exhausted"
    DEADLINE_EXCEEDED = "deadline_exceeded"


@dataclass(frozen=True)
class SearchAttemptRecord:
    """Record of one search attempt."""

    attempt_number: int
    query: str
    result: Optional[str]
    network_error: Optional[str]

    @property
    def succeeded(self) -> bool:
        return self.network_error is None

    @property
    def found(self) -> bool:
        return self.network_error is None and self.result is not None


@dataclass(frozen=True)
class SearchBudget:
    """Controls how many attempts the strategy may make."""

    max_attempts: int
    deadline_ts: Optional[float] = None

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError(f"max_attempts must be >= 1, got {self.max_attempts}")


@dataclass(frozen=True)
class SearchStrategyOutcome:
    """
    Result of ``run_search_strategy``.

    Attributes
    ----------
    attempts:
        Every attempt made, in order. May include network errors.
    stop_reason:
        Why the strategy stopped.
    best_result:
        First non-None successful result, or ``None`` if none was found.
        ``None`` here does NOT mean the work definitively does not exist —
        all attempts may have failed with network errors.
    """

    attempts: tuple[SearchAttemptRecord, ...]
    stop_reason: StopReason
    best_result: Optional[str]


def run_search_strategy(
    query: str,
    gateway: SearchGateway,
    budget: SearchBudget,
    *,
    _now: Optional[Callable[[], float]] = None,
) -> SearchStrategyOutcome:
    """
    Execute the search strategy within the given budget.

    Parameters
    ----------
    query:
        The search query to execute on each attempt.
    gateway:
        Search backend to call.
    budget:
        Limits on attempts and optional wall-clock deadline.
    _now:
        Clock override for testing (defaults to ``time.time``).

    Returns
    -------
    SearchStrategyOutcome
        All attempts and the reason the strategy stopped.
    """
    now = _now or time.time
    attempts: list[SearchAttemptRecord] = []
    best_result: Optional[str] = None

    for attempt_number in range(1, budget.max_attempts + 1):
        if budget.deadline_ts is not None and now() >= budget.deadline_ts:
            return SearchStrategyOutcome(
                attempts=tuple(attempts),
                stop_reason=StopReason.DEADLINE_EXCEEDED,
                best_result=best_result,
            )

        try:
            result = gateway.search(query)
            record = SearchAttemptRecord(
                attempt_number=attempt_number,
                query=query,
                result=result,
                network_error=None,
            )
            attempts.append(record)

            if result is not None:
                best_result = result
                return SearchStrategyOutcome(
                    attempts=tuple(attempts),
                    stop_reason=StopReason.FOUND,
                    best_result=best_result,
                )
            # result is None = definitive not-found from backend; keep trying
            # (another gateway/attempt might have a different response)

        except NetworkSearchError as exc:
            record = SearchAttemptRecord(
                attempt_number=attempt_number,
                query=query,
                result=None,
                network_error=str(exc) or "NetworkSearchError",
            )
            attempts.append(record)
            # Network error is not a definitive negative — continue (RES-02)

    return SearchStrategyOutcome(
        attempts=tuple(attempts),
        stop_reason=StopReason.BUDGET_EXHAUSTED,
        best_result=best_result,
    )
