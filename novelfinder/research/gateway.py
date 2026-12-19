"""
novelfinder.research.gateway — search gateway protocol and adapters.

``SearchGateway`` is a protocol for any search backend. It returns a result
string, ``None`` (work definitively not found), or raises ``NetworkSearchError``
for transient failures.

Key invariant (RES-02): ``NetworkSearchError`` is transient — callers must NOT
record a network error as a definitive "not found". ``CachingSearchGateway``
enforces this by only caching successful results (including ``None`` = definitive
not-found from the backend), never caching errors.
"""
from __future__ import annotations

from typing import Optional, Protocol


class NetworkSearchError(Exception):
    """Transient search failure — not a definitive negative result for the work."""


class SearchGateway(Protocol):
    """Protocol for search backends."""

    def search(self, query: str) -> Optional[str]:
        """
        Search for a work.

        Returns
        -------
        str
            Non-empty result text when the work is found.
        None
            Definitive negative — backend confirmed the work is not there.

        Raises
        ------
        NetworkSearchError
            Transient error (timeout, rate limit, connectivity) — caller should
            NOT record this as "work not found".
        """
        ...


class CachingSearchGateway:
    """
    Wraps a ``SearchGateway`` and caches successful lookups.

    Rules:
    - A successful result (str or None) is cached under its query key.
    - A ``NetworkSearchError`` is never cached — the next search attempt
      bypasses the cache and tries the inner gateway again.
    - This guarantees that a transient failure cannot permanently mark a work
      as "not found" in the cache (RES-02).
    """

    def __init__(self, inner: SearchGateway) -> None:
        self._inner = inner
        self._cache: dict[str, Optional[str]] = {}

    def search(self, query: str) -> Optional[str]:
        if query in self._cache:
            return self._cache[query]
        # NetworkSearchError propagates to caller; nothing is written to cache.
        result = self._inner.search(query)
        self._cache[query] = result
        return result

    @property
    def cache(self) -> dict[str, Optional[str]]:
        """Read-only view of the cached results (for inspection in tests)."""
        return dict(self._cache)

    def invalidate(self, query: str) -> None:
        """Remove a cached result, forcing the next search to hit the backend."""
        self._cache.pop(query, None)


class SequenceSearchGateway:
    """
    Test fixture — returns responses from a preset sequence.

    Each entry in ``responses`` is either:
    - A ``str`` — returned as the search result.
    - ``None`` — returned as definitive not-found.
    - A ``NetworkSearchError`` instance — raised (transient failure).

    If the sequence is exhausted, raises ``IndexError`` so tests detect overruns.
    """

    def __init__(self, responses: list) -> None:
        self._responses = list(responses)
        self._index = 0
        self.call_count = 0

    def search(self, query: str) -> Optional[str]:
        if self._index >= len(self._responses):
            raise IndexError(
                f"SequenceSearchGateway: sequence exhausted after {self.call_count} calls"
            )
        response = self._responses[self._index]
        self._index += 1
        self.call_count += 1
        if isinstance(response, NetworkSearchError):
            raise response
        if isinstance(response, Exception):
            raise response
        return response  # str or None
