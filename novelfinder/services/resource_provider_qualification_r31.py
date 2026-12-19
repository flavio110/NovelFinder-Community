from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

VERSION = "3.1"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 2.0


def project_root() -> Path:
    return derive_project_root()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _float(value: Any) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> Optional[int]:
    try:
        if value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _json_object_or_list(raw: bytes) -> Any:
    text = raw.decode("utf-8", errors="replace")
    return json.loads(text)


class _RejectRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so probe credentials never reach a second origin."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Optional[urllib.request.Request]:
        return None


def _open_provider_request(
    request: urllib.request.Request,
    *,
    timeout: float,
) -> Any:
    """Open provider probes with redirects disabled.

    There is deliberately no opener parameter: a caller-supplied opener
    could re-enable redirects and forward credentials cross-origin.
    """
    opener = urllib.request.build_opener(_RejectRedirectHandler)
    return opener.open(request, timeout=timeout)


def _host(url: str) -> str:
    try:
        return urllib.parse.urlparse(url).netloc.lower()
    except Exception:
        return ""


def _redact_text(text: str, secrets: Iterable[str] = ()) -> str:
    value = str(text or "")
    for secret in secrets:
        if secret:
            value = value.replace(secret, "<REDACTED>")
    patterns = (
        r"(?i)sk-[A-Za-z0-9_.-]{8,}",
        r"(?i)hf_[A-Za-z0-9_.-]{8,}",
        r"(?i)gsk_[A-Za-z0-9_.-]{8,}",
        r"(?i)tgp_v1_[A-Za-z0-9_.-]{8,}",
        r"(?i)Bearer\s+[A-Za-z0-9_./+=:-]{8,}",
    )
    for pattern in patterns:
        value = re.sub(pattern, "<REDACTED>", value)
    return value[:500]


def load_existing_credentials_into_environment() -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "loader_available": False,
        "loaded": False,
        "error": None,
    }
    try:
        from novelfinder.services.api_credentials import apply_api_credentials_to_environment  # type: ignore

        result["loader_available"] = True
        loaded = apply_api_credentials_to_environment()
        result["loaded"] = True
        if isinstance(loaded, Mapping):
            result["credential_names"] = sorted(str(k) for k in loaded.keys())
        else:
            result["credential_names"] = []
    except Exception as exc:
        result["error"] = _redact_text(f"{type(exc).__name__}: {exc}")
    return result


@dataclass(frozen=True)
class ProviderSpec:
    provider: str
    env_keys: Tuple[str, ...]
    endpoints: Tuple[str, ...]
    probe_kind: str = "models"
    auth_header: str = "Authorization"
    auth_prefix: str = "Bearer "
    local: bool = False
    credential_optional: bool = False


PROVIDERS: Tuple[ProviderSpec, ...] = (
    ProviderSpec(
        "groq",
        ("GROQ_API_KEY",),
        ("https://api.groq.com/openai/v1/models",),
    ),
    ProviderSpec(
        "cerebras",
        ("CEREBRAS_API_KEY",),
        ("https://api.cerebras.ai/v1/models",),
    ),
    ProviderSpec(
        "siliconflow",
        ("SILICONFLOW_API_KEY",),
        (
            "https://api.siliconflow.com/v1/models?sub_type=chat",
            "https://api.siliconflow.cn/v1/models?sub_type=chat",
        ),
    ),
    ProviderSpec(
        "together",
        ("TOGETHER_API_KEY",),
        (
            "https://api.together.ai/v1/models",
            "https://api.together.xyz/v1/models",
        ),
    ),
    ProviderSpec(
        "openrouter",
        ("OPENROUTER_API_KEY",),
        ("https://openrouter.ai/api/v1/key",),
        probe_kind="openrouter_key",
    ),
    ProviderSpec(
        "huggingface",
        ("HF_TOKEN", "HUGGINGFACE_API_KEY", "HUGGINGFACE_TOKEN", "HUGGING_FACE_TOKEN"),
        ("https://huggingface.co/api/whoami-v2",),
        probe_kind="huggingface_whoami",
    ),
    ProviderSpec(
        "exa",
        ("EXA_API_KEY",),
        ("https://api.exa.ai/websets/v0/teams/me",),
        probe_kind="exa_team",
        auth_header="x-api-key",
        auth_prefix="",
    ),
    ProviderSpec(
        "ollama",
        (),
        ("http://127.0.0.1:11434/api/tags",),
        probe_kind="ollama",
        local=True,
        credential_optional=True,
    ),
    ProviderSpec(
        "lmstudio",
        (),
        ("http://127.0.0.1:1234/v1/models",),
        probe_kind="models",
        local=True,
        credential_optional=True,
    ),
)


