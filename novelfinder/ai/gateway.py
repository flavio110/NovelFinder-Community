"""
novelfinder.ai.gateway — AI gateway protocol and fake implementation.

Rules (NF-028):
  AI-01: effective engine always recorded; fallback only when allow_fallback=True.
  AI-02: cost reservation (reserve → call → reconcile); unknown result conserves reserve.
  AI-04: refusal propagates; schema validation before returning; refusal never
         auto-routes to a different provider to bypass restriction.
"""
from __future__ import annotations

import json
from typing import Dict, List, Optional, Protocol

from novelfinder.ai.models import (
    AICallStatus,
    AIRequest,
    AIResponse,
    AIUsage,
)


class AIGateway(Protocol):
    """Minimal contract every AI gateway must satisfy."""

    def call(self, request: AIRequest) -> AIResponse:
        ...


# ---------------------------------------------------------------------------
# Cost reservation ledger (AI-02)
# ---------------------------------------------------------------------------


class CostReservation:
    """
    Tracks an in-flight cost reservation.

    A reservation claims up to *ceiling_usd* from the available budget.
    It must be reconciled with the actual cost once the call completes;
    until then the reserved amount is considered spent.
    """

    def __init__(self, reservation_id: str, ceiling_usd: float) -> None:
        if ceiling_usd < 0:
            raise ValueError("ceiling_usd must be >= 0")
        self.reservation_id = reservation_id
        self.ceiling_usd = ceiling_usd
        self._reconciled = False
        self._actual_cost: Optional[float] = None

    def reconcile(self, actual_cost: Optional[float]) -> float:
        """
        Finalise the reservation.  Returns the released amount (ceiling - actual).

        If *actual_cost* is None (result unknown), the full ceiling is kept
        consumed — AI-02 requirement: unknown result must not release the ceiling.
        """
        if self._reconciled:
            raise RuntimeError(f"Reservation {self.reservation_id} already reconciled")
        self._reconciled = True
        if actual_cost is None:
            self._actual_cost = self.ceiling_usd  # conservative: treat as fully spent
            return 0.0
        self._actual_cost = actual_cost
        return max(0.0, self.ceiling_usd - actual_cost)

    @property
    def is_reconciled(self) -> bool:
        return self._reconciled


class BudgetLedger:
    """
    Simple in-memory budget ledger for the AI gateway tests.

    Tracks outstanding reservations and raises BudgetExceededError when
    the available balance would go below zero.
    """

    def __init__(self, budget_usd: float) -> None:
        self._budget = budget_usd
        self._reserved: float = 0.0
        self._reservations: Dict[str, CostReservation] = {}

    @property
    def available_usd(self) -> float:
        return self._budget - self._reserved

    def reserve(self, reservation_id: str, ceiling_usd: float) -> CostReservation:
        if ceiling_usd > self.available_usd:
            raise BudgetExceededError(
                f"Cannot reserve {ceiling_usd:.4f} USD; only {self.available_usd:.4f} available"
            )
        reservation = CostReservation(reservation_id, ceiling_usd)
        self._reservations[reservation_id] = reservation
        self._reserved += ceiling_usd
        return reservation

    def reconcile(self, reservation_id: str, actual_cost: Optional[float]) -> None:
        reservation = self._reservations.pop(reservation_id, None)
        if reservation is None:
            raise KeyError(f"Unknown reservation: {reservation_id!r}")
        released = reservation.reconcile(actual_cost)
        self._reserved -= reservation.ceiling_usd
        # actual deduction: ceiling was held; now deduct actual and free the rest
        self._budget -= (reservation.ceiling_usd - released)


class BudgetExceededError(Exception):
    pass


# ---------------------------------------------------------------------------
# Engine authorization registry (AI-01)
# ---------------------------------------------------------------------------


class EngineRegistry:
    """
    Tracks which engines are authorized and available.

    An unauthorized engine is never used — not even as a fallback (AI-01).
    """

    def __init__(self, authorized: List[str], available: List[str]) -> None:
        self._authorized: frozenset[str] = frozenset(authorized)
        self._available: frozenset[str] = frozenset(available)

    def is_authorized(self, engine_name: str) -> bool:
        return engine_name in self._authorized

    def is_available(self, engine_name: str) -> bool:
        return engine_name in self._available and engine_name in self._authorized

    def default_available(self) -> Optional[str]:
        for name in sorted(self._available):
            if name in self._authorized:
                return name
        return None


class EngineNotAuthorizedError(Exception):
    pass


class EngineUnavailableError(Exception):
    pass


# ---------------------------------------------------------------------------
# Schema validation (AI-04)
# ---------------------------------------------------------------------------


def _validate_schema(content: str, schema: dict) -> list[str]:
    """
    Minimal JSON schema validation — checks required keys and types.

    Returns a list of error strings; empty list means valid.
    Supports only {type: object, required: [...], properties: {k: {type: ...}}}.
    """
    errors: list[str] = []
    try:
        parsed = json.loads(content)
    except (json.JSONDecodeError, ValueError) as exc:
        errors.append(f"JSON parse error: {exc}")
        return errors

    if schema.get("type") == "object":
        if not isinstance(parsed, dict):
            errors.append(f"Expected object, got {type(parsed).__name__}")
            return errors
        for key in schema.get("required", []):
            if key not in parsed:
                errors.append(f"Missing required key: {key!r}")
        for key, prop_schema in schema.get("properties", {}).items():
            if key in parsed:
                expected_type = prop_schema.get("type")
                if expected_type == "string" and not isinstance(parsed[key], str):
                    errors.append(f"Key {key!r} expected string, got {type(parsed[key]).__name__}")
                elif expected_type == "integer" and not isinstance(parsed[key], int):
                    errors.append(f"Key {key!r} expected integer, got {type(parsed[key]).__name__}")
                elif expected_type == "array" and not isinstance(parsed[key], list):
                    errors.append(f"Key {key!r} expected array, got {type(parsed[key]).__name__}")

    return errors


