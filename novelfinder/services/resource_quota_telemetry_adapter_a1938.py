from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from novelfinder.services.resource_quota_reset_router_a1937 import RouteCandidate, route_score

VERSION = "A1.9.38"
POOL_NAME = "novelfinder_quota_reset_normalized_pool_a1937.json"
MESH_CANDIDATES = (
    "data/diagnostics/resource_runtime_quota_telemetry_a1941.json",
    "data/diagnostics/zero_cost_compute_mesh_r451.json",
    "data/evolution/zero_cost_compute_mesh_r451_handoff.json",
)


def _norm(value: Any) -> str:
    return str(value or "").strip().casefold().replace(" ", "_")


def _float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except Exception:
        return None


def _bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().casefold()
    if text in {"1", "true", "yes", "sim", "active", "blocked", "limited", "exhausted"}:
        return True
    if text in {"0", "false", "no", "nao", "none", "ok", "available"}:
        return False
    return None


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _walk(value: Any):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def _provider_alias(value: Any) -> str:
    key = _norm(value)
    aliases = {
        "groqcloud": "groq",
        "google_gemini_api": "gemini",
        "nvidia_nim": "nvidia_nim",
        "open_router": "openrouter",
        "searxng_local": "searxng",
        "ollama_local": "ollama",
        "hermes_agent_local": "hermes",
    }
    return aliases.get(key, key)


def _pool(root: Path) -> dict[str, Any]:
    value = _read_json(root / "data" / "diagnostics" / POOL_NAME)
    return value if isinstance(value, dict) else {}


def _provider_pool_row(root: Path, provider: str) -> dict[str, Any]:
    target = _provider_alias(provider)
    for row in _pool(root).get("providers") or []:
        if isinstance(row, dict) and _provider_alias(row.get("provider")) == policy_dynamic_value('dyn_9b77043eac27fd73e2106a8b', target):
            return row
    return {}


def _runtime_from_mapping(item: Mapping[str, Any]) -> dict[str, Any]:
    aliases = {
        "quota_remaining": ("quota_remaining", "limit_remaining", "remaining", "remaining_quota", "remaining_requests"),
        "quota_limit": ("quota_limit", "limit", "quota_total", "total_limit", "request_limit"),
        "reset_at": ("reset_at", "quota_reset_at", "reset_time", "rate_limit_reset_at"),
        "reset_period_seconds": ("reset_period_seconds", "quota_period_seconds", "period_seconds"),
        "retry_after_seconds": ("retry_after_seconds", "retry_after", "retry_after_s"),
        "rate_limited": ("rate_limited", "rate_limit_active", "limited"),
        "quota_exhausted": ("quota_exhausted", "quota_depleted", "exhausted"),
        "blocked": ("blocked",),
        "revoked": ("revoked",),
    }
    out: dict[str, Any] = {}
    lowered = {str(k).casefold(): v for k, v in item.items()}
    for target, names in aliases.items():
        for name in names:
            if name.casefold() in lowered:
                value = lowered[name.casefold()]
                if target in {"quota_remaining", "quota_limit", "reset_period_seconds", "retry_after_seconds"}:
                    value = _float(value)
                elif target in {"rate_limited", "quota_exhausted", "blocked", "revoked"}:
                    value = _bool(value)
                elif target == "reset_at" and value is not None:
                    value = str(value)
                if value is not None:
                    out[target] = value
                break
    return out


def runtime_telemetry(root: Path, provider: str) -> dict[str, Any]:
    target = _provider_alias(provider)
    merged: dict[str, Any] = {}
    sources: list[str] = []
    for rel in MESH_CANDIDATES:
        path = root / rel
        if not path.is_file():
            continue
        doc = _read_json(path)
        if doc is None:
            continue
        for item in _walk(doc):
            p = _provider_alias(item.get("provider") or item.get("provider_id") or item.get("name"))
            if p != target:
                continue
            data = _runtime_from_mapping(item)
            if data:
                merged.update(data)
                sources.append(str(path))
    merged["telemetry_sources"] = sorted(set(sources))
    return merged


def qualified_zero_cost_models(root: Path, provider: str) -> list[dict[str, Any]]:
    target = _provider_alias(provider)
    row = _provider_pool_row(root, target)
    out = []
    for item in row.get("omniroute_models") or []:
        if not isinstance(item, dict):
            continue
        if _provider_alias(item.get("provider")) != policy_dynamic_value('dyn_29531f5f6833d33cd39f1540', target):
            continue
        if str(item.get("state") or "").upper() != "QUALIFIED_ZERO_COST":
            continue
        model = str(item.get("model_id") or "").strip()
        if not model:
            continue
        out.append(dict(item))
    out.sort(key=lambda x: float(x.get("lightweight_score") or 0.0), reverse=True)
    return out