def _credential_for(spec: ProviderSpec, environ: Mapping[str, str]) -> Tuple[Optional[str], Optional[str]]:
    for name in spec.env_keys:
        value = (environ.get(name) or "").strip()
        if value:
            return name, value
    return None, None


def _request_json(
    url: str,
    *,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = policy_dynamic_value('dyn_bca6cb04a0553eca0771942b', DEFAULT_TIMEOUT_SECONDS),
) -> Tuple[int, Any, float, Mapping[str, str]]:
    request_headers = {
        "Accept": "application/json",
        "User-Agent": "NovelFinder-Resource-Intelligence-R3.1/1.0",
    }
    if headers:
        request_headers.update(dict(headers))
    request = urllib.request.Request(url, headers=request_headers, method="GET")
    started = time.perf_counter()
    response = None
    try:
        response = _open_provider_request(request, timeout=timeout)
        status = int(getattr(response, "status", response.getcode()))
        raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("response_too_large")
        payload = _json_object_or_list(raw) if raw else None
        latency_ms = (time.perf_counter() - started) * 1000.0
        response_headers = dict(getattr(response, "headers", {}) or {})
        return status, payload, latency_ms, response_headers
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass


def _models(payload: Any) -> List[Mapping[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, Mapping)]
    if isinstance(payload, Mapping):
        data = payload.get("data")
        if isinstance(data, list):
            return [x for x in data if isinstance(x, Mapping)]
        models = payload.get("models")
        if isinstance(models, list):
            return [x for x in models if isinstance(x, Mapping)]
    return []


def _pricing_is_zero(pricing: Any) -> bool:
    if not isinstance(pricing, Mapping):
        return False
    seen = False
    for key in ("prompt", "completion", "input", "output", "base"):
        if key in pricing:
            value = _float(pricing.get(key))
            if value is None:
                continue
            seen = True
            if abs(value) > 1e-15:
                return False
    return seen


def _summarize_models(payload: Any) -> Dict[str, Any]:
    models = _models(payload)
    ids: List[str] = []
    free = 0
    chat = 0
    for item in models:
        model_id = str(item.get("id") or item.get("name") or "").strip()
        if model_id:
            ids.append(model_id)
        kind = str(item.get("type") or item.get("object") or "").lower()
        if kind in {"chat", "language", "llm"} or "chat" in kind:
            chat += 1
        if _pricing_is_zero(item.get("pricing")):
            free += 1
    return {
        "models_count": len(models),
        "chat_models_count": chat if models else 0,
        "free_models_count": free if free else 0,
        "sample_model_ids": ids[:8],
    }


def _openrouter_key_summary(payload: Any) -> Dict[str, Any]:
    data = payload.get("data") if isinstance(payload, Mapping) else None
    if not isinstance(data, Mapping):
        data = {}
    return {
        "is_free_tier": bool(data.get("is_free_tier")) if "is_free_tier" in data else None,
        "limit": _float(data.get("limit")),
        "limit_remaining": _float(data.get("limit_remaining")),
        "usage": _float(data.get("usage")),
        "expires_at": data.get("expires_at"),
    }


def _huggingface_summary(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, Mapping):
        return {"token_role": None, "account_type": None}
    auth = payload.get("auth")
    role = None
    if isinstance(auth, Mapping):
        access = auth.get("accessToken")
        if isinstance(access, Mapping):
            role = access.get("role")
    return {
        "token_role": role,
        "account_type": payload.get("type"),
        "is_pro": bool(payload.get("isPro")) if "isPro" in payload else None,
    }


def _exa_summary(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, Mapping):
        return {}
    concurrency = policy_dynamic_value('dyn_e7e633dd49d79aa6f98cd7ef', payload.get("concurrency"))
    limits = policy_dynamic_value('dyn_702c811340aff3b2c026c126', payload.get("limits"))
    return {
        "concurrency_active": _int(concurrency.get("active")) if isinstance(concurrency, Mapping) else None,
        "concurrency_queued": _int(concurrency.get("queued")) if isinstance(concurrency, Mapping) else None,
        "max_concurrent": _int(limits.get("maxConcurrent")) if isinstance(limits, Mapping) else None,
        "max_queued": _int(limits.get("maxQueued")) if isinstance(limits, Mapping) else None,
    }


