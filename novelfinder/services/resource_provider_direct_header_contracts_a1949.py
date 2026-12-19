from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Any, Mapping
import re

VERSION = "A1.9.49"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _headers(value: Mapping[str, Any] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, item in dict(value or {}).items():
        out[str(key).strip().casefold()] = str(item).strip()
    return out


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _duration_seconds(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(0.0, float(value))
    text = str(value).strip().casefold()
    if not text:
        return None
    direct = _number(text)
    if direct is not None:
        return max(0.0, direct)
    total = 0.0
    matched = False
    for amount, unit in re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*(ms|s|m|h)", text):
        matched = True
        n = float(amount)
        if unit == "ms": total += n / 1000.0
        elif unit == "s": total += n
        elif unit == "m": total += n * 60.0
        elif unit == "h": total += n * 3600.0
    return total if matched else None


def _body_mapping(body: Any) -> Mapping[str, Any]:
    return body if isinstance(body, Mapping) else {}


def _gemini_details(body: Any) -> list[Mapping[str, Any]]:
    root = _body_mapping(body)
    err = root.get("error")
    if not isinstance(err, Mapping):
        return []
    details = err.get("details")
    return [x for x in details if isinstance(x, Mapping)] if isinstance(details, list) else []


def _type_name(node: Mapping[str, Any]) -> str:
    return str(node.get("@type") or node.get("type") or "").casefold()


@dataclass(slots=True)
class ProviderDirectContract:
    provider: str
    http_status: int | None = None
    rate_limited: bool | None = None
    quota_exhausted: bool | None = None
    retry_after_seconds: float | None = None
    request_limit: float | None = None
    request_remaining: float | None = None
    request_reset_seconds: float | None = None
    token_limit: float | None = None
    token_remaining: float | None = None
    token_reset_seconds: float | None = None
    budget_limit: float | None = None
    budget_remaining: float | None = None
    budget_reset_kind: str | None = None
    generic_rate_remaining: float | None = None
    has_router_signal: bool = False
    has_budget_signal: bool = False
    raw_direct_signal_names: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    observed_at: str = ""
    version: str = VERSION

    def router_mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.request_limit is not None:
            out["quota_limit"] = self.request_limit
        if self.request_remaining is not None:
            out["quota_remaining"] = self.request_remaining
            if self.request_remaining <= 0:
                out["quota_exhausted"] = True
        if self.request_reset_seconds is not None:
            out["reset_period_seconds"] = self.request_reset_seconds
        if self.retry_after_seconds is not None:
            out["retry_after_seconds"] = self.retry_after_seconds
        if self.rate_limited is not None:
            out["rate_limited"] = self.rate_limited
        if self.quota_exhausted is not None:
            out["quota_exhausted"] = self.quota_exhausted
        return out


def normalize_provider_contract(
    provider: str,
    http_status: int | None,
    headers: Mapping[str, Any] | None = None,
    body: Any = None,
) -> dict[str, Any]:
    p = str(provider or "").strip().casefold()
    h = _headers(headers)
    status = int(http_status) if isinstance(http_status, int) else None
    signals: list[str] = []
    notes: list[str] = []
    kw: dict[str, Any] = {"provider": p, "http_status": status, "observed_at": _now()}

    # HTTP 429 is itself a direct hard-stop signal. Do not parse prose for numeric quotas.
    if status == 429:
        kw["rate_limited"] = True
        signals.append("http_status:429")
        retry = policy_dynamic_value('dyn_c4a9b76dd6a091017699a69a', _duration_seconds(h.get("retry-after")))
        if retry is not None:
            kw["retry_after_seconds"] = retry
            signals.append("header:retry-after")

    if p == "groq":
        mapping = {
            "x-ratelimit-limit-requests": ("request_limit", _number),
            "x-ratelimit-remaining-requests": ("request_remaining", _number),
            "x-ratelimit-reset-requests": ("request_reset_seconds", _duration_seconds),
            "x-ratelimit-limit-tokens": ("token_limit", _number),
            "x-ratelimit-remaining-tokens": ("token_remaining", _number),
            "x-ratelimit-reset-tokens": ("token_reset_seconds", _duration_seconds),
        }
        for name, (field, parser) in mapping.items():
            if name in h:
                parsed = parser(h.get(name))
                if parsed is not None:
                    kw[field] = parsed
                    signals.append("header:" + name)

    elif p == "openrouter":
        root = _body_mapping(body)
        data = root.get("data") if isinstance(root.get("data"), Mapping) else root
        if isinstance(data, Mapping):
            limit = policy_dynamic_value('dyn_42a648a9d33e6679a360e3d5', _number(data.get("limit")))
            remaining = _number(data.get("limit_remaining"))
            reset_kind = data.get("limit_reset")
            if limit is not None:
                kw["budget_limit"] = limit
                signals.append("body:data.limit")
            if remaining is not None:
                kw["budget_remaining"] = remaining
                signals.append("body:data.limit_remaining")
            if reset_kind is not None:
                kw["budget_reset_kind"] = str(reset_kind)
                signals.append("body:data.limit_reset")
            if isinstance(data.get("rate_limit"), Mapping):
                notes.append("openrouter_rate_limit_object_deprecated_ignored")

    elif p == "mistral":
        # Official docs expose X-RateLimit-Remaining but do not qualify its
        # dimension here as request-count versus token-count. Preserve as generic only.
        if "x-ratelimit-remaining" in h:
            remaining = _number(h.get("x-ratelimit-remaining"))
            if remaining is not None:
                kw["generic_rate_remaining"] = remaining
                signals.append("header:x-ratelimit-remaining")
                notes.append("mistral_generic_remaining_not_router_canonical")

    elif p == "gemini":
        # Structured error details are direct machine-readable evidence.
        for item in _gemini_details(body):
            t = _type_name(item)
            if "retryinfo" in t:
                retry = policy_dynamic_value('dyn_0a67d4d4083a15e4ebbf918f', _duration_seconds(item.get("retryDelay") or item.get("retry_delay")))
                if retry is not None:
                    kw["retry_after_seconds"] = retry
                    signals.append("body:error.details.RetryInfo.retryDelay")
            elif "quotafailure" in t:
                kw["quota_exhausted"] = True
                signals.append("body:error.details.QuotaFailure")

    elif p in {"cohere", "nvidia_nim"}:
        # No numeric quota is inferred from provider documentation or error prose.
        pass

    result = ProviderDirectContract(**kw)
    result.raw_direct_signal_names = tuple(signals)
    result.notes = tuple(notes)
    router = result.router_mapping()
    result.has_router_signal = bool(router)
    result.has_budget_signal = policy_dynamic_value('dyn_8cc2ec29a609bc0bbec8403b', any(
        x is not None for x in (result.budget_limit, result.budget_remaining, result.budget_reset_kind)
    ))
    return asdict(result)


def router_mapping(contract: Mapping[str, Any]) -> dict[str, Any]:
    allowed = ['quota_limit', 'quota_remaining', 'reset_period_seconds', 'retry_after_seconds', 'rate_limited', 'quota_exhausted']
    out: dict[str, Any] = {}
    direct = {
        "quota_limit": contract.get("request_limit"),
        "quota_remaining": contract.get("request_remaining"),
        "reset_period_seconds": contract.get("request_reset_seconds"),
        "retry_after_seconds": contract.get("retry_after_seconds"),
        "rate_limited": contract.get("rate_limited"),
        "quota_exhausted": contract.get("quota_exhausted"),
    }
    for key in allowed:
        if direct.get(key) is not None:
            out[key] = direct[key]
    if out.get("quota_remaining") is not None and float(out["quota_remaining"]) <= 0:
        out["quota_exhausted"] = True
    return out
