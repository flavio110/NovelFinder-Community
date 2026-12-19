"""
novelfinder.ai — AI gateway, engine authorization, budget, and schema validation.

Public API::

    from novelfinder.ai import (
        AICallStatus,
        AIRequest,
        AIResponse,
        AIUsage,
        AIGateway,
        AuthorizedAIGateway,
        BudgetLedger,
        BudgetExceededError,
        CostReservation,
        EngineRegistry,
        EngineNotAuthorizedError,
        EngineUnavailableError,
        FakeAIProvider,
    )
"""
from novelfinder.ai.gateway import (
    AuthorizedAIGateway,
    BudgetExceededError,
    BudgetLedger,
    CostReservation,
    EngineNotAuthorizedError,
    EngineRegistry,
    EngineUnavailableError,
    FakeAIProvider,
)
from novelfinder.ai.models import (
    AICallStatus,
    AIRequest,
    AIResponse,
    AIUsage,
)

__all__ = [
    "AICallStatus",
    "AIRequest",
    "AIResponse",
    "AIUsage",
    "AuthorizedAIGateway",
    "BudgetLedger",
    "BudgetExceededError",
    "CostReservation",
    "EngineRegistry",
    "EngineNotAuthorizedError",
    "EngineUnavailableError",
    "FakeAIProvider",
]