# ---------------------------------------------------------------------------
# Fake AI gateway (for tests)
# ---------------------------------------------------------------------------


class FakeAIProvider:
    """
    Configurable fake AI provider for tests.

    Each entry in *responses* maps a request_id to the fake response content.
    None means refusal.  An empty dict means every request raises a network error.
    """

    def __init__(
        self,
        *,
        engine_name: str,
        responses: Optional[Dict[str, Optional[str]]] = None,
        raise_network_error: bool = False,
        tokens_per_call: int = 100,
        cost_per_call: float = 0.001,
    ) -> None:
        self.engine_name = engine_name
        self.responses = responses or {}
        self.raise_network_error = raise_network_error
        self.tokens_per_call = tokens_per_call
        self.cost_per_call = cost_per_call
        self.call_count: int = 0

    def call(self, request: AIRequest) -> tuple[Optional[str], Optional[str], AIUsage, float]:
        """
        Returns (content, refusal_reason, usage, cost_usd).
        content=None with refusal_reason set → refusal.
        """
        self.call_count += 1
        if self.raise_network_error:
            raise ConnectionError(f"Fake network error from {self.engine_name}")
        content = self.responses.get(request.request_id, "default fake response")
        if content is None:
            return None, "Policy refusal by fake engine", AIUsage(0, 0), 0.0
        usage = AIUsage(
            prompt_tokens=self.tokens_per_call // 2,
            completion_tokens=self.tokens_per_call // 2,
        )
        return content, None, usage, self.cost_per_call


class AuthorizedAIGateway:
    """
    AI gateway that enforces engine authorization, budget, and schema rules.

    This is the core contract object tested by NF-028.
    """

    def __init__(
        self,
        registry: EngineRegistry,
        providers: Dict[str, FakeAIProvider],
        ledger: Optional[BudgetLedger] = None,
    ) -> None:
        self._registry = registry
        self._providers = providers
        self._ledger = ledger

    def call(self, request: AIRequest) -> AIResponse:
        # Step 1: resolve engine (AI-01)
        engine = self._resolve_engine(request)

        # Step 2: reserve budget if ceiling set (AI-02)
        reservation = None
        if self._ledger is not None and request.cost_ceiling_usd is not None:
            try:
                reservation = self._ledger.reserve(
                    request.request_id, request.cost_ceiling_usd
                )
            except BudgetExceededError as exc:
                return AIResponse(
                    request_id=request.request_id,
                    status=AICallStatus.BUDGET_EXCEEDED,
                    effective_engine=engine,
                    refusal_reason=str(exc),
                )

        # Step 3: call the provider
        provider = self._providers[engine]
        actual_cost: Optional[float] = None
        try:
            content, refusal_reason, usage, actual_cost = provider.call(request)
        except ConnectionError as exc:
            if reservation is not None:
                self._ledger.reconcile(request.request_id, None)  # type: ignore[union-attr]
            return AIResponse(
                request_id=request.request_id,
                status=AICallStatus.NETWORK_ERROR,
                effective_engine=engine,
                refusal_reason=str(exc),
            )

        # Step 4: reconcile budget (AI-02)
        if reservation is not None:
            self._ledger.reconcile(request.request_id, actual_cost)  # type: ignore[union-attr]

        # Step 5: surface refusal without evasion (AI-04)
        if refusal_reason is not None:
            return AIResponse(
                request_id=request.request_id,
                status=AICallStatus.REFUSED,
                effective_engine=engine,
                refusal_reason=refusal_reason,
                usage=usage,
                cost_usd=actual_cost,
            )

        # Step 6: validate schema if requested (AI-04)
        if request.expected_schema is not None and content is not None:
            errors = _validate_schema(content, request.expected_schema)
            if errors:
                return AIResponse(
                    request_id=request.request_id,
                    status=AICallStatus.SCHEMA_ERROR,
                    effective_engine=engine,
                    content=content,
                    usage=usage,
                    cost_usd=actual_cost,
                    schema_errors=tuple(errors),
                )

        return AIResponse(
            request_id=request.request_id,
            status=AICallStatus.SUCCESS,
            effective_engine=engine,
            content=content,
            usage=usage,
            cost_usd=actual_cost,
        )

    def _resolve_engine(self, request: AIRequest) -> str:
        """Resolve the engine to use, enforcing authorization rules (AI-01)."""
        requested = request.engine_name

        if requested is not None:
            if not self._registry.is_authorized(requested):
                raise EngineNotAuthorizedError(
                    f"Engine {requested!r} is not authorized"
                )
            if self._registry.is_available(requested):
                return requested
            # Requested engine authorized but unavailable
            if not request.allow_fallback:
                raise EngineUnavailableError(
                    f"Engine {requested!r} is unavailable and fallback is disabled"
                )
            # Fallback: find another authorized + available engine
            fallback = self._registry.default_available()
            if fallback is None:
                raise EngineUnavailableError("No authorized engine available for fallback")
            return fallback

        # No engine specified — use gateway default
        default = self._registry.default_available()
        if default is None:
            raise EngineUnavailableError("No authorized engine available")
        return default
