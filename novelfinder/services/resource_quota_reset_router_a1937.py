from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import math
from typing import Any, Iterable


@dataclass(frozen=True)
class RouteCandidate:
    provider: str
    model_id: str = ""
    capability: str = ""
    local: bool = False
    verified_free: bool = False
    qualified_zero_cost: bool = False
    credential_ready: bool = True
    blocked: bool = False
    revoked: bool = False
    rate_limited: bool = False
    quota_exhausted: bool = False
    retry_after_seconds: float | None = None
    quota_remaining: float | None = None
    quota_limit: float | None = None
    reset_at: str | None = None
    reset_period_seconds: float | None = None
    quality_score: float = 0.5
    reliability_score: float = 0.5
    latency_ms: float | None = None
    metered: bool = False
    estimated_cost: float | None = None


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def quota_reset_signals(route: RouteCandidate, *, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    reset_dt = _parse_time(route.reset_at)
    seconds_to_reset = None
    if reset_dt is not None:
        seconds_to_reset = max(0.0, (reset_dt - now).total_seconds())

    remaining_ratio = None
    if route.quota_remaining is not None and route.quota_limit not in (None, 0):
        remaining_ratio = _clamp(float(route.quota_remaining) / max(float(route.quota_limit), 1e-12))

    time_fraction = None
    if seconds_to_reset is not None and route.reset_period_seconds not in (None, 0):
        time_fraction = _clamp(seconds_to_reset / max(float(route.reset_period_seconds), 1e-12))

    # Pressure rises only when real telemetry says usable quota remains and reset is approaching.
    # Missing quota/reset telemetry is neutral; it is never guessed.
    reset_urgency = 0.0
    if remaining_ratio is not None and time_fraction is not None:
        reset_urgency = _clamp(remaining_ratio * (1.0 - time_fraction))
    elif remaining_ratio is not None:
        reset_urgency = 0.25 * remaining_ratio

    conserve_pressure = 0.0
    if remaining_ratio is not None and time_fraction is not None:
        conserve_pressure = _clamp((1.0 - remaining_ratio) * time_fraction)

    return {
        "seconds_to_reset": seconds_to_reset,
        "remaining_ratio": remaining_ratio,
        "time_fraction": time_fraction,
        "reset_urgency": reset_urgency,
        "conserve_pressure": conserve_pressure,
    }


def eligibility(route: RouteCandidate, *, allow_metered: bool = False) -> tuple[bool, str]:
    if route.blocked:
        return False, "provider_blocked"
    if route.revoked:
        return False, "provider_revoked"
    if not route.credential_ready and not route.local:
        return False, "credential_not_ready"
    if route.rate_limited:
        return False, "provider_rate_limited"
    if route.quota_exhausted:
        return False, "quota_exhausted"
    if route.retry_after_seconds is not None and float(route.retry_after_seconds) > 0:
        return False, "retry_after_active"
    if route.local:
        return True, "local_route"
    if route.qualified_zero_cost or route.verified_free:
        return True, "verified_free_route"
    if route.metered and allow_metered:
        return True, "metered_route_explicitly_allowed"
    return False, "not_verified_free_or_authorized"


def route_score(route: RouteCandidate, *, allow_metered: bool = False, now: datetime | None = None) -> dict[str, Any]:
    ok, reason = eligibility(route, allow_metered=allow_metered)
    signals = quota_reset_signals(route, now=now)
    if not ok:
        return {"eligible": False, "reason": reason, "score": -math.inf, "signals": signals}

    quality = _clamp(route.quality_score)
    reliability = _clamp(route.reliability_score)
    latency = 0.5 if route.latency_ms is None else 1.0 / (1.0 + max(0.0, float(route.latency_ms)) / 1000.0)

    native_bonus = 0.22 if route.local else 0.0
    free_bonus = 0.18 if (route.verified_free or route.qualified_zero_cost) else 0.0
    zero_cost_bonus = 0.08 if route.qualified_zero_cost else 0.0
    reset_bonus = 0.30 * float(signals["reset_urgency"] or 0.0)
    conserve_penalty = 0.22 * float(signals["conserve_pressure"] or 0.0)

    cost_penalty = 0.0
    if route.metered:
        # A1.9.37 does not authorize spend. If a metered route is supplied by an already-authorized
        # caller, a known positive cost still lowers its score versus free/local routes.
        if route.estimated_cost is None:
            cost_penalty = 0.30
        else:
            cost_penalty = min(0.50, max(0.0, float(route.estimated_cost)))

    score = (
        0.34 * quality
        + 0.28 * reliability
        + 0.16 * latency
        + native_bonus
        + free_bonus
        + zero_cost_bonus
        + reset_bonus
        - conserve_penalty
        - cost_penalty
    )
    return {
        "eligible": True,
        "reason": reason,
        "score": round(score, 8),
        "signals": signals,
        "components": {
            "quality": quality,
            "reliability": reliability,
            "latency": latency,
            "native_bonus": native_bonus,
            "free_bonus": free_bonus,
            "zero_cost_bonus": zero_cost_bonus,
            "reset_bonus": reset_bonus,
            "conserve_penalty": conserve_penalty,
            "cost_penalty": cost_penalty,
        },
    }


def rank_routes(routes: Iterable[RouteCandidate], *, allow_metered: bool = False, now: datetime | None = None) -> list[dict[str, Any]]:
    ranked = []
    for route in routes:
        result = route_score(route, allow_metered=allow_metered, now=now)
        ranked.append({"route": asdict(route), **result})
    ranked.sort(key=lambda row: (bool(row["eligible"]), float(row["score"])), reverse=True)
    return ranked


def choose_route(routes: Iterable[RouteCandidate], *, allow_metered: bool = False, now: datetime | None = None) -> dict[str, Any]:
    ranked = rank_routes(routes, allow_metered=allow_metered, now=now)
    for row in ranked:
        if row["eligible"]:
            return {"selected": row, "ranked": ranked}
    return {"selected": None, "ranked": ranked}
