"""
novelfinder.ai.models — data types for the AI gateway.

Design rules:
  - AI-01: effective_engine always recorded; fallback requires explicit authorization.
  - AI-02: cost reservation precedes the call; reconciliation follows it.
  - AI-04: schema validated before returning; refusal surfaces explicitly.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Any, Optional


class AICallStatus(str, enum.Enum):
    SUCCESS = "success"
    REFUSED = "refused"          # engine refused by policy
    SCHEMA_ERROR = "schema_error"  # response didn't match expected schema
    NETWORK_ERROR = "network_error"  # transient; may retry
    BUDGET_EXCEEDED = "budget_exceeded"


@dataclass(frozen=True)
class AIUsage:
    """Token usage reported by the engine."""
    prompt_tokens: int
    completion_tokens: int

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class AIRequest:
    """
    One request to an AI engine.

    Parameters
    ----------
    request_id:
        Caller-assigned stable ID for deduplication.
    engine_name:
        Requested engine identifier (e.g. "anthropic:claude-sonnet-4-6").
        None means "use gateway default".
    prompt:
        The full prompt text.
    max_tokens:
        Maximum tokens to generate.
    allow_fallback:
        If True, the gateway may use a different engine when the requested
        one is unavailable.  If False, unavailability raises an error (AI-01).
    expected_schema:
        Optional JSON schema dict.  When provided, the gateway validates the
        response against it before returning (AI-04).
    cost_ceiling_usd:
        Maximum acceptable cost for this call.  Gateway reserves this before
        calling and reconciles after (AI-02).  None means "no ceiling".
    """
    request_id: str
    prompt: str
    engine_name: Optional[str] = None
    max_tokens: int = 1024
    allow_fallback: bool = False
    expected_schema: Optional[dict] = None
    cost_ceiling_usd: Optional[float] = None

    def __post_init__(self) -> None:
        if not self.request_id:
            raise ValueError("request_id must not be empty")
        if not self.prompt:
            raise ValueError("prompt must not be empty")
        if self.max_tokens < 1:
            raise ValueError("max_tokens must be >= 1")
        if self.cost_ceiling_usd is not None and self.cost_ceiling_usd < 0:
            raise ValueError("cost_ceiling_usd must be >= 0")


@dataclass(frozen=True)
class AIResponse:
    """
    Result of one AI call.

    Parameters
    ----------
    request_id:
        Echoed from the originating AIRequest.
    status:
        Outcome of the call.
    content:
        Raw response text when status is SUCCESS.  None otherwise.
    effective_engine:
        The engine that actually produced the response (may differ from
        the requested engine when fallback was used — AI-01).
    usage:
        Token usage, when reported by the engine.
    cost_usd:
        Actual cost charged, when known.
    refusal_reason:
        Human-readable reason when status is REFUSED (AI-04).
    schema_errors:
        Validation errors when status is SCHEMA_ERROR (AI-04).
    """
    request_id: str
    status: AICallStatus
    effective_engine: str
    content: Optional[str] = None
    usage: Optional[AIUsage] = None
    cost_usd: Optional[float] = None
    refusal_reason: Optional[str] = None
    schema_errors: Optional[tuple[str, ...]] = None

    def succeeded(self) -> bool:
        return self.status == AICallStatus.SUCCESS