def _ollama_summary(payload: Any) -> Dict[str, Any]:
    models = payload.get("models") if isinstance(payload, Mapping) else None
    if not isinstance(models, list):
        models = []
    ids = []
    for item in models:
        if isinstance(item, Mapping):
            name = str(item.get("name") or item.get("model") or "").strip()
            if name:
                ids.append(name)
    return {
        "models_count": len(models),
        "chat_models_count": len(models),
        "free_models_count": len(models),
        "sample_model_ids": ids[:8],
    }


def _score(result: Mapping[str, Any]) -> float:
    if result.get("status") not in {"qualified", "local_ready"}:
        return 0.0
    score = 0.50
    if result.get("auth_verified"):
        score += 0.20
    if result.get("local"):
        score += 0.15
    models = _int(result.get("models_count")) or 0
    if models:
        score += min(models / 100.0, 0.08)
    free = _int(result.get("free_models_count")) or 0
    if free:
        score += min(free / 50.0, 0.05)
    latency = _float(result.get("latency_ms"))
    if latency is not None:
        score += max(0.0, 0.04 - min(latency / 25000.0, 0.04))
    return round(max(0.0, min(score, 1.0)), 6)


class ProviderQualificationR31:
    def __init__(
        self,
        *,
        timeout: float = policy_dynamic_value('dyn_374682b140db9173fd3021ce', DEFAULT_TIMEOUT_SECONDS),
        environ: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.timeout = policy_dynamic_value('dyn_bbdf26160fe7feb5f79e1ab7', max(1.0, min(float(timeout), 30.0)))
        self.environ = dict(os.environ if environ is None else environ)

    def qualify_provider(self, spec: ProviderSpec) -> Dict[str, Any]:
        credential_name, credential = _credential_for(spec, self.environ)
        base: Dict[str, Any] = {
            "provider": spec.provider,
            "local": spec.local,
            "credential_name": credential_name,
            "credential_present": bool(credential),
            "auth_verified": False,
            "zero_spend_probe": True,
            "inference_executed": False,
            "billable_search_executed": False,
            "status": "pending",
            "http_status": None,
            "latency_ms": None,
            "endpoint_host": None,
            "models_count": None,
            "chat_models_count": None,
            "free_models_count": None,
            "sample_model_ids": [],
            "notes": [],
            "observed_at": utc_now(),
        }
        if not credential and not spec.credential_optional:
            base["status"] = "missing_credential"
            base["qualification_score"] = 0.0
            return base

        headers: Dict[str, str] = {}
        if credential:
            headers[spec.auth_header] = spec.auth_prefix + credential

        failures: List[str] = []
        for endpoint in spec.endpoints:
            base["endpoint_host"] = _host(endpoint)
            try:
                status, payload, latency_ms, _ = _request_json(
                    endpoint,
                    headers=headers,
                    timeout=self.timeout,
                )
                base["http_status"] = status
                base["latency_ms"] = round(latency_ms, 3)
                if status < 200 or status >= 300:
                    failures.append(f"http_{status}")
                    continue
                if spec.probe_kind == "models":
                    base.update(_summarize_models(payload))
                elif spec.probe_kind == "openrouter_key":
                    base.update(_openrouter_key_summary(payload))
                elif spec.probe_kind == "huggingface_whoami":
                    base.update(_huggingface_summary(payload))
                elif spec.probe_kind == "exa_team":
                    base.update(_exa_summary(payload))
                elif spec.probe_kind == "ollama":
                    base.update(_ollama_summary(payload))
                base["auth_verified"] = bool(credential) or spec.credential_optional
                base["status"] = "local_ready" if spec.local else "qualified"
                base["qualification_score"] = _score(base)
                return base
            except urllib.error.HTTPError as exc:
                base["http_status"] = int(getattr(exc, "code", 0) or 0)
                failures.append(f"http_{base['http_status']}")
            except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
                failures.append(_redact_text(f"{type(exc).__name__}: {exc}", [credential or ""]))
            except Exception as exc:
                failures.append(_redact_text(f"{type(exc).__name__}: {exc}", [credential or ""]))

        if spec.local:
            base["status"] = "local_unavailable"
        elif base.get("http_status") in {401, 403}:
            base["status"] = "credential_rejected"
        else:
            base["status"] = "probe_failed"
        base["notes"] = failures[-3:]
        base["qualification_score"] = 0.0
        return base

    def qualify_all(self, providers: Sequence[ProviderSpec] = policy_dynamic_value('dyn_25b68801523ffbf1844efbd2', PROVIDERS)) -> Dict[str, Any]:
        results = [self.qualify_provider(spec) for spec in providers]
        ranked = sorted(
            (
                {
                    "provider": r["provider"],
                    "status": r["status"],
                    "qualification_score": r.get("qualification_score", 0.0),
                    "latency_ms": r.get("latency_ms"),
                    "models_count": r.get("models_count"),
                    "free_models_count": r.get("free_models_count"),
                    "local": r.get("local"),
                }
                for r in results
                if r.get("status") in {"qualified", "local_ready"}
            ),
            key=lambda x: (-float(x.get("qualification_score") or 0.0), str(x.get("provider"))),
        )
        return {
            "version": VERSION,
            "mode": "zero_spend_qualification",
            "observed_at": utc_now(),
            "providers": results,
            "qualified_count": sum(1 for r in results if r.get("status") == "qualified"),
            "local_ready_count": sum(1 for r in results if r.get("status") == "local_ready"),
            "missing_credential_count": sum(1 for r in results if r.get("status") == "missing_credential"),
            "rejected_count": sum(1 for r in results if r.get("status") == "credential_rejected"),
            "probe_failed_count": sum(1 for r in results if r.get("status") in {"probe_failed", "local_unavailable"}),
            "ranked": ranked,
            "safety": {
                "automatic_spend": False,
                "inference_executed": False,
                "billable_search_executed": False,
                "remote_gpu_execution": False,
                "secret_values_persisted_in_report": False,
            },
        }


def write_reports(report: Mapping[str, Any], root: Optional[Path] = None) -> Dict[str, str]:
    root = root or project_root()
    diagnostics = root / "data" / "diagnostics"
    diagnostics.mkdir(parents=True, exist_ok=True)
    path = diagnostics / "resource_provider_qualification_r31.json"
    evidence_path = diagnostics / "resource_provider_broker_evidence_r31.json"

    report_payload = dict(report)
    text = json.dumps(report_payload, ensure_ascii=False, indent=2, sort_keys=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)

    evidence = {
        "version": VERSION,
        "observed_at": report.get("observed_at"),
        "providers": [
            {
                "provider": item.get("provider"),
                "status": item.get("status"),
                "credential_present": item.get("credential_present"),
                "auth_verified": item.get("auth_verified"),
                "models_count": item.get("models_count"),
                "free_models_count": item.get("free_models_count"),
                "latency_ms": item.get("latency_ms"),
                "qualification_score": item.get("qualification_score"),
                "zero_spend_probe": True,
                "inference_authorized": False,
            }
            for item in report.get("providers", [])
            if isinstance(item, Mapping)
        ],
        "ranked": report.get("ranked", []),
        "automatic_spend": False,
        "remote_gpu_execution": False,
    }
    tmp_evidence = evidence_path.with_suffix(evidence_path.suffix + ".tmp")
    tmp_evidence.write_text(json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp_evidence, evidence_path)
    return {"report": str(path), "broker_evidence": str(evidence_path)}


def status(root: Optional[Path] = None) -> Dict[str, Any]:
    root = root or project_root()
    path = root / "data" / "diagnostics" / "resource_provider_qualification_r31.json"
    if not path.is_file():
        return {"version": VERSION, "status": "never_run", "report_path": str(path)}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {
            "version": VERSION,
            "status": "report_invalid",
            "report_path": str(path),
            "error": _redact_text(f"{type(exc).__name__}: {exc}"),
        }
    return {
        "version": VERSION,
        "status": "ok",
        "report_path": str(path),
        "observed_at": data.get("observed_at"),
        "qualified_count": data.get("qualified_count"),
        "local_ready_count": data.get("local_ready_count"),
        "missing_credential_count": data.get("missing_credential_count"),
        "rejected_count": data.get("rejected_count"),
        "probe_failed_count": data.get("probe_failed_count"),
        "ranked": data.get("ranked", []),
        "safety": data.get("safety", {}),
    }
