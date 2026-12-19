"""
novelfinder.research — search strategy and gateway.

Public API::

    from novelfinder.research import (
        NetworkSearchError,
        SearchGateway,
        CachingSearchGateway,
        SequenceSearchGateway,
        StopReason,
        SearchBudget,
        SearchAttemptRecord,
        SearchStrategyOutcome,
        run_search_strategy,
    )
"""
from novelfinder.research.gateway import (
    CachingSearchGateway,
    NetworkSearchError,
    SearchGateway,
    SequenceSearchGateway,
)
from novelfinder.research.strategy import (
    SearchAttemptRecord,
    SearchBudget,
    SearchStrategyOutcome,
    StopReason,
    run_search_strategy,
)

__all__ = [
    "NetworkSearchError",
    "SearchGateway",
    "CachingSearchGateway",
    "SequenceSearchGateway",
    "StopReason",
    "SearchBudget",
    "SearchAttemptRecord",
    "SearchStrategyOutcome",
    "run_search_strategy",
]
