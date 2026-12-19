from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

"""Zero-cost provider registry and credential-safe qualification bridge.

R4.5.1 intentionally does NOT route production inference.  It extends the
existing DPAPI credential store at runtime, performs only explicit metadata /
authentication probes, records redacted health evidence, and prepares a broker
shadow handoff.  Production routing remains a later governed step.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any, Mapping
from urllib.parse import urlparse

import requests

from novelfinder.services.resource_runtime_quota_telemetry_a1941 import record_observation as _a1941_record_observation

from novelfinder.services.resource_provider_quota_signal_surface_a1945 import normalize_direct_surface as _a1945_normalize_direct_surface, recorder_mapping as _a1945_recorder_mapping


def _a19462_record_provider_surface(root, provider, result, payload, response_headers, status):
    """Persist only provider-aware canonical runtime signals; budget never crosses the recorder boundary."""
    try:
        if not isinstance(result, dict):
            return result
        direct_body = payload if isinstance(payload, dict) else result
        signal = _a1945_normalize_direct_surface(
            str(provider or ""),
            body=direct_body,
            headers=response_headers if isinstance(response_headers, dict) else {},
            status_code=int(status or 0),
            source_ref="zero_cost_compute_mesh_r451.probe_provider",
        )
        mapping = _a1945_recorder_mapping(signal)
        if mapping:
            _a1941_record_observation(
                root,
                str(provider or ""),
                mapping,
                model_id=str(result.get("model_id") or result.get("model") or ""),
                capability=str(result.get("capability") or "research_llm"),
                source_kind="provider_direct_surface_a19462",
                source_ref="zero_cost_compute_mesh_r451.probe_provider",
                synthetic=False,
            )
    except Exception:
        pass
    return result


def _a19462_header_map(value):
    """Copy response headers without credentials/body inference."""
    if value is None:
        return {}
    try:
        items = value.items()
    except Exception:
        return {}
    output = {}
    try:
        for key, item in items:
            k = str(key or "").strip().casefold()
            if k:
                output[k] = str(item or "").strip()
    except Exception:
        return {}
    return output



def _a1942_record_runtime_observation(root, provider, result):
    """Best-effort bridge: telemetry must never break an otherwise valid provider probe."""
    try:
        if isinstance(result, dict):
            _a1941_record_observation(
                root,
                str(provider or ""),
                result,
                model_id=str(result.get("model_id") or result.get("model") or ""),
                capability=str(result.get("capability") or "research_llm"),
                source_kind="zero_cost_mesh_probe",
                source_ref="zero_cost_compute_mesh_r451.probe_provider",
                synthetic=False,
            )
    except Exception:
        pass
    return result

VERSION = "1.0.1-zero-cost-compute-mesh-r4.5.1"

EXTRA_SECRET_KEYS = (
    "NVIDIA_API_KEY",
    "MISTRAL_API_KEY",
    "COHERE_API_KEY",
    "HERMES_API_KEY",
)

EXTRA_NON_SECRET_KEYS = (
    "HERMES_BASE_URL",
)

SENSITIVE_NAMES = frozenset(
    {
        "api_key",
        "apikey",
        "token",
        "authorization",
        "secret",
        "password",
        "credential",
        "credentials",
    }
)


@dataclass(frozen=True)
class ProviderSpec:
    provider_id: str
    label: str
    credential_env: str = ""
    setting_envs: tuple[str, ...] = ()
    probe_kind: str = "models"
    endpoint: str = ""
    capabilities: tuple[str, ...] = ()
    priority: int = 50
    local_only: bool = False
    credential_optional: bool = False
    notes: str = ""


PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        "ollama",
        "Ollama local",
        probe_kind="ollama_models",
        endpoint="http://127.0.0.1:11434/api/tags",
        capabilities=("research_llm", "translation", "local_fallback"),
        priority=100,
        local_only=True,
        credential_optional=True,
        notes="Fallback local; nenhuma chave necessária.",
    ),
    ProviderSpec(
        "groq",
        "GroqCloud",
        "GROQ_API_KEY",
        probe_kind="openai_models",
        endpoint="https://api.groq.com/openai/v1/models",
        capabilities=("research_llm", "fast_inference", "speech_to_text", "web_tools"),
        priority=95,
    ),
    ProviderSpec(
        "nvidia_nim",
        "NVIDIA NIM",
        "NVIDIA_API_KEY",
        probe_kind="openai_models",
        endpoint="https://integrate.api.nvidia.com/v1/models",
        capabilities=("research_llm", "vision", "embeddings", "translation", "multimodal"),
        priority=93,
    ),
    ProviderSpec(
        "mistral",
        "Mistral API",
        "MISTRAL_API_KEY",
        probe_kind="mistral_models",
        endpoint="https://api.mistral.ai/v1/models",
        capabilities=("research_llm", "agents", "documents", "embeddings"),
        priority=90,
    ),
    ProviderSpec(
        "cloudflare",
        "Cloudflare Workers AI",
        "CLOUDFLARE_API_TOKEN",
        setting_envs=("CLOUDFLARE_ACCOUNT_ID",),
        probe_kind="cloudflare_models",
        endpoint="https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/models/search",
        capabilities=("research_llm", "embeddings", "reranking", "speech", "vision"),
        priority=88,
    ),
    ProviderSpec(
        "gemini",
        "Google Gemini",
        "GEMINI_API_KEY",
        probe_kind="gemini_models",
        endpoint="https://generativelanguage.googleapis.com/v1beta/models",
        capabilities=("research_llm", "vision", "documents", "multimodal"),
        priority=85,
    ),
    ProviderSpec(
        "openrouter",
        "OpenRouter",
        "OPENROUTER_API_KEY",
        probe_kind="openrouter_key",
        endpoint="https://openrouter.ai/api/v1/key",
        capabilities=("research_llm", "fallback_router", "multimodel"),
        priority=82,
    ),
    ProviderSpec(
        "cohere",
        "Cohere",
        "COHERE_API_KEY",
        probe_kind="cohere_key",
        endpoint="https://api.cohere.com/v1/check-api-key",
        capabilities=("embeddings", "reranking", "classification", "research_llm"),
        priority=78,
    ),
    ProviderSpec(
        "hermes",
        "Hermes Agent local sidecar",
        "HERMES_API_KEY",
        setting_envs=("HERMES_BASE_URL",),
        probe_kind="hermes_native_health",
        capabilities=("research_agent", "web_search", "tools", "fallback_router"),
        priority=76,
        local_only=True,
        credential_optional=True,
        notes="Somente localhost/127.0.0.1 é aceito nesta etapa.",
    ),
    ProviderSpec(
        "huggingface",
        "Hugging Face",
        "HF_TOKEN",
        probe_kind="huggingface_whoami",
        endpoint="https://huggingface.co/api/whoami-v2",
        capabilities=("models", "datasets", "embeddings", "inference_gateway"),
        priority=65,
    ),
)

PROVIDER_MAP = policy_dynamic_value('dyn_7673ac4f792c20103d72ec78', {item.provider_id: item for item in PROVIDERS})


@dataclass(frozen=True)
class MeshPolicy:
    enabled: bool = False
    manual_probe_only: bool = True
    automatic_remote_inference: bool = False
    automatic_spend: bool = False
    automatic_signup: bool = False
    automatic_payment_method: bool = False
    automatic_broker_activation: bool = False
    require_verified_zero_cost: bool = True
    request_timeout_seconds: float = 2.0
    enabled_providers: tuple[str, ...] = policy_dynamic_value('dyn_3fbc747e2d4692be4f2ec59e', field(
        default_factory=lambda: tuple(item.provider_id for item in PROVIDERS)
    ))

    def normalized(self) -> "MeshPolicy":
        known = set(PROVIDER_MAP)
        enabled = policy_dynamic_value('dyn_2f9bc38065054d681cac3625', tuple(
            dict.fromkeys(
                str(item).strip().casefold()
                for item in self.enabled_providers
                if str(item).strip().casefold() in known
            )
        ))
        return MeshPolicy(
            enabled=bool(self.enabled),
            manual_probe_only=True,
            automatic_remote_inference=False,
            automatic_spend=False,
            automatic_signup=False,
            automatic_payment_method=False,
            automatic_broker_activation=False,
            require_verified_zero_cost=True,
            request_timeout_seconds=max(2.0, min(float(self.request_timeout_seconds or 8.0), 20.0)),
            enabled_providers=enabled or tuple(item.provider_id for item in PROVIDERS),
        )


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def policy_path(root: Path | str | None = None) -> Path:
    base = Path(root).resolve() if root is not None else project_root()
    return base / "data" / "settings" / "zero_cost_compute_mesh_r451.json"


def report_path(root: Path | str | None = None) -> Path:
    base = Path(root).resolve() if root is not None else project_root()
    return base / "data" / "diagnostics" / "zero_cost_compute_mesh_r451.json"


def handoff_path(root: Path | str | None = None) -> Path:
    base = Path(root).resolve() if root is not None else project_root()
    return base / "data" / "evolution" / "zero_cost_compute_mesh_r451_handoff.json"


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", prefix=path.name + ".", suffix=".tmp", dir=path.parent, delete=False
    )
    temporary = Path(handle.name)
    try:
        with handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True, default=str)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


_MESH_POLICY_SAFE_WHEN_UNRESOLVED = {
    "enabled": False,
    "request_timeout_seconds": 2.0,
    "automatic_remote_inference": False,
    "automatic_spend": False,
    "automatic_signup": False,
    "automatic_payment_method": False,
    "automatic_broker_activation": False,
}


def load_policy(root: Path | str | None = None) -> MeshPolicy:
    path = policy_path(root)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return MeshPolicy(**_MESH_POLICY_SAFE_WHEN_UNRESOLVED).normalized()
    if not isinstance(raw, dict):
        return MeshPolicy(**_MESH_POLICY_SAFE_WHEN_UNRESOLVED).normalized()
    allowed = policy_dynamic_value('dyn_9b7c0553ed4dfe922e7c4f8e', {key: value for key, value in raw.items() if key in MeshPolicy.__dataclass_fields__})
    if isinstance(allowed.get("enabled_providers"), list):
        allowed["enabled_providers"] = policy_dynamic_value('dyn_a106cb57f78c622c9c995df8', tuple(allowed["enabled_providers"]))
    for name, fallback in _MESH_POLICY_SAFE_WHEN_UNRESOLVED.items():
        allowed.setdefault(name, fallback)
    try:
        return MeshPolicy(**allowed).normalized()
    except (TypeError, ValueError):
        return MeshPolicy(**_MESH_POLICY_SAFE_WHEN_UNRESOLVED).normalized()


def save_policy(values: Mapping[str, Any], root: Path | str | None = None) -> MeshPolicy:
    current = load_policy(root)
    merged = asdict(current)
    merged.update(dict(values or {}))
    policy = policy_dynamic_value('dyn_6486fc33ec2adf0d648a84f6', MeshPolicy(**{k: v for k, v in merged.items() if k in MeshPolicy.__dataclass_fields__}).normalized())
    payload = asdict(policy)
    payload.update({"version": VERSION, "updated_at": utc_now()})
    _atomic_json(policy_path(root), payload)
    return policy


def extend_existing_credential_store() -> dict[str, Any]:
    from novelfinder.services import api_credentials

    original_secret = tuple(api_credentials.SECRET_ENV_KEYS)
    original_non_secret = tuple(api_credentials.NON_SECRET_KEYS)
    secret = tuple(dict.fromkeys((*original_secret, *EXTRA_SECRET_KEYS)))
    non_secret = tuple(dict.fromkeys((*original_non_secret, *EXTRA_NON_SECRET_KEYS)))
    api_credentials.SECRET_ENV_KEYS = secret
    api_credentials.NON_SECRET_KEYS = non_secret
    return {
        "secret_before": len(original_secret),
        "secret_after": len(secret),
        "non_secret_before": len(original_non_secret),
        "non_secret_after": len(non_secret),
        "added_secret_keys": [item for item in EXTRA_SECRET_KEYS if item not in original_secret],
        "added_non_secret_keys": [item for item in EXTRA_NON_SECRET_KEYS if item not in original_non_secret],
    }


def _safe_local_base(value: str) -> str:
    text = str(value or "").strip().rstrip("/")
    if not text:
        return ""
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"}:
        return ""
    host = (parsed.hostname or "").casefold()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        return ""
    return text


def _redact(text: Any, secrets: tuple[str, ...] = ()) -> str:
    value = str(text or "")
    for secret in secrets:
        if secret:
            value = value.replace(secret, "<REDACTED>")
    for pattern in (
        r"(?i)Bearer\s+[A-Za-z0-9_./+=:-]{6,}",
        r"(?i)(?:sk-|gsk_|hf_|nvapi-|AIza)[A-Za-z0-9_.-]{6,}",
    ):
        value = re.sub(pattern, "<REDACTED>", value)
    return value[:500]


def _extract_model_ids(payload: Any) -> list[str]:
    rows: Any = []
    if isinstance(payload, dict):
        rows = payload.get("data") or payload.get("models") or payload.get("result") or []
        if isinstance(rows, dict):
            rows = rows.get("models") or rows.get("data") or []
    elif isinstance(payload, list):
        rows = payload
    if not isinstance(rows, list):
        return []
    result: list[str] = []
    for row in rows:
        if isinstance(row, dict):
            value = row.get("id") or row.get("name") or row.get("model")
        else:
            value = row
        clean = str(value or "").strip()
        if clean:
            result.append(clean[:200])
    return result[:50]


def _request(session: requests.Session, method: str, url: str, *, headers: Mapping[str, str] | None=None, params: Mapping[str, str] | None=None, timeout: float) -> tuple[int, Any, float, dict[str, str]]:
    _a19462_response_headers = {}
    started = time.perf_counter()
    response = session.request(method, url, headers=dict(headers or {}), params=dict(params or {}), timeout=timeout)
    _a19462_response_headers = _a19462_header_map(getattr(response, 'headers', None))
    elapsed = (time.perf_counter() - started) * 1000.0
    try:
        payload = response.json()
    except Exception:
        payload = None
    return (int(response.status_code), payload, elapsed, _a19462_response_headers)


class ZeroCostComputeMeshR451:
    def __init__(
        self,
        root: Path | str | None = None,
        *,
        session: requests.Session | None = None,
        credentials: Mapping[str, str] | None = None,
        settings: Mapping[str, str] | None = None,
    ) -> None:
        self.root = Path(root).resolve() if root is not None else project_root()
        self.session = session or requests.Session()
        extend_existing_credential_store()
        if credentials is None or settings is None:
            from novelfinder.services.api_credentials import load_api_credentials, load_api_settings
        self._credentials = dict(credentials) if credentials is not None else load_api_credentials()
        self._settings = dict(settings) if settings is not None else load_api_settings()

    def _endpoint(self, spec: ProviderSpec) -> tuple[str, str]:
        if spec.provider_id == 'cloudflare':
            account = str(self._settings.get("CLOUDFLARE_ACCOUNT_ID") or "").strip()
            if not account:
                return "", "cloudflare_account_id_missing"
            return spec.endpoint.format(account_id=account), ""
        if spec.provider_id == 'hermes':
            base = _safe_local_base(str(self._settings.get("HERMES_BASE_URL") or ""))
            if not base:
                return "", "hermes_local_base_url_missing_or_not_local"
            return base + "/api/health", ""
        return spec.endpoint, ""

    def configured_status(self) -> list[dict[str, Any]]:
        policy = policy_dynamic_value('dyn_7c7862f4e68737f95a7ce024', load_policy(self.root))
        enabled = policy_dynamic_value('dyn_e392fd86cdfdbcb986f0693b', set(policy.enabled_providers))
        rows = []
        for spec in PROVIDERS:
            endpoint, endpoint_error = self._endpoint(spec)
            key_present = bool(spec.credential_optional or self._credentials.get(spec.credential_env, "").strip())
            settings_ok = not endpoint_error
            configured = bool(key_present and settings_ok)
            rows.append(
                {
                    "provider": spec.provider_id,
                    "label": spec.label,
                    "configured": configured,
                    "credential_present": bool(self._credentials.get(spec.credential_env, "").strip()) if spec.credential_env else False,
                    "settings_ready": settings_ok,
                    "enabled": spec.provider_id in policy_dynamic_value('dyn_a3bdad187cd609d5882a5369', enabled),
                    "priority": spec.priority,
                    "capabilities": list(spec.capabilities),
                    "probe_kind": spec.probe_kind,
                    "local_only": spec.local_only,
                    "endpoint_ready": bool(endpoint),
                    "reason": endpoint_error,
                    "notes": spec.notes,
                }
            )
        return rows

    def probe_provider(self, provider_id: str) -> dict[str, Any]:
        provider_id = policy_dynamic_value('dyn_90b042acdd0c1062f4605476', str(provider_id or "").strip().casefold())
        spec = PROVIDER_MAP.get(provider_id)
        if spec is None:
            return {"provider": provider_id, "ok": False, "state": "unknown_provider"}
        policy = policy_dynamic_value('dyn_8a456b4d43c83879a6b8fa76', load_policy(self.root))
        if not policy.enabled or provider_id not in policy_dynamic_value('dyn_9da20eaee975257089099480', set(policy.enabled_providers)):
            return {"provider": provider_id, "ok": False, "state": "disabled_by_mesh_policy"}

        endpoint, endpoint_error = self._endpoint(spec)
        key = str(self._credentials.get(spec.credential_env) or "").strip() if spec.credential_env else ""
        if endpoint_error:
            return {"provider": provider_id, "ok": False, "state": endpoint_error}
        if not spec.credential_optional and not key:
            return {"provider": provider_id, "ok": False, "state": "credential_missing"}

        headers = {"Accept": "application/json", "User-Agent": "NovelFinder-ZeroCostMesh-R4.5.1"}
        params: dict[str, str] = {}
        method = "GET"
        if key and spec.provider_id != "hermes":
            headers["Authorization"] = f"Bearer {key}"
        if spec.provider_id == 'gemini':
            headers.pop("Authorization", None)
            params["key"] = policy_dynamic_value('dyn_c3a50402072ea6042de09d11', key)
        elif spec.provider_id == 'cohere':
            method = "POST"
            headers["X-Client-Name"] = "NovelFinder"

        safe_secrets = (key,)
        status = 0
        payload = None
        response_headers = {}
        try:
            if spec.provider_id == "hermes":
                from .hermes_local_sidecar_r453 import verified_hermes_request

                _started = time.perf_counter()
                status, _raw, response_headers = verified_hermes_request(
                    endpoint, method=method, headers=headers,
                    timeout=policy.request_timeout_seconds, root=self.root,
                )
                latency = (time.perf_counter() - _started) * 1000.0
                payload = json.loads(_raw.decode("utf-8", "replace"))
            else:
                status, payload, latency, response_headers = _request(self.session, method, endpoint, headers=headers, params=params, timeout=policy.request_timeout_seconds)
            ok = 200 <= status < 300
            model_ids = []
            details: dict[str, Any] = {}
            if spec.probe_kind in {"openai_models", "mistral_models", "cloudflare_models", "gemini_models", "ollama_models"}:
                model_ids = _extract_model_ids(payload)
            elif spec.probe_kind == "hermes_native_health" and isinstance(payload, dict):
                details = {"native_health": bool(payload.get("ok", True)), "api_kind": "hermes_native"}
                ok = ok and bool(payload.get("ok", True))
            elif spec.probe_kind == "openrouter_key" and isinstance(payload, dict):
                data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
                details = {
                    "is_free_tier": data.get("is_free_tier"),
                    "limit": data.get("limit"),
                    "limit_remaining": data.get("limit_remaining"),
                }
            elif spec.probe_kind == "cohere_key" and isinstance(payload, dict):
                details = {"valid": bool(payload.get("valid"))}
                ok = ok and bool(payload.get("valid"))
            elif spec.probe_kind == "huggingface_whoami" and isinstance(payload, dict):
                details = {"account_type": payload.get("type"), "is_pro": payload.get("isPro")}

            result = {
                "provider": provider_id,
                "label": spec.label,
                "ok": bool(ok),
                "state": "qualified" if ok else f"http_{status}",
                "status_code": status,
                "latency_ms": round(latency, 2),
                "model_count": len(model_ids),
                "sample_models": model_ids[:8],
                "details": details,
                "probe_kind": spec.probe_kind,
                "metadata_or_auth_probe_only": True,
                "inference_executed": False,
                "automatic_spend": False,
                "secret_persisted_in_result": False,
                "checked_at": utc_now(),
            }
            _a19462_record_provider_surface(getattr(self, 'root', project_root()), provider_id, result, payload, response_headers, status)
        except Exception as exc:  # noqa: BLE001
            result = {
                "provider": provider_id,
                "label": spec.label,
                "ok": False,
                "state": "probe_error",
                "error_class": type(exc).__name__,
                "error": _redact(exc, safe_secrets),
                "probe_kind": spec.probe_kind,
                "metadata_or_auth_probe_only": True,
                "inference_executed": False,
                "automatic_spend": False,
                "secret_persisted_in_result": False,
                "checked_at": utc_now(),
            }
            _a19462_record_provider_surface(getattr(self, 'root', project_root()), provider_id, result, payload, response_headers, status)
        return result

    def run_manual_probe(self, provider_ids: list[str] | tuple[str, ...] | None = None) -> dict[str, Any]:
        selected = [str(x).casefold() for x in (provider_ids or [p.provider_id for p in PROVIDERS])]
        results = [self.probe_provider(item) for item in selected if item in PROVIDER_MAP]
        payload = {
            "version": VERSION,
            "state": "manual_probe_complete",
            "generated_at": utc_now(),
            "manual_probe_only": True,
            "automatic_remote_inference": False,
            "automatic_spend": False,
            "automatic_signup": False,
            "automatic_payment_method": False,
            "automatic_broker_activation": False,
            "network_used": any(not PROVIDER_MAP[item["provider"]].local_only for item in results if item.get("provider") in PROVIDER_MAP),
            "inference_executed": False,
            "secrets_persisted": False,
            "results": results,
        }
        _atomic_json(report_path(self.root), payload)
        self.write_handoff(results)
        return payload

    def write_handoff(self, results: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        results = list(results or [])
        qualified = [row for row in results if row.get("ok")]
        status = self.configured_status()
        configured = [row for row in status if row.get("configured")]
        handoff = {
            "version": VERSION,
            "generated_at": utc_now(),
            "state": "ready_for_broker_shadow" if qualified else "credentials_ready_probe_pending",
            "configured_provider_count": len(configured),
            "qualified_provider_count": len(qualified),
            "configured_providers": [row["provider"] for row in configured],
            "qualified_providers": [row["provider"] for row in qualified],
            "priority_order": [row.provider_id for row in sorted(PROVIDERS, key=lambda x: x.priority, reverse=True)],
            "automatic_broker_activation": False,
            "automatic_remote_inference": False,
            "automatic_spend": False,
            "requires_shadow_before_broker_use": True,
            "secrets_in_handoff": False,
        }
        _atomic_json(handoff_path(self.root), handoff)
        return handoff

    def summary(self) -> dict[str, Any]:
        rows = self.configured_status()
        return {
            "version": VERSION,
            "state": "ready",
            "configured_count": sum(1 for row in rows if row["configured"]),
            "providers": rows,
            "policy": asdict(load_policy(self.root)),
            "credential_extension": extend_existing_credential_store(),
            "automatic_remote_inference": False,
            "automatic_spend": False,
            "automatic_broker_activation": False,
        }
