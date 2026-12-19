from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any, Mapping

VERSION = "A1.9.41"
TELEMETRY_FILE = "resource_runtime_quota_telemetry_a1941.json"

ALIASES = {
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


def _provider(value: Any) -> str:
    key = str(value or "").strip().casefold().replace(" ", "_")
    aliases = {
        "groqcloud": "groq",
        "google_gemini_api": "gemini",
        "open_router": "openrouter",
        "ollama_local": "ollama",
        "searxng_local": "searxng",
        "hermes_agent_local": "hermes",
    }
    return aliases.get(key, key)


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


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-a1941")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def normalize_observation(
    provider: str,
    mapping: Mapping[str, Any],
    *,
    model_id: str = "",
    capability: str = "unknown",
    source_kind: str = "provider_runtime",
    source_ref: str = "",
    observed_at: str | None = None,
    synthetic: bool = False,
) -> dict[str, Any]:
    lowered = {str(k).strip().casefold(): v for k, v in dict(mapping).items()}
    out: dict[str, Any] = {
        "version": VERSION,
        "provider": _provider(provider),
        "model_id": str(model_id or "").strip(),
        "capability": str(capability or "").strip(),
        "source_kind": str(source_kind or "provider_runtime").strip(),
        "source_ref": str(source_ref or "").strip(),
        "observed_at": str(observed_at or _utc_now()),
        "synthetic": bool(synthetic),
    }
    observed_fields: list[str] = []
    for target, names in ALIASES.items():
        value = None
        present = False
        for name in names:
            key = name.casefold()
            if key in lowered:
                value = lowered[key]
                present = True
                break
        if not present:
            out[target] = None
            continue
        if target in {"quota_remaining", "quota_limit", "reset_period_seconds", "retry_after_seconds"}:
            value = _float(value)
        elif target in {"rate_limited", "quota_exhausted", "blocked", "revoked"}:
            value = _bool(value)
        elif target == "reset_at":
            value = str(value).strip() if value not in (None, "") else None
        out[target] = value
        if value is not None:
            observed_fields.append(target)
    out["observed_fields"] = sorted(observed_fields)
    out["has_runtime_signal"] = bool(observed_fields)
    # Do not parse quota descriptors, pricing text, free_limit prose or provider policy text.
    # Unknown runtime values remain None and are never inferred from descriptive strings.
    return out


def record_observation(
    root: str | Path,
    provider: str,
    mapping: Mapping[str, Any],
    *,
    model_id: str = "",
    capability: str = "unknown",
    source_kind: str = "provider_runtime",
    source_ref: str = "",
    observed_at: str | None = None,
    synthetic: bool = False,
) -> dict[str, Any]:
    event = normalize_observation(
        provider, mapping, model_id=model_id, capability=capability,
        source_kind=source_kind, source_ref=source_ref, observed_at=observed_at,
        synthetic=synthetic,
    )
    if synthetic:
        return {"persisted": False, "reason": "synthetic_canary_not_persisted", "event": event}
    if not event["has_runtime_signal"]:
        return {"persisted": False, "reason": "no_runtime_signal", "event": event}
    root_path = Path(root)
    path = root_path / "data" / "diagnostics" / TELEMETRY_FILE
    try:
        doc = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except Exception:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    events = [x for x in (doc.get("events") or []) if isinstance(x, dict)]
    events.append(event)
    events = events[-500:]
    providers = policy_dynamic_value('dyn_e2fc5d1388fc9c3fc9c3bb3a', dict(doc.get("providers") or {}) if isinstance(doc.get("providers"), dict) else {})
    key = event["provider"] + ("|" + event["model_id"] if event["model_id"] else "")
    providers[key] = policy_dynamic_value('dyn_61ebf2b0bc90af50c97fc4d4', event)
    next_doc = {
        "version": VERSION,
        "updated_at": event["observed_at"],
        "providers": providers,
        "events": events,
        "rule": "only direct runtime telemetry is persisted; unknown values remain null; synthetic canaries never persist",
    }
    _atomic_json(path, next_doc)
    return {"persisted": True, "path": str(path), "event": event}