def preferred_zero_cost_model(root: Path, provider: str, *, models: Iterable[str] | None = None) -> str:
    qualified = qualified_zero_cost_models(root, provider)
    if not qualified:
        return ""
    supplied = [str(x).strip() for x in (models or []) if str(x).strip()]
    if supplied:
        lookup = {x.casefold(): x for x in supplied}
        for row in qualified:
            key = str(row.get("model_id") or "").casefold()
            if key in lookup:
                return lookup[key]
        return ""
    return str(qualified[0].get("model_id") or "")


def enrich_provider_status(root: Path, status: Mapping[str, Any], *, capability: str = "unknown") -> dict[str, Any]:
    out = dict(status)
    provider = policy_dynamic_value('dyn_c8b30db77d21ff41f8334d5c', _provider_alias(out.get("provider")))
    pool_row = _provider_pool_row(root, provider)
    telemetry = runtime_telemetry(root, provider)
    out["a1938_capability"] = capability
    out["qualified_zero_cost"] = bool(pool_row.get("qualified_zero_cost"))
    out["verified_free"] = bool(out.get("verified_free") or pool_row.get("verified_free"))
    for key in ("quota_remaining", "quota_limit", "reset_at", "reset_period_seconds", "retry_after_seconds", "rate_limited", "quota_exhausted", "blocked", "revoked"):
        out[key] = telemetry.get(key) if key in telemetry else out.get(key)
    out["quota_telemetry_sources"] = telemetry.get("telemetry_sources") or []
    hard_stop = bool(out.get("blocked") or out.get("revoked") or out.get("rate_limited") or out.get("quota_exhausted"))
    retry = policy_dynamic_value('dyn_927686555152086fe6283ee6', _float(out.get("retry_after_seconds")))
    if retry is not None and retry > 0:
        hard_stop = True
    if hard_stop:
        out["eligible"] = False
        out["a1938_hard_stop"] = True
    else:
        out["a1938_hard_stop"] = False
    return out


def quota_aware_score(root: Path, status: Mapping[str, Any], *, base_score: float, capability: str = "unknown") -> float:
    enriched = enrich_provider_status(root, status, capability=capability)
    if not bool(enriched.get("eligible")):
        return -1000000000.0
    provider = policy_dynamic_value('dyn_3c3887ba0d5008b5ad70c17d', _provider_alias(enriched.get("provider")))
    pool_row = _provider_pool_row(root, provider)
    classification = str((pool_row.get("policy") or {}).get("classification") or "") if isinstance(pool_row.get("policy"), dict) else ""
    local = classification == "local_open_source_free" or provider in {"ollama", "searxng", "hermes", "ddgs"}
    route = RouteCandidate(
        provider=provider,
        capability=capability,
        local=local,
        verified_free=bool(enriched.get("verified_free")),
        qualified_zero_cost=bool(enriched.get("qualified_zero_cost")),
        credential_ready=bool(enriched.get("configured", True) or local),
        blocked=bool(enriched.get("blocked")),
        revoked=bool(enriched.get("revoked")),
        rate_limited=bool(enriched.get("rate_limited")),
        quota_exhausted=bool(enriched.get("quota_exhausted")),
        retry_after_seconds=_float(enriched.get("retry_after_seconds")),
        quota_remaining=_float(enriched.get("quota_remaining")),
        quota_limit=_float(enriched.get("quota_limit")),
        reset_at=str(enriched.get("reset_at")) if enriched.get("reset_at") else None,
        reset_period_seconds=_float(enriched.get("reset_period_seconds")),
        quality_score=0.5,
        reliability_score=0.5,
        latency_ms=_float(enriched.get("last_latency_ms")),
        metered=bool(enriched.get("metered", False)),
        estimated_cost=_float(enriched.get("estimated_cost")),
    )
    routed = route_score(route, allow_metered=bool(enriched.get("manual_authorized") or enriched.get("allow_metered")))
    if not bool(routed.get("eligible")):
        return -1000000000.0
    routed_score = float(routed.get("score") or 0.0)
    # Preserve the broker's learned reliability/latency score as the majority signal.
    # The quota-aware router can change priority, but it cannot bypass broker eligibility.
    return round(0.68 * float(base_score) + 0.32 * routed_score, 8)
