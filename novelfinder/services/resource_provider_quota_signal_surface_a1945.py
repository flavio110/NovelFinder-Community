from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

from datetime import datetime, timezone
import re
from typing import Any, Mapping

from novelfinder.services.resource_provider_direct_header_contracts_a1949 import (
    normalize_provider_contract as _a1949_normalize_provider_contract,
    router_mapping as _a1949_router_mapping,
)

VERSION = "A1.9.45"

# Provider-aware direct signal normalizer.
# It does not parse pricing/free-tier prose and it keeps monetary budget
# metadata separate from request/token quota telemetry.

_GROQ_REQUEST_HEADERS = {
    "limit": "x-ratelimit-limit-requests",
    "remaining": "x-ratelimit-remaining-requests",
    "reset": "x-ratelimit-reset-requests",
}
_GROQ_TOKEN_HEADERS = {
    "limit": "x-ratelimit-limit-tokens",
    "remaining": "x-ratelimit-remaining-tokens",
    "reset": "x-ratelimit-reset-tokens",
}


def _provider(value: Any) -> str:
    p = str(value or "").strip().casefold().replace(" ", "_")
    return {"open_router": "openrouter", "groqcloud": "groq", "google_gemini_api": "gemini"}.get(p, p)


def _headers(value: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    return {str(k).strip().casefold(): v for k, v in value.items()}


def _mapping(value: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    return {str(k).strip().casefold(): v for k, v in value.items()}


def _float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except Exception:
        return None


def _duration_seconds(value: Any) -> float | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    text = str(value).strip().casefold()
    try:
        return max(0.0, float(text))
    except Exception:
        pass
    # Direct duration syntax used by providers such as Groq: 2m59.56s, 7.66s, 1h2m3s.
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m)?(?:(\d+(?:\.\d+)?)s)?", text)
    if not m or not any(x is not None for x in m.groups()):
        return None
    hours = float(m.group(1) or 0)
    minutes = float(m.group(2) or 0)
    seconds = float(m.group(3) or 0)
    return hours * 3600.0 + minutes * 60.0 + seconds


def _nested_data(body: Mapping[str, Any] | None) -> dict[str, Any]:
    b = _mapping(body)
    data = b.get("data")
    if isinstance(data, Mapping):
        return _mapping(data)
    return b



def _a1950_apply_provider_contract(
    out: dict[str, Any],
    provider: str,
    *,
    body: Mapping[str, Any] | None = None,
    headers: Mapping[str, Any] | None = None,
    status_code: int | None = None,
) -> dict[str, Any]:
    """Overlay only direct provider-contract evidence onto the existing A1.9.45 surface."""
    contract = _a1949_normalize_provider_contract(
        str(provider or ""),
        int(status_code) if isinstance(status_code, int) else None,
        headers=headers,
        body=body,
    )
    router = _a1949_router_mapping(contract)

    # Canonical router fields come only from the contract module's whitelist.
    for key in (
        "quota_limit", "quota_remaining", "reset_period_seconds",
        "retry_after_seconds", "rate_limited", "quota_exhausted",
    ):
        value = router.get(key)
        if value is not None:
            out[key] = value

    # Preserve direct dimensions for diagnostics while recorder_mapping remains a
    # canonical whitelist. Token, budget and generic dimensions never cross it.
    for key in (
        "request_limit", "request_remaining", "request_reset_seconds",
        "token_limit", "token_remaining", "token_reset_seconds",
        "budget_limit", "budget_remaining", "budget_reset_kind",
        "generic_rate_remaining",
    ):
        value = contract.get(key)
        if value is not None:
            out[key] = value

    raw = list(out.get("raw_direct_signal_names") or [])
    raw.extend(str(x) for x in (contract.get("raw_direct_signal_names") or []) if str(x))
    out["raw_direct_signal_names"] = sorted(set(raw))

    notes = list(out.get("notes") or [])
    notes.extend(str(x) for x in (contract.get("notes") or []) if str(x))
    out["notes"] = sorted(set(notes))

    out["provider_contract_version"] = contract.get("version")
    out["provider_contract_wiring"] = "A1.9.50"
    out["has_router_signal"] = any(out.get(k) is not None for k in (
        "quota_remaining", "quota_limit", "reset_at", "reset_period_seconds",
        "retry_after_seconds", "rate_limited", "quota_exhausted", "blocked", "revoked",
    ))
    out["has_budget_signal"] = any(out.get(k) is not None for k in (
        "budget_limit", "budget_remaining", "budget_reset_kind",
    ))
    return out

def normalize_direct_surface(
    provider: str,
    *,
    body: Mapping[str, Any] | None = None,
    headers: Mapping[str, Any] | None = None,
    status_code: int | None = None,
    source_ref: str = "",
) -> dict[str, Any]:
    p = _provider(provider)
    h = _headers(headers)
    b = _mapping(body)
    data = _nested_data(body)
    status = int(status_code or 0)
    out: dict[str, Any] = {
        "version": VERSION,
        "provider": p,
        "source_ref": str(source_ref or ""),
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "http_status": status or None,
        "quota_remaining": None,
        "quota_limit": None,
        "reset_at": None,
        "reset_period_seconds": None,
        "retry_after_seconds": None,
        "rate_limited": True if status == 429 else None,
        "quota_exhausted": None,
        "blocked": None,
        "revoked": None,
        "request_limit": None,
        "request_remaining": None,
        "request_reset_seconds": None,
        "token_limit": None,
        "token_remaining": None,
        "token_reset_seconds": None,
        "budget_limit": None,
        "budget_remaining": None,
        "budget_reset_kind": None,
        "raw_direct_signal_names": [],
        "notes": [],
    }

    retry = policy_dynamic_value('dyn_dd66bd48727225f2c0ce6cc4', _duration_seconds(h.get("retry-after")))
    if retry is not None:
        out["retry_after_seconds"] = retry
        out["raw_direct_signal_names"].append("retry-after")

    # Provider-aware request/token headers. These names are mapped to canonical
    # quota only for providers whose direct header contract is explicitly known.
    req_limit = req_rem = req_reset = None
    tok_limit = tok_rem = tok_reset = None
    if p == "groq":
        req_limit = policy_dynamic_value('dyn_f6286f71a96ceeae9b29e85d', _float(h.get("x-ratelimit-limit-requests")))
        req_rem = _float(h.get("x-ratelimit-remaining-requests"))
        req_reset = _duration_seconds(h.get("x-ratelimit-reset-requests"))
        tok_limit = _float(h.get("x-ratelimit-limit-tokens"))
        tok_rem = _float(h.get("x-ratelimit-remaining-tokens"))
        tok_reset = _duration_seconds(h.get("x-ratelimit-reset-tokens"))
    for key, val in (
        ("request_limit", req_limit), ("request_remaining", req_rem), ("request_reset_seconds", req_reset),
        ("token_limit", tok_limit), ("token_remaining", tok_rem), ("token_reset_seconds", tok_reset),
    ):
        if val is not None:
            out[key] = val
            out["raw_direct_signal_names"].append(key)

    # Canonical router quota uses request units only. Token dimensions are preserved separately.
    if req_limit is not None:
        out["quota_limit"] = req_limit
    if req_rem is not None:
        out["quota_remaining"] = req_rem
    if req_reset is not None:
        out["reset_period_seconds"] = req_reset

    # Generic direct body fields are accepted only when explicitly quota-named.
    explicit_body_aliases = {
        "quota_remaining": ("quota_remaining", "remaining_quota", "remaining_requests"),
        "quota_limit": ("quota_limit", "quota_total", "request_limit"),
        "reset_at": ("reset_at", "quota_reset_at", "rate_limit_reset_at"),
        "reset_period_seconds": ("reset_period_seconds", "quota_period_seconds"),
        "retry_after_seconds": ("retry_after_seconds", "retry_after"),
    }
    for target, names in explicit_body_aliases.items():
        found = False
        for surface_name, surface in (("body", b), ("data", data)):
            for name in names:
                if name not in surface:
                    continue
                value = surface[name]
                if target in {"quota_remaining", "quota_limit", "reset_period_seconds", "retry_after_seconds"}:
                    value = _float(value)
                elif target == "reset_at":
                    value = str(value).strip() if value not in (None, "") else None
                if value is not None:
                    out[target] = value
                    out["raw_direct_signal_names"].append(surface_name + "." + name)
                found = True
                break
            if found:
                break

    if p == "openrouter":
        # /api/v1/key documents limit/limit_remaining as monetary key budget.
        # Never reinterpret them as request quota.
        out["budget_limit"] = _float(data.get("limit"))
        out["budget_remaining"] = _float(data.get("limit_remaining"))
        reset_kind = data.get("limit_reset")
        out["budget_reset_kind"] = str(reset_kind).strip().casefold() if reset_kind not in (None, "") else None
        if out["budget_limit"] is not None:
            out["raw_direct_signal_names"].append("openrouter.data.limit:budget")
        if out["budget_remaining"] is not None:
            out["raw_direct_signal_names"].append("openrouter.data.limit_remaining:budget")
        if out["budget_reset_kind"] is not None:
            out["raw_direct_signal_names"].append("openrouter.data.limit_reset:budget")
        rate = data.get("rate_limit")
        if isinstance(rate, Mapping):
            out["notes"].append("openrouter.data.rate_limit is deprecated metadata; not used as runtime remaining quota")

    # A directly observed zero request balance is an exhausted runtime quota.
    if out["quota_remaining"] is not None and float(out["quota_remaining"]) <= 0.0:
        out["quota_exhausted"] = True

    # Provider prose/policy descriptors are intentionally ignored.
    for prose_key in ("free_limit", "pricing", "plan", "tier", "rate_limit_note"):
        if prose_key in b or prose_key in data:
            out["notes"].append("ignored_prose:" + prose_key)

    out["raw_direct_signal_names"] = sorted(set(out["raw_direct_signal_names"]))
    out["has_router_signal"] = any(out[k] is not None for k in (
        "quota_remaining", "quota_limit", "reset_at", "reset_period_seconds",
        "retry_after_seconds", "rate_limited", "quota_exhausted", "blocked", "revoked"
    ))
    out["has_budget_signal"] = out["budget_limit"] is not None or out["budget_remaining"] is not None or out["budget_reset_kind"] is not None
    out = _a1950_apply_provider_contract(out, provider, body=body, headers=headers, status_code=status_code)
    return out


def recorder_mapping(signal: Mapping[str, Any]) -> dict[str, Any]:
    s = dict(signal)
    # Whitelist only canonical runtime quota/hard-stop fields. Budget fields never cross this boundary.
    keys = (
        "quota_remaining", "quota_limit", "reset_at", "reset_period_seconds", "retry_after_seconds",
        "rate_limited", "quota_exhausted", "blocked", "revoked",
    )
    return {k: s.get(k) for k in keys if s.get(k) is not None}
