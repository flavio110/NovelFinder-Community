from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import hashlib
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from datetime import datetime, timezone

from .completion_store_a113 import CompletionStore


def _validate_http_url(url: str) -> str:
    candidate = str(url or "")
    if (
        not candidate
        or candidate != candidate.strip()
        or any(ord(char) < 0x20 or ord(char) == 0x7F for char in candidate)
    ):
        raise ValueError("PROVIDER_BASE_URL_INVALID")
    try:
        parsed = urllib.parse.urlsplit(candidate)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("PROVIDER_BASE_URL_INVALID") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or any(char.isspace() for char in parsed.netloc)
        or parsed.username is not None
        or parsed.password is not None
        or port == 0
    ):
        raise ValueError("PROVIDER_BASE_URL_INVALID")
    return candidate


class _RejectFileHandler(urllib.request.FileHandler):
    def file_open(self, req: urllib.request.Request) -> Any:
        raise urllib.error.URLError("Unsupported URL scheme")


class _RejectFTPHandler(urllib.request.FTPHandler):
    def ftp_open(self, req: urllib.request.Request) -> Any:
        raise urllib.error.URLError("Unsupported URL scheme")


class _RejectDataHandler(urllib.request.DataHandler):
    def data_open(self, req: urllib.request.Request) -> Any:
        raise urllib.error.URLError("Unsupported URL scheme")


class _HTTPOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        _validate_http_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_HTTP_ONLY_OPENER = urllib.request.build_opener(
    _RejectFTPHandler,
    _RejectFileHandler,
    _RejectDataHandler,
    _HTTPOnlyRedirectHandler,
)


def _open_http_url(
    request: urllib.request.Request,
    *,
    timeout: float | None = None,
) -> Any:
    _validate_http_url(request.full_url)
    return _HTTP_ONLY_OPENER.open(request, timeout=timeout)

VERSION = "A1.13.11-adaptive-resource-broker-unified-fabric-1"


def _hash_error(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8", "replace")).hexdigest()


def _safe_json(text: str) -> Any:
    try:
        return json.loads(text)
    except Exception:
        return None


def _extract_json_object(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    obj = _safe_json(raw)
    if isinstance(obj, dict):
        return obj
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        obj = _safe_json(raw[start : end + 1])
        if isinstance(obj, dict):
            return obj
    return {}


@dataclass(slots=True)
class Provider:
    provider_id: str
    kind: str
    base_url: str
    model: str
    paid: bool = False
    enabled: bool = False
    key_env: str = ""
    input_per_million_usd: float = 0.0
    output_per_million_usd: float = 0.0
    quality_prior: float = 0.75
    latency_prior_ms: float = 30000.0
    roles: tuple[str, ...] = field(default_factory=tuple)
    extra_headers: dict[str, str] = field(default_factory=dict)
    required_envs: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        normalized_base_url = str(self.base_url or "").strip()
        _validate_http_url(normalized_base_url)
        self.base_url = normalized_base_url

    @property
    def has_credentials(self) -> bool:
        if self.kind in {"ollama", "hermes_local", "local_openai"}:
            return all(bool(os.getenv(name, "").strip()) for name in self.required_envs)
        key_ok = bool(self.key_env and os.getenv(self.key_env, "").strip())
        return key_ok and all(bool(os.getenv(name, "").strip()) for name in self.required_envs)


DEFAULT_SETTINGS: dict[str, Any] = {
    "strategy": "balanced_speed",
    "allow_local": True,
    "allow_free_external": True,
    "allow_paid_external": False,
    "automatic_paid": False,
    "existing_paid_capacity_first": True,
    "local_first_when_efficient": True,
    "allow_unknown_pricing": False,
    "unknown_price_reservation_usd": 0.25,
    "max_cost_per_task_usd": 0.0,
    "max_cost_per_hour_usd": 0.0,
    "max_cost_per_day_usd": 0.0,
    "max_identical_paid_retry": 2,
    "request_timeout_seconds": 180.0,
    "max_output_tokens": 900,
    "council_remote_timeout_seconds": 18.0,
    "council_local_timeout_seconds": 30.0,
    "council_max_output_tokens": 520,
    "council_total_budget_seconds": 40.0,
    "provider_failure_cooldown_seconds": 600.0,

    # A15.25 local recovery authority.
    #
    # Recoverable local failures must not inherit the legacy
    # ten-minute terminal cooldown.
    "local_provider_timeout_seconds": 45.0,

    # A15.26 workload-physics timeout authority.
    #
    # Timeout is derived from input size + requested output instead
    # of assigning every local request the same fixed wall clock.
    "local_workload_timeout_min_seconds": 30.0,
    "local_workload_timeout_max_seconds": 75.0,
    "local_workload_timeout_base_seconds": 30.0,
    "local_workload_prompt_seconds_per_1000_chars": 1.0,
    "local_workload_output_seconds_per_100_tokens": 1.2,
    "local_reasoning_model_timeout_penalty_seconds": 6.0,

    # A15.30 near-deadline recovery.
    "local_near_deadline_ratio": 0.97,
    "local_near_deadline_retry_multiplier": 1.30,
    "local_near_deadline_observed_multiplier": 1.20,
    "local_near_deadline_retry_cap_seconds": 90.0,

    # A15.32 adaptive temporal capacity.
    #
    # Workload prediction is an expected runtime, not a hard deadline.
    # Preserve bounded execution while adding explicit uncertainty
    # capacity before the provider is declared timed out.
    "local_workload_uncertainty_margin_ratio": 0.25,
    "local_workload_uncertainty_margin_min_seconds": 8.0,

    # A15.34 observed runtime learning.
    #
    # Temporal learning is separate from cooldown/recovery state.
    # TIMEOUT samples are right-censored observations:
    #
    #     actual_runtime >= observed_timeout
    #
    # Successful samples update an EWMA mean and variance.
    "local_runtime_learning_enabled": True,
    "local_runtime_learning_alpha": 0.25,
    "local_runtime_learning_sigma_multiplier": 1.50,
    "local_runtime_learning_timeout_margin_ratio": 0.10,
    "local_runtime_learning_timeout_margin_min_seconds": 3.0,
    "local_runtime_learning_min_samples": 1,

    "local_timeout_cooldown_base_seconds": 15.0,
    "local_timeout_cooldown_cap_seconds": 120.0,
    "local_connection_cooldown_base_seconds": 10.0,
    "local_connection_cooldown_cap_seconds": 120.0,
    "local_invalid_json_cooldown_base_seconds": 5.0,
    "local_invalid_json_cooldown_cap_seconds": 60.0,
    "local_hard_failure_cooldown_base_seconds": 120.0,
    "local_hard_failure_cooldown_cap_seconds": 600.0,
    "cognitive_council_early_consensus_ratio": 0.70,
    "cognitive_council_enabled": True,
    "cognitive_council_max_members": 3,
    "cognitive_council_min_valid": 2,
    "cognitive_council_force_hermes": False,
    "cognitive_council_force_hermes_roles": ["research", "tools", "agent"],
    "autostart_hermes": True,
    "providers": [
        {
            "provider_id": "ollama_reasoning",
            "kind": "ollama",
            "base_url": "http://127.0.0.1:11434",
            "model": "qwen3.5:2b",
            "paid": False,
            "quality_prior": 0.82,
            "latency_prior_ms": 70000,
            "roles": ["reasoning", "general"],
        },
        {
            "provider_id": "ollama_code",
            "kind": "ollama",
            "base_url": "http://127.0.0.1:11434",
            "model": "qwen3.5:2b",
            "paid": False,
            "quality_prior": 0.86,
            "latency_prior_ms": 90000,
            "roles": ["code"],
        },
        {
            "provider_id": "ollama_mathphys",
            "kind": "ollama",
            "base_url": "http://127.0.0.1:11434",
            "model": "qwen3.5:2b",
            "paid": False,
            "quality_prior": 0.90,
            "latency_prior_ms": 100000,
            "roles": ["math", "physics", "reasoning"],
        },
        {
            "provider_id": "ollama_tools",
            "kind": "ollama",
            "base_url": "http://127.0.0.1:11434",
            "model": "qwen3.5:2b",
            "paid": False,
            "quality_prior": 0.84,
            "latency_prior_ms": 85000,
            "roles": ["tools", "agent"],
        },
        {
            "provider_id": "hermes_agent_local",
            "kind": "hermes_local",
            "base_url": "http://127.0.0.1:8642/v1",
            "model": "qwen3.5:2b",
            "key_env": "HERMES_API_KEY",
            "paid": False,
            "quality_prior": 0.91,
            "latency_prior_ms": 80000,
            "roles": ["reasoning", "research", "tools", "agent", "general"],
        },
        {
            "provider_id": "openrouter",
            "kind": "openai_compatible",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "${OPENROUTER_MODEL}",
            "key_env": "OPENROUTER_API_KEY",
            "paid": True,
            "quality_prior": 0.93,
            "latency_prior_ms": 12000,
            "roles": ["reasoning", "code", "tools", "general"],
        },
        {
            "provider_id": "groq",
            "kind": "openai_compatible",
            "base_url": "https://api.groq.com/openai/v1",
            "model": "${GROQ_MODEL}",
            "key_env": "GROQ_API_KEY",
            "paid": True,
            "quality_prior": 0.86,
            "latency_prior_ms": 5000,
            "roles": ["reasoning", "code", "general"],
        },
        {
            "provider_id": "cerebras",
            "kind": "openai_compatible",
            "base_url": "https://api.cerebras.ai/v1",
            "model": "${CEREBRAS_MODEL}",
            "key_env": "CEREBRAS_API_KEY",
            "paid": True,
            "quality_prior": 0.88,
            "latency_prior_ms": 4500,
            "roles": ["reasoning", "code", "general"],
        },
        {
            "provider_id": "together",
            "kind": "openai_compatible",
            "base_url": "https://api.together.xyz/v1",
            "model": "${TOGETHER_MODEL}",
            "key_env": "TOGETHER_API_KEY",
            "paid": True,
            "quality_prior": 0.88,
            "latency_prior_ms": 10000,
            "roles": ["reasoning", "code", "general"],
        },
        {
            "provider_id": "nvidia_nim",
            "kind": "openai_compatible",
            "base_url": "https://integrate.api.nvidia.com/v1",
            "model": "${NVIDIA_MODEL}",
            "key_env": "NVIDIA_API_KEY",
            "paid": True,
            "quality_prior": 0.89,
            "latency_prior_ms": 10000,
            "roles": ["reasoning", "code", "general"],
        },
        {
            "provider_id": "gemini",
            "kind": "openai_compatible",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "model": "gemini-3.7-flash",
            "key_env": "GEMINI_API_KEY",
            "paid": True,
            "quality_prior": 0.90,
            "latency_prior_ms": 9000,
            "roles": ["reasoning", "research", "code", "general"],
        },
        {
            "provider_id": "siliconflow",
            "kind": "openai_compatible",
            "base_url": "https://api.siliconflow.com/v1",
            "model": "Qwen/Qwen3-32B",
            "key_env": "SILICONFLOW_API_KEY",
            "paid": True,
            "quality_prior": 0.87,
            "latency_prior_ms": 10000,
            "roles": ["reasoning", "research", "code", "general"],
        },
        {
            "provider_id": "mistral",
            "kind": "openai_compatible",
            "base_url": "https://api.mistral.ai/v1",
            "model": "mistral-small-latest",
            "key_env": "MISTRAL_API_KEY",
            "paid": True,
            "quality_prior": 0.87,
            "latency_prior_ms": 9000,
            "roles": ["reasoning", "code", "general"],
        },
        {
            "provider_id": "cohere",
            "kind": "openai_compatible",
            "base_url": "https://api.cohere.ai/compatibility/v1",
            "model": "command-a-plus-05-2026",
            "key_env": "COHERE_API_KEY",
            "paid": True,
            "quality_prior": 0.86,
            "latency_prior_ms": 10000,
            "roles": ["reasoning", "research", "general"],
        },
        {
            "provider_id": "huggingface_router",
            "kind": "openai_compatible",
            "base_url": "https://router.huggingface.co/v1",
            "model": "openai/gpt-oss-120b:groq",
            "key_env": "HF_TOKEN",
            "paid": True,
            "quality_prior": 0.86,
            "latency_prior_ms": 11000,
            "roles": ["reasoning", "code", "general"],
        },
        {
            "provider_id": "cloudflare_workers_ai",
            "kind": "openai_compatible",
            "base_url": "https://api.cloudflare.com/client/v4/accounts/${CLOUDFLARE_ACCOUNT_ID}/ai/v1",
            "model": "@cf/openai/gpt-oss-20b",
            "key_env": "CLOUDFLARE_API_TOKEN",
            "required_envs": ["CLOUDFLARE_ACCOUNT_ID"],
            "paid": True,
            "quality_prior": 0.84,
            "latency_prior_ms": 10000,
            "roles": ["reasoning", "code", "general"],
        },
        {
            "provider_id": "omniroute_local",
            "kind": "local_openai",
            "base_url": "http://127.0.0.1:20128/v1",
            "model": "",
            "key_env": "OMNIROUTE_API_KEY",
            "paid": True,
            "quality_prior": 0.92,
            "latency_prior_ms": 4500,
            "roles": ["reasoning", "research", "code", "tools", "general"],
        },
        {
            "provider_id": "runpod_qwen3_public",
            "kind": "openai_compatible",
            "base_url": "https://api.runpod.ai/v2/qwen3-32b-awq/openai/v1",
            "model": "Qwen/Qwen3-32B-AWQ",
            "key_env": "RUNPOD_API_KEY",
            "paid": True,
            "input_per_million_usd": 10.0,
            "output_per_million_usd": 10.0,
            "quality_prior": 0.91,
            "latency_prior_ms": 7000,
            "roles": ["reasoning", "code", "general"],
        },
        {
            "provider_id": "openai",
            "kind": "openai_compatible",
            "base_url": "https://api.openai.com/v1",
            "model": "${OPENAI_MODEL}",
            "key_env": "OPENAI_API_KEY",
            "paid": True,
            "quality_prior": 0.95,
            "latency_prior_ms": 9000,
            "roles": ["reasoning", "code", "tools", "general"],
        },
    ],
}


def _expand_env(value: str) -> str:
    text = str(value or "")
    if text.startswith("${") and text.endswith("}"):
        return os.getenv(text[2:-1], "").strip()
    return text


def _expand_env_template(value: str) -> str:
    text = str(value or "")
    import re
    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: os.getenv(m.group(1), "").strip(), text)


class AdaptiveResourceBroker:
    def __init__(self, root: Path | str, store: CompletionStore, settings: dict[str, Any] | None = None) -> None:
        self.root = Path(root)
        self.store = store
        self._load_novelfinder_credentials()
        self.settings = dict(DEFAULT_SETTINGS)
        if settings:
            for key, value in settings.items():
                if key != "providers":
                    self.settings[key] = value
            if isinstance(settings.get("providers"), list):
                self.settings["providers"] = settings["providers"]
        self.providers = policy_dynamic_value('dyn_cbdecc4040def886bb055bdf', self._providers())
        self._ollama_models_cache: dict[str, tuple[float, set[str]]] = {}
        self._hermes_ready_cache: tuple[float, bool, str] = (0.0, False, "")
        self._remote_models_cache: dict[str, tuple[float, list[str]]] = {}
        self._legacy_evidence_cache: tuple[float, dict[str, dict[str, Any]]] = (0.0, {})

    def _load_novelfinder_credentials(self) -> None:
        """Load the existing NovelFinder credential store into this process when available.

        Secrets stay inside the existing NovelFinder credential mechanism. This bridge never
        writes or prints credential values.
        """
        try:
            from novelfinder.services.api_credentials import apply_api_credentials_to_environment
            apply_api_credentials_to_environment(overwrite=False)
        except Exception:
            return

    def _providers(self) -> list[Provider]:
        out: list[Provider] = []
        for raw in self.settings.get("providers") or []:
            if not isinstance(raw, dict):
                continue
            model = _expand_env(str(raw.get("model") or ""))
            extra_headers = {str(k): _expand_env(str(v)) for k, v in dict(raw.get("extra_headers") or {}).items()}
            out.append(
                Provider(
                    provider_id=str(raw.get("provider_id") or "").strip(),
                    kind=str(raw.get("kind") or "").strip(),
                    base_url=_expand_env_template(str(raw.get("base_url") or "")).rstrip("/"),
                    model=model,
                    paid=bool(raw.get("paid", False)),
                    enabled=bool(raw.get("enabled", True)),
                    key_env=str(raw.get("key_env") or "").strip(),
                    input_per_million_usd=float(raw.get("input_per_million_usd") or 0.0),
                    output_per_million_usd=float(raw.get("output_per_million_usd") or 0.0),
                    quality_prior=float(raw.get("quality_prior") or 0.75),
                    latency_prior_ms=float(raw.get("latency_prior_ms") or 30000.0),
                    roles=tuple(str(x) for x in (raw.get("roles") or [])),
                    extra_headers=extra_headers,
                    required_envs=tuple(str(x) for x in (raw.get("required_envs") or [])),
                )
            )
        return [p for p in out if p.provider_id]

    def _ollama_models(self, base_url: str) -> set[str]:
        now = time.time()
        endpoint = str(base_url or "").rstrip("/").casefold()
        cached = self._ollama_models_cache.get(endpoint)
        if cached is not None and now - cached[0] < 30.0:
            return set(cached[1])
        models: set[str] = set()
        try:
            req = urllib.request.Request(base_url.rstrip("/") + "/api/tags", method="GET")
            with _open_http_url(req, timeout=3.0) as response:
                payload = json.loads(response.read().decode("utf-8", "replace"))
            for item in payload.get("models") or []:
                name = str((item or {}).get("name") or "").strip()
                if name:
                    models.add(name)
        except Exception:
            pass
        self._ollama_models_cache[endpoint] = (now, set(models))
        return models

    def _hermes_ready(self, provider: Provider) -> tuple[bool, str]:
        now = time.time()
        cached_at, cached_ok, cached_model = self._hermes_ready_cache
        if now - cached_at < 20.0:
            if cached_ok and cached_model:
                provider.model = policy_dynamic_value('dyn_a3171f8d5cf3bd0aa166cddc', cached_model)
            return cached_ok, cached_model
    
        if bool(self.settings.get("autostart_hermes", True)):
            try:
                from novelfinder.services.hermes_local_sidecar_r453 import start_gateway
                start_gateway(self.root, wait_seconds=8.0)
            except Exception:
                pass
    
        base = str(provider.base_url or "").rstrip("/")
        if not (
            base.startswith("http://127.0.0.1:")
            or base.startswith("http://localhost:")
            or base.startswith("http://[::1]:")
        ):
            self._hermes_ready_cache = (now, False, "")
            return False, ""
        headers = {"Accept": "application/json"}
        key = os.getenv(provider.key_env, "").strip() if provider.key_env else ""
        if key:
            headers["Authorization"] = "Bearer " + key
        try:
            req = urllib.request.Request(base + "/models", headers=headers, method="GET")
            with _open_http_url(req, timeout=4.0) as response:
                payload = json.loads(response.read().decode("utf-8", "replace"))
            models: list[str] = []
            for item in payload.get("data") or []:
                if isinstance(item, dict):
                    name = str(item.get("id") or item.get("name") or "").strip()
                    if name:
                        models.append(name)
            selected = provider.model if provider.model in policy_dynamic_value('dyn_d1f51dda3a0b08b53b166dab', models) else (models[0] if models else provider.model)
            ok = bool(selected)
            if ok:
                provider.model = policy_dynamic_value('dyn_14533079b6880873fb684a10', selected)
            self._hermes_ready_cache = (now, ok, selected if ok else "")
            return ok, selected if ok else ""
        except Exception:
            self._hermes_ready_cache = (now, False, "")
            return False, ""
    
    def _legacy_provider_evidence(self) -> dict[str, dict[str, Any]]:
        now = time.time()
        cached_at, cached = self._legacy_evidence_cache
        if now - cached_at < 120.0:
            return dict(cached)
        evidence: dict[str, dict[str, Any]] = {}
        try:
            from novelfinder.services.resource_compute_broker import ResourceComputeBroker
            try:
                legacy = ResourceComputeBroker(self.root)
            except TypeError:
                legacy = ResourceComputeBroker()
            raw = legacy.providers_status()
            if isinstance(raw, dict) and isinstance(raw.get("result"), list):
                rows = raw.get("result") or []
            elif isinstance(raw, list):
                rows = raw
            else:
                rows = []
            aliases = {"huggingface": "huggingface_router", "hermes": "hermes_agent_local"}
            for item in rows:
                if not isinstance(item, dict):
                    continue
                pid = str(item.get("provider") or item.get("provider_id") or "").strip()
                if not pid:
                    continue
                evidence[aliases.get(pid, pid)] = dict(item)
        except Exception:
            evidence = {}
        self._legacy_evidence_cache = (now, dict(evidence))
        return evidence

    @staticmethod
    def _a1525_is_local_provider(
        provider: Provider,
    ) -> bool:
        return str(
            getattr(
                provider,
                "kind",
                "",
            )
            or ""
        ).casefold() in {
            "ollama",
            "hermes_local",
            "local_openai",
        }

    def _a1526_local_timeout_seconds(
        self,
        provider: Provider,
        *,
        prompt_chars: int,
        output_tokens: int,
    ) -> tuple[float, dict[str, Any]]:
        """Predict bounded local wall-clock budget from workload.

        This is intentionally simple and observable:

            T = B + alpha * input_chars
                  + beta * requested_output

        A small reasoning-model penalty is added for slower reasoning
        models.  The result remains bounded; this is not an unlimited
        timeout increase.
        """

        prompt_chars = max(
            0,
            int(
                prompt_chars
                or 0
            ),
        )

        output_tokens = max(
            64,
            int(
                output_tokens
                or 64
            ),
        )

        minimum = max(
            10.0,
            float(
                self.settings.get(
                    "local_workload_timeout_min_seconds"
                )
                or 30.0
            ),
        )

        maximum = max(
            minimum,
            float(
                self.settings.get(
                    "local_workload_timeout_max_seconds"
                )
                or 75.0
            ),
        )

        base = float(
            self.settings.get(
                "local_workload_timeout_base_seconds"
            )
            or 30.0
        )

        prompt_rate = float(
            self.settings.get(
                "local_workload_prompt_seconds_per_1000_chars"
            )
            or 1.0
        )

        output_rate = float(
            self.settings.get(
                "local_workload_output_seconds_per_100_tokens"
            )
            or 1.2
        )

        prompt_seconds = min(
            24.0,
            (
                prompt_chars
                / 1000.0
            )
            * prompt_rate,
        )

        output_seconds = min(
            24.0,
            (
                output_tokens
                / 100.0
            )
            * output_rate,
        )

        model_name = str(
            getattr(
                provider,
                "model",
                "",
            )
            or ""
        ).casefold()

        reasoning_penalty = 0.0

        if (
            "qwen3" in model_name
            or "reasoning" in str(
                getattr(
                    provider,
                    "provider_id",
                    "",
                )
                or ""
            ).casefold()
        ):
            reasoning_penalty = float(
                self.settings.get(
                    "local_reasoning_model_timeout_penalty_seconds"
                )
                or 6.0
            )

        # A15.32:
        #
        # `predicted` is the expected wall-clock runtime.  Previous
        # policy also used that exact value as the hard provider
        # deadline, which left zero capacity for scheduler variance,
        # model warm-up, memory pressure or generation variance.
        expected_runtime = (
            base
            + prompt_seconds
            + output_seconds
            + reasoning_penalty
        )

        uncertainty_margin_ratio = max(
            0.0,
            float(
                self.settings.get(
                    "local_workload_uncertainty_margin_ratio"
                )
                or 0.25
            ),
        )

        uncertainty_margin_min = max(
            0.0,
            float(
                self.settings.get(
                    "local_workload_uncertainty_margin_min_seconds"
                )
                or 8.0
            ),
        )

        uncertainty_margin = max(
            uncertainty_margin_min,
            expected_runtime
            * uncertainty_margin_ratio,
        )

        (
            learned_runtime_floor,
            runtime_learning_meta,
        ) = self._a1534_learned_runtime_floor(
            provider,
            prompt_chars=prompt_chars,
            physical_expected_seconds=(
                expected_runtime
            ),
        )

        deadline_candidate = max(
            (
                expected_runtime
                + uncertainty_margin
            ),
            learned_runtime_floor,
        )

        timeout = max(
            minimum,
            min(
                maximum,
                deadline_candidate,
            ),
        )

        estimated_prompt_tokens = max(
            1,
            int(
                round(
                    prompt_chars
                    / 4.0
                )
            ),
        )

        telemetry = {
            "policy": (
                "a1526_workload_physics"
            ),
            "prompt_chars": (
                prompt_chars
            ),
            "estimated_prompt_tokens": (
                estimated_prompt_tokens
            ),
            "requested_output_tokens": (
                output_tokens
            ),
            "estimated_total_tokens": (
                estimated_prompt_tokens
                + output_tokens
            ),
            "base_seconds": round(
                base,
                2,
            ),
            "expected_runtime_seconds": round(
                expected_runtime,
                2,
            ),
            "uncertainty_margin_seconds": round(
                uncertainty_margin,
                2,
            ),
            "uncertainty_margin_ratio": round(
                uncertainty_margin_ratio,
                4,
            ),
            "deadline_candidate_seconds": round(
                deadline_candidate,
                2,
            ),
            "learned_runtime_floor_seconds": round(
                learned_runtime_floor,
                2,
            ),
            "runtime_learning": (
                runtime_learning_meta
            ),
            "prompt_seconds": round(
                prompt_seconds,
                2,
            ),
            "output_seconds": round(
                output_seconds,
                2,
            ),
            "reasoning_penalty_seconds": round(
                reasoning_penalty,
                2,
            ),
            "timeout_seconds": round(
                timeout,
                2,
            ),
            "bounded": True,
        }

        return (
            timeout,
            telemetry,
        )

    @staticmethod
    def _a1530_workload_bucket(
        prompt_chars: int,
    ) -> str:
        value = max(
            0,
            int(
                prompt_chars
                or 0
            ),
        )

        if value <= 8000:
            return "small"

        if value <= 20000:
            return "medium"

        if value <= 40000:
            return "large"

        return "xlarge"

    def _a1530_near_deadline(
        self,
        *,
        latency_ms: float,
        timeout_seconds: float,
    ) -> bool:
        timeout_seconds = max(
            0.001,
            float(
                timeout_seconds
                or 0.0
            ),
        )

        elapsed_seconds = max(
            0.0,
            float(
                latency_ms
                or 0.0
            )
            / 1000.0,
        )

        ratio = float(
            self.settings.get(
                "local_near_deadline_ratio"
            )
            or 0.97
        )

        return (
            elapsed_seconds
            >= timeout_seconds
            * ratio
        )

    def _a1530_extended_deadline(
        self,
        *,
        current_timeout: float,
        observed_latency_ms: float,
    ) -> float:
        current_timeout = max(
            1.0,
            float(
                current_timeout
                or 1.0
            ),
        )

        observed_seconds = max(
            0.0,
            float(
                observed_latency_ms
                or 0.0
            )
            / 1000.0,
        )

        predicted = (
            current_timeout
            * float(
                self.settings.get(
                    "local_near_deadline_retry_multiplier"
                )
                or 1.30
            )
        )

        observed = (
            observed_seconds
            * float(
                self.settings.get(
                    "local_near_deadline_observed_multiplier"
                )
                or 1.20
            )
        )

        cap = max(
            current_timeout,
            float(
                self.settings.get(
                    "local_near_deadline_retry_cap_seconds"
                )
                or 90.0
            ),
        )

        return min(
            cap,
            max(
                predicted,
                observed,
            ),
        )

    @staticmethod
    def _a1525_failure_class(
        error: Any = None,
        *,
        invalid_json: bool = False,
    ) -> str:
        """Classify provider failure by recoverability."""

        if invalid_json:
            return "INVALID_JSON"

        name = ""

        if isinstance(
            error,
            BaseException,
        ):
            name = type(
                error
            ).__name__

        raw = (
            (
                name
                + " "
                + str(
                    error
                    or ""
                )
            )
            .strip()
            .casefold()
        )

        timeout_tokens = (
            "timeout",
            "timed out",
            "read timed out",
            "readtimeout",
            "timeouterror",
        )

        if any(
            token in raw
            for token in timeout_tokens
        ):
            return "TIMEOUT"

        connection_tokens = (
            "connection refused",
            "connection reset",
            "connection aborted",
            "remote disconnected",
            "broken pipe",
            "urlerror",
            "network is unreachable",
            "temporarily unavailable",
        )

        if any(
            token in raw
            for token in connection_tokens
        ):
            return "CONNECTION_TRANSIENT"

        if not raw:
            return "UNKNOWN"

        return "HARD_ERROR"

    @staticmethod
    def _a1525_backoff_seconds(
        failure_class: str,
        consecutive_failures: int,
        settings: dict[str, Any] | None = None,
    ) -> int:
        """Bounded exponential cooldown by failure recoverability."""

        settings = (
            settings
            if isinstance(
                settings,
                dict,
            )
            else {}
        )

        failure_class = str(
            failure_class
            or "UNKNOWN"
        ).upper()

        streak = max(
            1,
            int(
                consecutive_failures
                or 1
            ),
        )

        exponent = min(
            streak - 1,
            3,
        )

        if failure_class in {
            "TIMEOUT",
            "TIMEOUT_NEAR_DEADLINE",
        }:
            base = float(
                settings.get(
                    "local_timeout_cooldown_base_seconds",
                    15.0,
                )
                or 15.0
            )

            cap = float(
                settings.get(
                    "local_timeout_cooldown_cap_seconds",
                    120.0,
                )
                or 120.0
            )

        elif failure_class == "CONNECTION_TRANSIENT":
            base = float(
                settings.get(
                    "local_connection_cooldown_base_seconds",
                    10.0,
                )
                or 10.0
            )

            cap = float(
                settings.get(
                    "local_connection_cooldown_cap_seconds",
                    120.0,
                )
                or 120.0
            )

        elif failure_class == "INVALID_JSON":
            base = float(
                settings.get(
                    "local_invalid_json_cooldown_base_seconds",
                    5.0,
                )
                or 5.0
            )

            cap = float(
                settings.get(
                    "local_invalid_json_cooldown_cap_seconds",
                    60.0,
                )
                or 60.0
            )

        elif failure_class == "UNKNOWN":
            base = 30.0
            cap = 180.0

        else:
            base = float(
                settings.get(
                    "local_hard_failure_cooldown_base_seconds",
                    120.0,
                )
                or 120.0
            )

            cap = float(
                settings.get(
                    "local_hard_failure_cooldown_cap_seconds",
                    600.0,
                )
                or 600.0
            )

        seconds = min(
            cap,
            base
            * (
                2
                ** exponent
            ),
        )

        return max(
            1,
            int(
                round(
                    seconds
                )
            ),
        )

    def _a1525_recovery_path(
        self,
    ) -> Path:
        root = Path(
            getattr(
                self,
                "root",
                derive_project_root(),
            )
        )

        return (
            root
            / "data"
            / "work_control"
            / "provider_recovery_a113.json"
        )

    def _a1525_load_recovery(
        self,
    ) -> dict[str, Any]:
        path = (
            self._a1525_recovery_path()
        )

        try:
            raw = json.loads(
                path.read_text(
                    encoding="utf-8",
                )
            )

            if isinstance(
                raw,
                dict,
            ):
                return raw

        except Exception:
            pass

        return {
            "version": (
                "A1.13.13A.10.9.15.30.2"
            ),
            "providers": {},
        }

    def _a1525_save_recovery(
        self,
        payload: dict[str, Any],
    ) -> None:
        path = (
            self._a1525_recovery_path()
        )

        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        payload[
            "version"
        ] = (
            "A1.13.13A.10.9.15.30.2"
        )

        payload[
            "updated_at"
        ] = datetime.now(
            timezone.utc
        ).isoformat()

        tmp = path.with_suffix(
            path.suffix
            + ".tmp"
        )

        tmp.write_text(
            json.dumps(
                payload,
                indent=2,
                ensure_ascii=False,
                default=str,
            )
            + "\n",
            encoding="utf-8",
        )

        tmp.replace(
            path
        )

    def _a1534_runtime_learning_key(
        self,
        provider: Provider,
        *,
        prompt_chars: int,
    ) -> tuple[str, str]:
        bucket = self._a1530_workload_bucket(
            prompt_chars
        )

        provider_id = str(
            provider.provider_id
            or ""
        ).strip()

        model = str(
            provider.model
            or ""
        ).strip()

        key = (
            provider_id
            + "::"
            + model
            + "::"
            + bucket
        )

        return key, bucket

    def _a1534_runtime_learning_row(
        self,
        provider: Provider,
        *,
        prompt_chars: int,
    ) -> dict[str, Any]:
        if not bool(
            self.settings.get(
                "local_runtime_learning_enabled",
                True,
            )
        ):
            return {}

        state = self._a1525_load_recovery()

        learning = (
            state.get(
                "runtime_learning"
            )
            if isinstance(
                state.get(
                    "runtime_learning"
                ),
                dict,
            )
            else {}
        )

        key, _bucket = (
            self._a1534_runtime_learning_key(
                provider,
                prompt_chars=prompt_chars,
            )
        )

        row = learning.get(
            key
        )

        return (
            dict(row)
            if isinstance(
                row,
                dict,
            )
            else {}
        )

    def _a1534_record_runtime_observation(
        self,
        provider: Provider,
        *,
        prompt_chars: int,
        latency_ms: float,
        success: bool,
        timeout_censored: bool = False,
    ) -> dict[str, Any]:
        if not bool(
            self.settings.get(
                "local_runtime_learning_enabled",
                True,
            )
        ):
            return {}

        observed_seconds = max(
            0.0,
            float(
                latency_ms
                or 0.0
            )
            / 1000.0,
        )

        if observed_seconds <= 0.0:
            return {}

        state = self._a1525_load_recovery()

        learning = (
            state.get(
                "runtime_learning"
            )
            if isinstance(
                state.get(
                    "runtime_learning"
                ),
                dict,
            )
            else {}
        )

        key, bucket = (
            self._a1534_runtime_learning_key(
                provider,
                prompt_chars=prompt_chars,
            )
        )

        prior = (
            learning.get(
                key
            )
            if isinstance(
                learning.get(
                    key
                ),
                dict,
            )
            else {}
        )

        success_samples = max(
            0,
            int(
                prior.get(
                    "success_samples"
                )
                or 0
            ),
        )

        timeout_samples = max(
            0,
            int(
                prior.get(
                    "timeout_samples"
                )
                or 0
            ),
        )

        ewma = max(
            0.0,
            float(
                prior.get(
                    "ewma_success_seconds"
                )
                or 0.0
            ),
        )

        variance = max(
            0.0,
            float(
                prior.get(
                    "ewma_variance_seconds2"
                )
                or 0.0
            ),
        )

        censored_floor = max(
            0.0,
            float(
                prior.get(
                    "censored_lower_bound_seconds"
                )
                or 0.0
            ),
        )

        alpha = min(
            1.0,
            max(
                0.01,
                float(
                    self.settings.get(
                        "local_runtime_learning_alpha"
                    )
                    or 0.25
                ),
            ),
        )

        if success:
            success_samples += 1

            if ewma <= 0.0:
                ewma = observed_seconds
                variance = 0.0

            else:
                previous_mean = ewma

                ewma = (
                    alpha
                    * observed_seconds
                    + (
                        1.0
                        - alpha
                    )
                    * previous_mean
                )

                delta = (
                    observed_seconds
                    - previous_mean
                )

                variance = (
                    (
                        1.0
                        - alpha
                    )
                    * (
                        variance
                        + alpha
                        * delta
                        * delta
                    )
                )

        if timeout_censored:
            timeout_samples += 1

            censored_floor = max(
                censored_floor,
                observed_seconds,
            )

        learning[
            key
        ] = {
            "learning_key": key,
            "provider_id": str(
                provider.provider_id
                or ""
            ),
            "model": str(
                provider.model
                or ""
            ),
            "workload_bucket": bucket,
            "success_samples": success_samples,
            "timeout_samples": timeout_samples,
            "total_samples": (
                success_samples
                + timeout_samples
            ),
            "ewma_success_seconds": round(
                ewma,
                6,
            ),
            "ewma_variance_seconds2": round(
                variance,
                6,
            ),
            "censored_lower_bound_seconds": round(
                censored_floor,
                6,
            ),
            "last_observed_seconds": round(
                observed_seconds,
                6,
            ),
            "last_observation_type": (
                "success"
                if success
                else (
                    "timeout_censored"
                    if timeout_censored
                    else "failure"
                )
            ),
            "updated_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "raw_response_persisted": False,
        }

        state[
            "runtime_learning"
        ] = learning

        self._a1525_save_recovery(
            state
        )

        return dict(
            learning[
                key
            ]
        )

    def _a1534_learned_runtime_floor(
        self,
        provider: Provider,
        *,
        prompt_chars: int,
        physical_expected_seconds: float,
    ) -> tuple[float, dict[str, Any]]:
        row = self._a1534_runtime_learning_row(
            provider,
            prompt_chars=prompt_chars,
        )

        physical = max(
            0.0,
            float(
                physical_expected_seconds
                or 0.0
            ),
        )

        if not row:
            return (
                physical,
                {
                    "learning_active": False,
                    "physical_expected_seconds": round(
                        physical,
                        3,
                    ),
                },
            )

        success_samples = max(
            0,
            int(
                row.get(
                    "success_samples"
                )
                or 0
            ),
        )

        timeout_samples = max(
            0,
            int(
                row.get(
                    "timeout_samples"
                )
                or 0
            ),
        )

        ewma = max(
            0.0,
            float(
                row.get(
                    "ewma_success_seconds"
                )
                or 0.0
            ),
        )

        variance = max(
            0.0,
            float(
                row.get(
                    "ewma_variance_seconds2"
                )
                or 0.0
            ),
        )

        sigma = math.sqrt(
            variance
        )

        sigma_multiplier = max(
            0.0,
            float(
                self.settings.get(
                    "local_runtime_learning_sigma_multiplier"
                )
                or 1.50
            ),
        )

        success_floor = (
            ewma
            + sigma_multiplier
            * sigma
            if success_samples > 0
            else 0.0
        )

        censored_floor = max(
            0.0,
            float(
                row.get(
                    "censored_lower_bound_seconds"
                )
                or 0.0
            ),
        )

        timeout_margin_ratio = max(
            0.0,
            float(
                self.settings.get(
                    "local_runtime_learning_timeout_margin_ratio"
                )
                or 0.10
            ),
        )

        timeout_margin_min = max(
            0.0,
            float(
                self.settings.get(
                    "local_runtime_learning_timeout_margin_min_seconds"
                )
                or 3.0
            ),
        )

        censored_candidate = 0.0

        if censored_floor > 0.0:
            censored_candidate = (
                censored_floor
                + max(
                    timeout_margin_min,
                    censored_floor
                    * timeout_margin_ratio,
                )
            )

        learned_floor = max(
            physical,
            success_floor,
            censored_candidate,
        )

        return (
            learned_floor,
            {
                "learning_active": True,
                "learning_key": str(
                    row.get(
                        "learning_key"
                    )
                    or ""
                ),
                "success_samples": success_samples,
                "timeout_samples": timeout_samples,
                "physical_expected_seconds": round(
                    physical,
                    3,
                ),
                "ewma_success_seconds": round(
                    ewma,
                    3,
                ),
                "ewma_sigma_seconds": round(
                    sigma,
                    3,
                ),
                "success_floor_seconds": round(
                    success_floor,
                    3,
                ),
                "censored_lower_bound_seconds": round(
                    censored_floor,
                    3,
                ),
                "censored_candidate_seconds": round(
                    censored_candidate,
                    3,
                ),
                "learned_runtime_floor_seconds": round(
                    learned_floor,
                    3,
                ),
            },
        )

    def _a1525_record_failure(
        self,
        provider: Provider,
        *,
        failure_class: str,
        error_hash: str = "",
        latency_ms: float = 0.0,
        workload_bucket: str = "",
    ) -> dict[str, Any]:
        state = (
            self._a1525_load_recovery()
        )

        providers = (
            state.get(
                "providers"
            )
            if isinstance(
                state.get(
                    "providers"
                ),
                dict,
            )
            else {}
        )

        provider_id = str(
            provider.provider_id
            or ""
        )

        workload_bucket = str(
            workload_bucket
            or ""
        ).strip().casefold()

        recovery_key = (
            provider_id
            if not workload_bucket
            else (
                provider_id
                + "::"
                + workload_bucket
            )
        )

        prior = (
            providers.get(
                recovery_key
            )
            if isinstance(
                providers.get(
                    recovery_key
                ),
                dict,
            )
            else {}
        )

        prior_class = str(
            prior.get(
                "failure_class"
            )
            or ""
        )

        if (
            prior_class
            == failure_class
        ):
            streak = (
                int(
                    prior.get(
                        "consecutive_failures"
                    )
                    or 0
                )
                + 1
            )
        else:
            streak = 1

        cooldown = (
            self._a1525_backoff_seconds(
                failure_class,
                streak,
                self.settings,
            )
        )

        now_epoch = time.time()

        providers[
            recovery_key
        ] = {
            "provider_id": provider_id,
            "recovery_key": recovery_key,
            "workload_bucket": workload_bucket,
            "model": str(
                provider.model
                or ""
            ),
            "kind": str(
                provider.kind
                or ""
            ),
            "failure_class": (
                failure_class
            ),
            "error_hash": str(
                error_hash
                or ""
            ),
            "consecutive_failures": (
                streak
            ),
            "last_failure_epoch": (
                now_epoch
            ),
            "last_failure_at": (
                datetime.now(
                    timezone.utc
                ).isoformat()
            ),
            "latency_ms": round(
                float(
                    latency_ms
                    or 0.0
                ),
                2,
            ),
            "cooldown_seconds": (
                cooldown
            ),
            "next_eligible_epoch": (
                now_epoch
                + cooldown
            ),
            "recoverable": (
                failure_class
                in {
                    "TIMEOUT",
                    "TIMEOUT_NEAR_DEADLINE",
                    "CONNECTION_TRANSIENT",
                    "INVALID_JSON",
                    "UNKNOWN",
                }
            ),
            "recovery_action": (
                (
                    "FAST_LOCAL_FAILOVER"
                    if self._a1525_is_local_provider(
                        provider
                    )
                    else "FAST_REMOTE_FAILOVER"
                )
                if failure_class
                in {
                    "TIMEOUT",
                    "TIMEOUT_NEAR_DEADLINE",
                    "CONNECTION_TRANSIENT",
                    "INVALID_JSON",
                }
                else (
                    "LOCAL_BOUNDED_BACKOFF"
                    if self._a1525_is_local_provider(
                        provider
                    )
                    else "REMOTE_BOUNDED_BACKOFF"
                )
            ),
            "raw_response_persisted": (
                False
            ),
        }

        state[
            "providers"
        ] = providers

        self._a1525_save_recovery(
            state
        )

        return dict(
            providers[
                recovery_key
            ]
        )

    def _a1525_record_success(
        self,
        provider: Provider,
        *,
        workload_bucket: str = "",
    ) -> None:
        state = (
            self._a1525_load_recovery()
        )

        providers = (
            state.get(
                "providers"
            )
            if isinstance(
                state.get(
                    "providers"
                ),
                dict,
            )
            else {}
        )

        provider_id = str(
            provider.provider_id
            or ""
        )

        workload_bucket = str(
            workload_bucket
            or ""
        ).strip().casefold()

        recovery_key = (
            provider_id
            if not workload_bucket
            else (
                provider_id
                + "::"
                + workload_bucket
            )
        )

        changed = False

        if recovery_key in providers:
            providers.pop(
                recovery_key,
                None,
            )

            changed = True

        # Migration compatibility:
        # remove only the old unbucketed row for this same provider.
        # Other workload buckets remain untouched.
        if (
            workload_bucket
            and provider_id in providers
        ):
            providers.pop(
                provider_id,
                None,
            )

            changed = True

        if not changed:
            return

        state[
            "providers"
        ] = providers

        self._a1525_save_recovery(
            state
        )

    def _a1525_recovery_cooldown(
        self,
        provider: Provider,
        *,
        prompt_chars: int = 0,
    ) -> tuple[str, dict[str, Any]]:
        state = (
            self._a1525_load_recovery()
        )

        providers = (
            state.get(
                "providers"
            )
            if isinstance(
                state.get(
                    "providers"
                ),
                dict,
            )
            else {}
        )

        provider_id = str(
            provider.provider_id
            or ""
        )

        workload_bucket = (
            self._a1530_workload_bucket(
                prompt_chars
            )
            if int(
                prompt_chars
                or 0
            ) > 0
            else ""
        )

        recovery_key = (
            provider_id
            if not workload_bucket
            else (
                provider_id
                + "::"
                + workload_bucket
            )
        )

        row = providers.get(
            recovery_key
        )

        # A15.30.2 migration compatibility:
        # old A15.25/A15.26 rows were stored only by provider_id.
        if (
            not isinstance(
                row,
                dict,
            )
            and workload_bucket
        ):
            row = providers.get(
                provider_id
            )

        if not isinstance(
            row,
            dict,
        ):
            return (
                "",
                {},
            )

        try:
            until = float(
                row.get(
                    "next_eligible_epoch"
                )
                or 0.0
            )
        except Exception:
            until = 0.0

        remaining = (
            until
            - time.time()
        )

        if remaining <= 0:
            return (
                "",
                row,
            )

        failure_class = str(
            row.get(
                "failure_class"
            )
            or "UNKNOWN"
        )

        reason = (
            "adaptive_failure_cooldown:"
            + failure_class
            + ":"
            + str(
                round(
                    remaining,
                    1,
                )
            )
            + "s"
        )

        return (
            reason,
            row,
        )

    def _provider_cooldown_reason(
        self,
        provider: Provider,
        *,
        prompt_chars: int = 0,
    ) -> str:
        adaptive_reason, adaptive = (
            self._a1525_recovery_cooldown(
                provider,
                prompt_chars=prompt_chars,
            )
        )

        if adaptive_reason:
            return adaptive_reason

        # Compatibility release:
        #
        # Before A15.25 every local failure inherited the same 600 second
        # cooldown and there was no failure-class metadata.  Do not keep
        # those legacy local rows blocked after this upgrade.
        if self._a1525_is_local_provider(
            provider
        ):
            return ""

        # External/remote providers retain legacy policy unless they later
        # receive their own explicit recovery metadata.
        stats = (
            self.store.provider_stats().get(
                provider.provider_id
            )
            or {}
        )

        if not str(
            stats.get(
                "last_error_hash"
            )
            or ""
        ):
            return ""

        raw = str(
            stats.get(
                "last_used_at"
            )
            or ""
        ).strip()

        if not raw:
            return ""

        try:
            used = datetime.fromisoformat(
                raw.replace(
                    "Z",
                    "+00:00",
                )
            )

            if used.tzinfo is None:
                used = used.replace(
                    tzinfo=timezone.utc
                )

            age = (
                time.time()
                - used.timestamp()
            )

        except Exception:
            return ""

        cooldown = policy_dynamic_value(
            'dyn_cdb02ec1fc6bbc1fbd0e390b',
            max(
                0.0,
                float(
                    self.settings.get(
                        "provider_failure_cooldown_seconds"
                    )
                    or 0.0
                ),
            ),
        )

        if age < cooldown:
            return (
                "recent_failure_cooldown:"
                + str(
                    round(
                        max(
                            0.0,
                            cooldown - age,
                        ),
                        1,
                    )
                )
                + "s"
            )

        return ""

    def _remote_model(self, provider: Provider) -> str:
        base = str(provider.base_url or "").rstrip("/")
        if not base:
            return ""
        if provider.kind == 'local_openai' and not (
            base.startswith("http://127.0.0.1:") or base.startswith("http://localhost:") or base.startswith("http://[::1]:")
        ):
            return ""
        legacy = self._legacy_provider_evidence().get(provider.provider_id) or {}
        legacy_model = str(legacy.get("last_model") or "").strip()
        if legacy_model:
            provider.model = policy_dynamic_value('dyn_a9e0940efd9f68b33d5e1ae4', legacy_model)
            return legacy_model
        now = time.time()
        cached = self._remote_models_cache.get(provider.provider_id)
        if cached and now - cached[0] < 300.0:
            models = list(cached[1])
        else:
            headers = {"Accept": "application/json"}
            key = os.getenv(provider.key_env, "").strip() if provider.key_env else ""
            if key:
                headers["Authorization"] = "Bearer " + key
            try:
                req = urllib.request.Request(base + "/models", headers=headers, method="GET")
                with _open_http_url(req, timeout=5.0) as response:
                    payload = json.loads(response.read().decode("utf-8", "replace"))
                models = []
                for item in payload.get("data") or payload.get("models") or []:
                    if isinstance(item, dict):
                        model_id = str(item.get("id") or item.get("name") or "").strip()
                    else:
                        model_id = str(item or "").strip()
                    if model_id:
                        models.append(model_id)
                self._remote_models_cache[provider.provider_id] = (now, models[:1000])
            except Exception:
                self._remote_models_cache[provider.provider_id] = (now, [])
                models = []
        if not models:
            return ""
        pid = provider.provider_id
        preferences: list[str] = []
        if pid == "openrouter":
            preferences = [m for m in models if m.casefold().endswith(":free")]
        elif pid == "groq":
            preferences = [m for m in models if "gpt-oss-120b" in m.casefold()]
        elif pid == "nvidia_nim":
            preferences = [m for m in models if "nemotron" in m.casefold()]
        elif pid == "cerebras":
            preferences = [m for m in models if "gpt-oss" in m.casefold()]
        elif pid == "together":
            preferences = [m for m in models if "qwen" in m.casefold() or "llama" in m.casefold()]
        elif pid == "omniroute_local":
            # Free-first (project policy): reliably-free open-source families
            # first and the normally-paid flagship last; within each family
            # prefer an explicit ":free" route so the aggregator never reaches
            # for a paid variant when a free one exists. Paid spend is already
            # blocked by the cost gate -- this keeps the quality path free too.
            order = ("gpt-oss-120b", "qwen3-32b", "qwen3", "deepseek", "llama", "gemini-2.5-flash")
            for needle in order:
                matches = [m for m in models if needle in m.casefold()]
                if matches:
                    free_matches = [m for m in matches if m.casefold().endswith(":free")]
                    preferences = free_matches or matches
                    break
        selected = (preferences or models)[0]
        provider.model = policy_dynamic_value('dyn_7179dc74bf4422e874de2216', selected)
        return selected

    def available(self, role: str = "general") -> list[Provider]:
        role = str(role or "general").casefold()
        rows: list[Provider] = []
        for provider in self.providers:
            if not provider.enabled:
                continue
            if not provider.model and provider.kind in {"openai_compatible", "local_openai"} and provider.has_credentials:
                self._remote_model(provider)
            if not provider.model:
                continue
            if provider.roles and role not in {x.casefold() for x in provider.roles} and "general" not in {x.casefold() for x in provider.roles}:
                continue
            if provider.paid and not bool(self.settings.get("allow_paid_external", False)):
                continue
            if provider.kind == 'ollama':
                if not bool(self.settings.get("allow_local", True)):
                    continue
                models = self._ollama_models(provider.base_url)
                if not models or provider.model not in policy_dynamic_value('dyn_106c2af465c0a37155d6937c', models):
                    continue
            elif provider.kind == 'hermes_local':
                if not bool(self.settings.get("allow_local", True)):
                    continue
                ready, _ = self._hermes_ready(provider)
                if not ready:
                    continue
            elif provider.kind == 'local_openai':
                if not bool(self.settings.get("allow_local", True)):
                    continue
                if not self._remote_model(provider):
                    continue
            else:
                if not provider.has_credentials:
                    continue
                if provider.paid:
                    if not bool(self.settings.get("allow_paid_external", False)):
                        continue
                elif not bool(self.settings.get("allow_free_external", True)):
                    continue
            rows.append(provider)
        return rows

    def estimate_cost(self, provider: Provider, prompt_chars: int, output_tokens: int | None = None) -> float:
        if not provider.paid:
            return 0.0
        in_tokens = max(1, math.ceil(max(0, int(prompt_chars)) / 4))
        out_tokens = int(output_tokens or self.settings.get("max_output_tokens") or 900)
        if provider.input_per_million_usd > 0 or provider.output_per_million_usd > 0:
            return (in_tokens / 1_000_000.0) * provider.input_per_million_usd + (out_tokens / 1_000_000.0) * provider.output_per_million_usd
        if bool(self.settings.get("allow_unknown_pricing", False)):
            return float(self.settings.get("unknown_price_reservation_usd") or 0.25)
        return float("inf")

    def budget_allows(self, work_id: str, provider: Provider, estimated_cost: float) -> tuple[bool, str]:
        if not provider.paid:
            return True, "free_or_local"
        if not bool(self.settings.get("automatic_paid", False)):
            return False, "automatic_paid_disabled"
        if estimated_cost > float(self.settings.get("max_cost_per_task_usd") or 0.0):
            return False, "task_budget"
        if self.store.spend_since(3600.0) + estimated_cost > float(self.settings.get("max_cost_per_hour_usd") or 0.0):
            return False, "hour_budget"
        if self.store.spend_since(86400.0) + estimated_cost > float(self.settings.get("max_cost_per_day_usd") or 0.0):
            return False, "day_budget"
        item = self.store.get(work_id)
        if item and item.get("error_hash"):
            stats = self.store.provider_stats().get(provider.provider_id) or {}
            if str(stats.get("last_error_hash") or "") == str(item.get("error_hash") or ""):
                failures = int(stats.get("failures") or 0)
                if failures >= int(self.settings.get("max_identical_paid_retry") or 2):
                    return False, "identical_paid_retry_limit"
        return True, "ok"

    def score(self, provider: Provider, *, role: str, prompt_chars: int, task_priority: float = 50.0) -> tuple[float, float]:
        stats = self.store.provider_stats().get(provider.provider_id) or {}
        calls = int(stats.get("calls") or 0)
        successes = int(stats.get("successes") or 0)
        if calls:
            success_rate = (successes + 2.0 * provider.quality_prior) / (calls + 2.0)
            latency = float(stats.get("total_latency_ms") or 0.0) / max(1, calls)
        else:
            legacy = self._legacy_provider_evidence().get(provider.provider_id) or {}
            legacy_successes = int(legacy.get("successes") or 0)
            legacy_failures = int(legacy.get("failures") or 0)
            legacy_calls = legacy_successes + legacy_failures
            success_rate = (legacy_successes + 2.0 * provider.quality_prior) / (legacy_calls + 2.0) if legacy_calls else provider.quality_prior
            legacy_latency = float(legacy.get("last_latency_ms") or 0.0)
            latency = legacy_latency if legacy_latency > 0 else provider.latency_prior_ms
        cost = self.estimate_cost(provider, prompt_chars)
        if math.isinf(cost):
            return -1e9, cost
        speed = 1.0 / (1.0 + latency / 30000.0)
        cost_factor = 1.0 / (1.0 + cost * 2.0)
        priority_boost = 1.0 + min(1.5, max(0.0, task_priority) / 100.0)
        if provider.paid and bool(self.settings.get("existing_paid_capacity_first", True)):
            priority_boost *= 1.08
        if provider.kind in {"ollama", "hermes_local", "local_openai"} and bool(self.settings.get("local_first_when_efficient", True)):
            priority_boost *= 1.03
        return success_rate * 0.55 + speed * 0.30 + cost_factor * 0.15 * priority_boost, cost

    def choose(self, work_id: str, *, role: str, prompt_chars: int, task_priority: float = 50.0) -> tuple[Provider | None, dict[str, Any]]:
        ranked: list[tuple[float, Provider, float, str]] = []
        for provider in self.available(role):
            cooldown_reason = policy_dynamic_value('dyn_4c5ede9b2946afe84cb562bd', self._provider_cooldown_reason(
                provider,
                prompt_chars=prompt_chars,
            ))
            if cooldown_reason:
                continue
            score, estimated = self.score(provider, role=role, prompt_chars=prompt_chars, task_priority=task_priority)
            allowed, reason = self.budget_allows(work_id, provider, estimated)
            if allowed:
                ranked.append((score, provider, estimated, reason))
        ranked.sort(key=lambda row: row[0], reverse=True)
        if not ranked:
            return None, {"reason": "no_available_provider", "role": role}
        score, provider, estimated, reason = ranked[0]
        return provider, {
            "provider_id": provider.provider_id,
            "model": provider.model,
            "score": round(score, 6),
            "estimated_cost_usd": round(estimated, 6),
            "paid": provider.paid,
            "reason": reason,
            "candidates": [
                {"provider_id": p.provider_id, "score": round(s, 6), "estimated_cost_usd": round(c, 6), "paid": p.paid}
                for s, p, c, _ in ranked[:8]
            ],
        }

    def ask_json(
        self,
        work_id: str,
        *,
        system: str,
        user: str,
        role: str = "reasoning",
        task_priority: float = 50.0,
        temperature: float = 0.7,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        prompt_chars = len(system) + len(user)
        tried: list[dict[str, Any]] = []
        candidates = self.available(role)

        scored: list[
            tuple[
                float,
                Provider,
                float,
            ]
        ] = []

        recoverable_local_cooldown: list[
            tuple[
                float,
                Provider,
                float,
                str,
            ]
        ] = []

        recoverable_cooldown_classes = {
            "TIMEOUT",
            "TIMEOUT_NEAR_DEADLINE",
            "CONNECTION_TRANSIENT",
            "INVALID_JSON",
            "UNKNOWN",
        }

        for provider in candidates:

            cooldown_reason = policy_dynamic_value(
                'dyn_1acdda108bbb313b1ee6300f',
                self._provider_cooldown_reason(
                    provider,
                    prompt_chars=prompt_chars,
                ),
            )

            score, estimated = self.score(
                provider,
                role=role,
                prompt_chars=prompt_chars,
                task_priority=task_priority,
            )

            allowed, reason = self.budget_allows(
                work_id,
                provider,
                estimated,
            )

            if cooldown_reason:

                tried.append({
                    "provider_id":
                        provider.provider_id,

                    "skipped":
                        cooldown_reason,
                })

                cooldown_text = str(
                    cooldown_reason
                    or ""
                )

                recoverable_class = ""

                if cooldown_text.startswith(
                    "adaptive_failure_cooldown:"
                ):

                    parts = cooldown_text.split(
                        ":",
                        2,
                    )

                    if len(parts) >= 2:
                        recoverable_class = str(
                            parts[1]
                            or ""
                        ).upper()

                if (
                    allowed
                    and self._a1525_is_local_provider(
                        provider
                    )
                    and recoverable_class
                    in recoverable_cooldown_classes
                ):

                    recoverable_local_cooldown.append(
                        (
                            score,
                            provider,
                            estimated,
                            cooldown_text,
                        )
                    )

                continue

            if allowed:

                scored.append(
                    (
                        score,
                        provider,
                        estimated,
                    )
                )

            else:

                tried.append({
                    "provider_id":
                        provider.provider_id,

                    "skipped":
                        reason,

                    "estimated_cost_usd":
                        estimated,
                })

        scored.sort(
            key=lambda x:
                x[0],
            reverse=True,
        )

        # A1.13.13A.10.9.15.30.8.2.31.2.2.8
        #
        # Recoverable Cooldown Rescue
        #
        # Cooldown remains authoritative during normal operation.
        # However, if cooldown filtering removed every otherwise
        # eligible local provider, allow exactly ONE bounded rescue.
        #
        # This does not clear, shorten, or rewrite cooldown state.
        # It merely permits one transaction-local exception.
        #
        # For role=code, prefer the role-native ollama_code provider.
        # The rescue remains bounded by the existing transaction
        # wall-clock budget and failover-reserve physics below.

        if (
            not scored
            and recoverable_local_cooldown
        ):

            rescue_ranked = []

            for (
                rescue_score,
                rescue_provider,
                rescue_estimated,
                rescue_cooldown_reason,
            ) in recoverable_local_cooldown:

                role_native_rank = 1

                if (
                    str(
                        role
                        or ""
                    ).casefold()
                    == "code"
                    and str(
                        rescue_provider.provider_id
                        or ""
                    )
                    == "ollama_code"
                ):
                    role_native_rank = 0

                try:

                    (
                        predicted_timeout,
                        predicted_workload,
                    ) = self._a1526_local_timeout_seconds(
                        rescue_provider,
                        prompt_chars=prompt_chars,
                        output_tokens=int(
                            self.settings.get(
                                "max_output_tokens"
                            )
                            or 900
                        ),
                    )

                except Exception:

                    predicted_timeout = float(
                        self.settings.get(
                            "request_timeout_seconds"
                        )
                        or 180.0
                    )

                    predicted_workload = {}

                rescue_ranked.append(
                    (
                        role_native_rank,
                        float(
                            predicted_timeout
                            or 0.0
                        ),
                        -float(
                            rescue_score
                            or 0.0
                        ),
                        rescue_provider,
                        rescue_score,
                        rescue_estimated,
                        rescue_cooldown_reason,
                        predicted_workload,
                    )
                )

            rescue_ranked.sort(
                key=lambda row: (
                    row[0],
                    row[1],
                    row[2],
                )
            )

            (
                _native_rank,
                predicted_timeout,
                _negative_score,
                rescue_provider,
                rescue_score,
                rescue_estimated,
                rescue_cooldown_reason,
                rescue_workload,
            ) = rescue_ranked[0]

            scored = [
                (
                    rescue_score,
                    rescue_provider,
                    rescue_estimated,
                )
            ]

            tried.append({
                "provider_id":
                    rescue_provider.provider_id,

                "status":
                    "RECOVERABLE_COOLDOWN_RESCUE_SELECTED",

                "role":
                    str(
                        role
                        or ""
                    ),

                "cooldown_preserved":
                    True,

                "cooldown_reason":
                    rescue_cooldown_reason,

                "exactly_one_rescue_provider":
                    True,

                "predicted_timeout_seconds":
                    round(
                        float(
                            predicted_timeout
                            or 0.0
                        ),
                        3,
                    ),

                "predicted_workload":
                    rescue_workload,

                "automatic_paid":
                    False,

                "rescue_scope":
                    "transaction_only",
            })

        if not scored:

            return {}, {
                "status":
                    "NO_PROVIDER",

                "tried":
                    tried,
            }

        # A1.13.13A.10.9.15.30.8.2.31.2.2.4
        #
        # One ask_json call owns one bounded wall-clock budget across
        # every provider and every failover. Provider-specific timeout
        # physics remains authoritative inside that remaining budget.
        total_budget_seconds = max(
            0.0,
            float(
                self.settings.get(
                    "total_wall_clock_budget_seconds"
                )
                or 0.0
            ),
        )

        total_deadline = (
            time.perf_counter()
            + total_budget_seconds
            if total_budget_seconds > 0.0
            else None
        )

        # A1.13.13A.10.9.15.30.8.2.31.2.2.4.2
        #
        # Preserve the normal 1-second residual guard for real
        # multi-second workloads, while allowing deterministic
        # sub-second fixtures and very small bounded transactions.
        #
        # Examples:
        #   75.00 s -> 1.00 s guard
        #   50.00 s -> 1.00 s guard
        #    0.22 s -> 0.01 s guard
        total_budget_guard_seconds = (
            min(
                1.0,
                max(
                    0.01,
                    total_budget_seconds * 0.02,
                ),
            )
            if total_budget_seconds > 0.0
            else 1.0
        )

        # A1.13.13A.10.9.15.30.8.2.31.2.2.7
        #
        # Preserve useful temporal capacity for another provider.
        #
        # A single provider must not consume the complete transaction
        # merely because its physical workload timeout is larger.
        #
        # Large transactions reserve up to 15 seconds. Very small test
        # transactions keep a proportional reserve so deterministic
        # sub-second fixtures remain valid.
        total_failover_reserve_seconds = (
            min(
                15.0,
                max(
                    total_budget_guard_seconds,
                    total_budget_seconds * 0.20,
                ),
            )
            if total_budget_seconds > 0.0
            else 0.0
        )

        last_error = ""

        for provider_index, (
            score,
            provider,
            estimated,
        ) in enumerate(scored):

            if total_deadline is not None:

                remaining_seconds = (
                    total_deadline
                    - time.perf_counter()
                )

                if (
                    remaining_seconds
                    <= total_budget_guard_seconds
                ):

                    tried.append({
                        "provider_id": provider.provider_id,
                        "skipped": (
                            "total_wall_clock_budget_exhausted"
                        ),
                        "total_budget_seconds": (
                            total_budget_seconds
                        ),
                    })

                    break

            else:

                remaining_seconds = None

            # Recheck the budget immediately before dispatch: earlier
            # attempts in this transaction may have consumed it.
            allowed_now, budget_reason = self.budget_allows(work_id, provider, estimated)
            if not allowed_now:
                tried.append({"provider_id": provider.provider_id,
                              "skipped": f"budget_recheck:{budget_reason}"})
                continue

            started = time.perf_counter()

            try:
                timeout_override = None

                workload_meta: dict[str, Any] = {
                    "policy": "provider_default",
                    "prompt_chars": prompt_chars,
                }

                if self._a1525_is_local_provider(
                    provider
                ):
                    (
                        timeout_override,
                        workload_meta,
                    ) = self._a1526_local_timeout_seconds(
                        provider,
                        prompt_chars=prompt_chars,
                        output_tokens=int(
                            self.settings.get(
                                "max_output_tokens"
                            )
                            or 900
                        ),
                    )

                # A1.13.13A.10.9.15.30.8.2.31.2.2.4
                #
                # A provider cannot consume more time than remains in
                # this complete ask_json transaction.
                if total_deadline is not None:

                    remaining_seconds = max(
                        0.0,
                        total_deadline
                        - time.perf_counter(),
                    )

                    if (
                        remaining_seconds
                        <= total_budget_guard_seconds
                    ):
                        raise TimeoutError(
                            "ask_json_total_wall_clock_budget_exhausted"
                        )

                    provider_timeout = float(
                        timeout_override
                        if timeout_override is not None
                        else (
                            self.settings.get(
                                "request_timeout_seconds"
                            )
                            or 180.0
                        )
                    )

                    providers_remaining_after_this = max(
                        0,
                        len(scored)
                        - provider_index
                        - 1,
                    )

                    failover_reserve_seconds = (
                        total_failover_reserve_seconds
                        if providers_remaining_after_this > 0
                        else 0.0
                    )

                    usable_provider_seconds = max(
                        total_budget_guard_seconds,
                        remaining_seconds
                        - failover_reserve_seconds,
                    )

                    timeout_override = max(
                        total_budget_guard_seconds,
                        min(
                            provider_timeout,
                            usable_provider_seconds,
                        ),
                    )

                text, usage = self._call(
                    provider,
                    system=system,
                    user=user,
                    temperature=temperature,
                    timeout_override=timeout_override,
                )
                latency = (time.perf_counter() - started) * 1000.0
                parsed = _extract_json_object(text)
                success = bool(parsed)
                actual = self._actual_cost(provider, usage, estimated)
                if success:
                    self.store.provider_result(provider.provider_id, success=True, latency_ms=latency, cost_usd=actual)
                else:
                    last_error = "INVALID_JSON:" + str(provider.provider_id)
                    self.store.provider_result(provider.provider_id, success=False, latency_ms=latency, cost_usd=actual, error_hash=_hash_error(last_error))
                self.store.record_spend(work_id, provider.provider_id, estimated=estimated, actual=actual, paid=provider.paid)
                meta = {
                    "status": "PASS" if success else "INVALID_JSON",
                    "provider_id": provider.provider_id,
                    "model": provider.model,
                    "paid": provider.paid,
                    "estimated_cost_usd": round(estimated, 6),
                    "actual_cost_usd": round(actual, 6),
                    "latency_ms": round(latency, 2),
                    "score": round(score, 6),
                    "prompt_chars": prompt_chars,
                    "timeout_seconds": (
                        round(
                            float(
                                timeout_override
                                or 0.0
                            ),
                            2,
                        )
                        if timeout_override
                        is not None
                        else None
                    ),
                    "workload": workload_meta,
                    "raw_response_persisted": False,
                    "tried": tried,
                }
                if success:
                    self._a1525_record_success(
                        provider,
                        workload_bucket=(
                            self._a1530_workload_bucket(
                                prompt_chars
                            )
                        ),
                    )

                    if self._a1525_is_local_provider(
                        provider
                    ):
                        self._a1534_record_runtime_observation(
                            provider,
                            prompt_chars=prompt_chars,
                            latency_ms=latency,
                            success=True,
                            timeout_censored=False,
                        )

                    return (
                        parsed,
                        meta,
                    )

                invalid_hash = _hash_error(
                    "INVALID_JSON:"
                    + str(
                        provider.provider_id
                    )
                )

                recovery = (
                    self._a1525_record_failure(
                        provider,
                        failure_class=(
                            "INVALID_JSON"
                        ),
                        error_hash=invalid_hash,
                        latency_ms=latency,
                        workload_bucket=(
                            self._a1530_workload_bucket(
                                prompt_chars
                            )
                        ),
                    )
                )

                meta.update({
                    "failure_class": (
                        recovery.get(
                            "failure_class"
                        )
                    ),
                    "cooldown_seconds": (
                        recovery.get(
                            "cooldown_seconds"
                        )
                    ),
                    "consecutive_failures": (
                        recovery.get(
                            "consecutive_failures"
                        )
                    ),
                    "recovery_action": (
                        recovery.get(
                            "recovery_action"
                        )
                    ),
                })

                tried.append(
                    meta
                )
            except Exception as exc:
                latency = (time.perf_counter() - started) * 1000.0
                last_error = f"{type(exc).__name__}: {exc}"
                err_hash = _hash_error(
                    last_error
                )

                self.store.provider_result(
                    provider.provider_id,
                    success=False,
                    latency_ms=latency,
                    cost_usd=0.0,
                    error_hash=err_hash,
                )
                if provider.paid:
                    # A failed/timed-out paid attempt may still have been
                    # billed. Keep the estimate in the ledger, marked as
                    # unknown actual, so budgets count it instead of zero.
                    self.store.record_spend(
                        work_id, provider.provider_id, estimated=estimated,
                        actual=0.0, paid=True, cost_status="unknown_estimated",
                    )

                failure_class = (
                    self._a1525_failure_class(
                        exc
                    )
                )

                workload_bucket = (
                    self._a1530_workload_bucket(
                        prompt_chars
                    )
                )

                if (
                    failure_class
                    == "TIMEOUT"
                    and self._a1525_is_local_provider(
                        provider
                    )
                    and timeout_override
                    is not None
                    and self._a1530_near_deadline(
                        latency_ms=latency,
                        timeout_seconds=float(
                            timeout_override
                        ),
                    )
                ):
                    failure_class = (
                        "TIMEOUT_NEAR_DEADLINE"
                    )

                near_deadline_retry_used = False
                near_deadline_retry_timeout = None
                near_deadline_retry_latency = None
                near_deadline_retry_status = None

                if (
                    failure_class
                    == "TIMEOUT_NEAR_DEADLINE"
                    and self._a1525_is_local_provider(
                        provider
                    )
                    and timeout_override
                    is not None
                ):
                    near_deadline_retry_used = True

                    near_deadline_retry_timeout = (
                        self._a1530_extended_deadline(
                            current_timeout=float(
                                timeout_override
                            ),
                            observed_latency_ms=latency,
                        )
                    )

                    # The adaptive retry is still allowed, but it cannot
                    # create a new independent wall-clock budget.
                    if total_deadline is not None:

                        retry_remaining_seconds = max(
                            0.0,
                            total_deadline
                            - time.perf_counter(),
                        )

                        # A15.33:
                        #
                        # A retry is useful only when the remaining
                        # transaction can provide enough wall-clock
                        # capacity to plausibly outperform the attempt
                        # that just timed out.
                        #
                        # Previously the minimum was only 1 second,
                        # allowing e.g. an 11.97 s retry after a
                        # 63.01 s local timeout.
                        expected_retry_runtime_seconds = max(
                            0.0,
                            float(
                                (
                                    workload_meta
                                    if isinstance(
                                        workload_meta,
                                        dict,
                                    )
                                    else {}
                                ).get(
                                    "expected_runtime_seconds"
                                )
                                or 0.0
                            ),
                        )

                        minimum_useful_retry_seconds = max(
                            1.0,
                            total_budget_guard_seconds,
                            expected_retry_runtime_seconds,
                            float(
                                timeout_override
                                or 0.0
                            ),
                        )

                        # Preserve failover capacity only when a real
                        # provider remains after this provider.
                        #
                        # A transaction containing only one rescue
                        # provider has nobody to fail over to, so
                        # reserving 15 seconds for a nonexistent next
                        # provider only destroys usable capacity.
                        retry_providers_remaining = max(
                            0,
                            len(scored)
                            - provider_index
                            - 1,
                        )

                        retry_failover_reserve_seconds = (
                            total_failover_reserve_seconds
                            if retry_providers_remaining > 0
                            else 0.0
                        )

                        retry_budget_after_failover_reserve = max(
                            0.0,
                            retry_remaining_seconds
                            - retry_failover_reserve_seconds,
                        )

                        if (
                            retry_budget_after_failover_reserve
                            < minimum_useful_retry_seconds
                        ):

                            # A1.13.13A.10.9.15.30.8.2.31.2.2.7
                            #
                            # A 10 ms retry cannot plausibly recover a local
                            # model timeout. Preserve the remaining transaction
                            # budget for the next provider instead.
                            near_deadline_retry_used = False
                            near_deadline_retry_status = (
                                "SKIPPED_FAILOVER_RESERVE"
                            )

                            near_deadline_retry_timeout = None

                        else:

                            near_deadline_retry_timeout = max(
                                minimum_useful_retry_seconds,
                                min(
                                    float(
                                        near_deadline_retry_timeout
                                    ),
                                    retry_budget_after_failover_reserve,
                                ),
                            )

                    retry_started = None

                    if near_deadline_retry_used:

                        retry_started = (
                            time.perf_counter()
                        )

                    try:

                        if near_deadline_retry_used:

                            retry_text, retry_usage = (
                                self._call(
                                    provider,
                                    system=system,
                                    user=user,
                                    temperature=temperature,
                                    timeout_override=(
                                        near_deadline_retry_timeout
                                    ),
                                )
                            )

                        else:

                            retry_text = ""
                            retry_usage = {}

                        if not near_deadline_retry_used:

                            near_deadline_retry_latency = 0.0
                            retry_parsed = {}
                            retry_success = False
                            retry_actual = 0.0

                        else:

                            near_deadline_retry_latency = (
                                (
                                    time.perf_counter()
                                    - retry_started
                                )
                                * 1000.0
                            )

                            retry_parsed = (
                                _extract_json_object(
                                    retry_text
                                )
                            )

                            retry_success = bool(
                                retry_parsed
                            )

                            retry_actual = (
                                self._actual_cost(
                                    provider,
                                    retry_usage,
                                    estimated,
                                )
                            )

                            self.store.provider_result(
                                provider.provider_id,
                                success=retry_success,
                                latency_ms=(
                                    near_deadline_retry_latency
                                ),
                                cost_usd=retry_actual,
                            )

                            self.store.record_spend(
                                work_id,
                                provider.provider_id,
                                estimated=estimated,
                                actual=retry_actual,
                                paid=provider.paid,
                            )

                        if retry_success:
                            near_deadline_retry_status = (
                                "PASS"
                            )

                            self._a1525_record_success(
                                provider,
                                workload_bucket=(
                                    workload_bucket
                                ),
                            )

                            if self._a1525_is_local_provider(
                                provider
                            ):
                                self._a1534_record_runtime_observation(
                                    provider,
                                    prompt_chars=prompt_chars,
                                    latency_ms=(
                                        near_deadline_retry_latency
                                    ),
                                    success=True,
                                    timeout_censored=False,
                                )

                            return (
                                retry_parsed,
                                {
                                    "status": "PASS",
                                    "provider_id": (
                                        provider.provider_id
                                    ),
                                    "model": provider.model,
                                    "paid": provider.paid,
                                    "estimated_cost_usd": round(
                                        estimated,
                                        6,
                                    ),
                                    "actual_cost_usd": round(
                                        retry_actual,
                                        6,
                                    ),
                                    "latency_ms": round(
                                        near_deadline_retry_latency,
                                        2,
                                    ),
                                    "score": round(
                                        score,
                                        6,
                                    ),
                                    "prompt_chars": prompt_chars,
                                    "timeout_seconds": round(
                                        float(
                                            near_deadline_retry_timeout
                                        ),
                                        2,
                                    ),
                                    "workload": workload_meta,
                                    "near_deadline_retry": {
                                        "used": True,
                                        "first_timeout_seconds": round(
                                            float(
                                                timeout_override
                                            ),
                                            2,
                                        ),
                                        "first_latency_ms": round(
                                            latency,
                                            2,
                                        ),
                                        "retry_timeout_seconds": round(
                                            float(
                                                near_deadline_retry_timeout
                                            ),
                                            2,
                                        ),
                                        "retry_latency_ms": round(
                                            near_deadline_retry_latency,
                                            2,
                                        ),
                                        "status": "PASS",
                                        "same_provider": True,
                                        "retry_count": 1,
                                        "bounded": True,
                                    },
                                    "raw_response_persisted": False,
                                    "tried": tried,
                                },
                            )

                        if near_deadline_retry_used:

                            near_deadline_retry_status = (
                                "INVALID_JSON"
                            )

                            failure_class = (
                                "INVALID_JSON"
                            )

                            latency = (
                                near_deadline_retry_latency
                            )

                            err_hash = _hash_error(
                                "INVALID_JSON_NEAR_DEADLINE_RETRY:"
                                + str(
                                    provider.provider_id
                                )
                            )

                    except Exception as retry_exc:
                        near_deadline_retry_latency = (
                            (
                                time.perf_counter()
                                - retry_started
                            )
                            * 1000.0
                            if retry_started is not None
                            else 0.0
                        )

                        if near_deadline_retry_used:
                            near_deadline_retry_status = (
                                "FAILED"
                            )

                        last_error = (
                            f"{type(retry_exc).__name__}: "
                            f"{retry_exc}"
                        )

                        err_hash = _hash_error(
                            last_error
                        )

                        retry_failure_class = (
                            self._a1525_failure_class(
                                retry_exc
                            )
                        )

                        if (
                            retry_failure_class
                            == "TIMEOUT"
                        ):
                            failure_class = (
                                "TIMEOUT_NEAR_DEADLINE"
                            )
                        else:
                            failure_class = (
                                retry_failure_class
                            )

                        latency = (
                            near_deadline_retry_latency
                        )

                recovery = (
                    self._a1525_record_failure(
                        provider,
                        failure_class=(
                            failure_class
                        ),
                        error_hash=err_hash,
                        latency_ms=latency,
                        workload_bucket=(
                            workload_bucket
                        ),
                    )
                )

                if (
                    self._a1525_is_local_provider(
                        provider
                    )
                    and failure_class
                    in {
                        "TIMEOUT",
                        "TIMEOUT_NEAR_DEADLINE",
                    }
                ):
                    self._a1534_record_runtime_observation(
                        provider,
                        prompt_chars=prompt_chars,
                        latency_ms=latency,
                        success=False,
                        timeout_censored=True,
                    )

                tried.append({
                    "provider_id": (
                        provider.provider_id
                    ),
                    "model": provider.model,
                    "paid": provider.paid,
                    "error_hash": err_hash,
                    "latency_ms": round(
                        latency,
                        2,
                    ),
                    "prompt_chars": prompt_chars,
                    "timeout_seconds": (
                        round(
                            float(
                                timeout_override
                                or 0.0
                            ),
                            2,
                        )
                        if timeout_override
                        is not None
                        else None
                    ),
                    "workload": workload_meta,
                    "failure_class": (
                        recovery.get(
                            "failure_class"
                        )
                    ),
                    "cooldown_seconds": (
                        recovery.get(
                            "cooldown_seconds"
                        )
                    ),
                    "consecutive_failures": (
                        recovery.get(
                            "consecutive_failures"
                        )
                    ),
                    "recovery_action": (
                        recovery.get(
                            "recovery_action"
                        )
                    ),
                    "next_eligible_epoch": (
                        recovery.get(
                            "next_eligible_epoch"
                        )
                    ),
                    "workload_bucket": (
                        workload_bucket
                    ),
                    "recovery_key": (
                        recovery.get(
                            "recovery_key"
                        )
                    ),
                    "near_deadline_retry": {
                        "used": (
                            near_deadline_retry_used
                        ),
                        "retry_timeout_seconds": (
                            round(
                                float(
                                    near_deadline_retry_timeout
                                ),
                                2,
                            )
                            if near_deadline_retry_timeout
                            is not None
                            else None
                        ),
                        "retry_latency_ms": (
                            round(
                                float(
                                    near_deadline_retry_latency
                                ),
                                2,
                            )
                            if near_deadline_retry_latency
                            is not None
                            else None
                        ),
                        "status": (
                            near_deadline_retry_status
                        ),
                        "same_provider": (
                            near_deadline_retry_used
                        ),
                        "retry_count": (
                            1
                            if near_deadline_retry_used
                            else 0
                        ),
                    },
                    "raw_response_persisted": False,
                })
        return {}, {"status": "FAILED", "error_hash": _hash_error(last_error), "tried": tried}

    def ask_json_council(
        self,
        work_id: str,
        *,
        system: str,
        user: str,
        role: str = "reasoning",
        task_priority: float = 50.0,
        temperature: float = 0.7,
        max_members: int | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Ask a progressive bounded council without overloading local hardware.

        Stage 1 prefers Hermes plus one fast remote member. If those agree with
        enough weighted confidence, the third model is not invoked. When no
        remote member exists, additional local models are queried sequentially
        so two heavyweight local models do not contend for the same CPU/RAM.
        """
        if not bool(self.settings.get("cognitive_council_enabled", True)):
            return self.ask_json(
                work_id, system=system, user=user, role=role,
                task_priority=task_priority, temperature=temperature,
            )
        prompt_chars = len(system) + len(user)
        limit = policy_dynamic_value('dyn_87fda9e21fa3b0e2d6fc1a06', max(1, min(4, int(max_members or self.settings.get("cognitive_council_max_members") or 3))))
        ranked: list[tuple[float, Provider, float]] = []
        skipped: list[dict[str, Any]] = []
        for provider in self.available(role):
            cooldown_reason = policy_dynamic_value('dyn_d156ca937736f05b7050ae8b', self._provider_cooldown_reason(
                provider,
                prompt_chars=prompt_chars,
            ))
            if cooldown_reason:
                skipped.append({"provider_id": provider.provider_id, "skipped": cooldown_reason})
                continue
            score, estimated = self.score(provider, role=role, prompt_chars=prompt_chars, task_priority=task_priority)
            allowed, reason = self.budget_allows(work_id, provider, estimated)
            if allowed:
                ranked.append((score, provider, estimated))
            else:
                skipped.append({
                    "provider_id": provider.provider_id, "skipped": reason,
                    "estimated_cost_usd": estimated,
                })
        ranked.sort(key=lambda row: row[0], reverse=True)
        if not ranked:
            return {}, {"status": "NO_PROVIDER", "council": True, "tried": skipped}

        selected: list[tuple[float, Provider, float]] = []
        force_roles = {str(x).casefold() for x in (self.settings.get("cognitive_council_force_hermes_roles") or [])}
        force_hermes = bool(self.settings.get("cognitive_council_force_hermes", False)) or str(role or "").casefold() in force_roles
        if force_hermes:
            hermes = next((row for row in ranked if row[1].kind == "hermes_local"), None)
            if hermes is not None:
                selected.append(hermes)
        used_ids = {row[1].provider_id for row in selected}
        for row in ranked:
            if row[1].provider_id in policy_dynamic_value('dyn_288f9f432fe12f542e746a20', used_ids):
                continue
            selected.append(row)
            used_ids.add(row[1].provider_id)
            if len(selected) >= limit:
                break

        remote_timeout = policy_dynamic_value('dyn_6f2e493f3622e44ef2aba2af', max(8.0, float(self.settings.get("council_remote_timeout_seconds") or 35.0)))
        local_timeout = policy_dynamic_value('dyn_d3dc3bf0b64b87baa90a8eb4', max(15.0, float(self.settings.get("council_local_timeout_seconds") or 75.0)))
        council_tokens = max(128, int(self.settings.get("council_max_output_tokens") or 520))
        early_ratio = max(0.5, min(0.95, float(self.settings.get("cognitive_council_early_consensus_ratio") or 0.70)))
        council_started = time.perf_counter()
        council_budget = policy_dynamic_value('dyn_ff4ceae7be1124fa2b7a9c95', max(10.0, float(self.settings.get("council_total_budget_seconds") or 40.0)))
        council_deadline = council_started + council_budget

        def one(row: tuple[float, Provider, float]) -> tuple[dict[str, Any], dict[str, Any]]:
            score, provider, estimated = row
            started = time.perf_counter()
            timeout_seconds = policy_dynamic_value('dyn_027bd99bfd50ddf5ed2aa591', local_timeout if provider.kind in {"ollama", "hermes_local"} else remote_timeout)
            remaining_seconds = max(0.0, council_deadline - time.perf_counter())
            if remaining_seconds <= 1.0:
                return {}, {
                    "status": "SKIPPED_BUDGET", "provider_id": provider.provider_id, "model": provider.model,
                    "paid": provider.paid, "score": round(score, 6), "timeout_seconds": 0.0,
                    "raw_response_persisted": False,
                }
            timeout_seconds = policy_dynamic_value('dyn_923b50e0aabb1aad6a4b38c9', max(1.0, min(timeout_seconds, remaining_seconds)))
            allowed_now, budget_reason = self.budget_allows(work_id, provider, estimated)
            if not allowed_now:
                return {}, {
                    "status": "SKIPPED_BUDGET", "provider_id": provider.provider_id,
                    "model": provider.model, "paid": provider.paid, "score": round(score, 6),
                    "skipped": f"budget_recheck:{budget_reason}",
                    "raw_response_persisted": False,
                }
            try:
                text, usage = self._call(
                    provider, system=system, user=user, temperature=temperature,
                    timeout_override=timeout_seconds, max_tokens_override=council_tokens,
                )
                latency = (time.perf_counter() - started) * 1000.0
                parsed = _extract_json_object(text)
                success = bool(parsed)
                actual = self._actual_cost(provider, usage, estimated)
                if success:
                    self.store.provider_result(provider.provider_id, success=True, latency_ms=latency, cost_usd=actual)
                else:
                    last_error = "INVALID_JSON:" + str(provider.provider_id)
                    self.store.provider_result(provider.provider_id, success=False, latency_ms=latency, cost_usd=actual, error_hash=_hash_error(last_error))
                self.store.record_spend(work_id, provider.provider_id, estimated=estimated, actual=actual, paid=provider.paid)
                return parsed, {
                    "status": "PASS" if success else "INVALID_JSON",
                    "provider_id": provider.provider_id, "model": provider.model, "paid": provider.paid,
                    "estimated_cost_usd": round(estimated, 6), "actual_cost_usd": round(actual, 6),
                    "latency_ms": round(latency, 2), "score": round(score, 6),
                    "timeout_seconds": timeout_seconds, "raw_response_persisted": False,
                }
            except Exception as exc:
                latency = (time.perf_counter() - started) * 1000.0
                err_hash = _hash_error(
                    f"{type(exc).__name__}: {exc}"
                )

                self.store.provider_result(
                    provider.provider_id,
                    success=False,
                    latency_ms=latency,
                    cost_usd=0.0,
                    error_hash=err_hash,
                )
                if provider.paid:
                    # A failed/timed-out paid attempt may still have been
                    # billed. Keep the estimate in the ledger, marked as
                    # unknown actual, so budgets count it instead of zero.
                    self.store.record_spend(
                        work_id, provider.provider_id, estimated=estimated,
                        actual=0.0, paid=True, cost_status="unknown_estimated",
                    )

                failure_class = (
                    self._a1525_failure_class(
                        exc
                    )
                )

                recovery = (
                    self._a1525_record_failure(
                        provider,
                        failure_class=(
                            failure_class
                        ),
                        error_hash=err_hash,
                        latency_ms=latency,
                    )
                )

                return {}, {
                    "status": "FAILED",
                    "provider_id": (
                        provider.provider_id
                    ),
                    "model": provider.model,
                    "paid": provider.paid,
                    "error_hash": err_hash,
                    "latency_ms": round(
                        latency,
                        2,
                    ),
                    "score": round(
                        score,
                        6,
                    ),
                    "timeout_seconds": (
                        timeout_seconds
                    ),
                    "failure_class": (
                        recovery.get(
                            "failure_class"
                        )
                    ),
                    "cooldown_seconds": (
                        recovery.get(
                            "cooldown_seconds"
                        )
                    ),
                    "consecutive_failures": (
                        recovery.get(
                            "consecutive_failures"
                        )
                    ),
                    "recovery_action": (
                        recovery.get(
                            "recovery_action"
                        )
                    ),
                    "raw_response_persisted": False,
                }

        def run_rows(rows: list[tuple[float, Provider, float]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
            if not rows:
                return []
            if len(rows) == 1:
                return [one(rows[0])]
            out: list[tuple[dict[str, Any], dict[str, Any]]] = []
            with ThreadPoolExecutor(max_workers=len(rows), thread_name_prefix="a113-council") as pool:
                futures = [pool.submit(one, row) for row in rows]
                for future in as_completed(futures):
                    out.append(future.result())
            return out

        def consensus_summary(rows: list[tuple[dict[str, Any], dict[str, Any]]]) -> tuple[str, float, int, dict[str, float]]:
            valid_rows = [(answer, meta) for answer, meta in rows if answer]
            weights: dict[str, float] = {}
            for answer, meta in valid_rows:
                action = str(answer.get("action_kind") or "inspect").casefold()
                try:
                    confidence = max(0.0, min(1.0, float(answer.get("confidence") or 0.5)))
                except Exception:
                    confidence = 0.5
                weight = max(0.05, float(meta.get("score") or 0.5)) * (0.5 + 0.5 * confidence)
                weights[action] = weights.get(action, 0.0) + weight
            if not weights:
                return "", 0.0, 0, {}
            winner = max(weights, key=weights.get)
            total = sum(weights.values()) or 1.0
            return winner, weights[winner] / total, len(valid_rows), weights

        # Stage 1: Hermes/local primary + one remote when possible. This keeps
        # local CPU pressure bounded while still getting independent evidence.
        stage1: list[tuple[float, Provider, float]] = []
        if selected:
            stage1.append(selected[0])
        remote = next((row for row in selected[1:] if row[1].kind not in {"ollama", "hermes_local", "local_openai"}), None)
        if remote is not None:
            stage1.append(remote)
        attempted = {row[1].provider_id for row in stage1}
        results = run_rows(stage1)
        min_valid = min(max(1, int(self.settings.get("cognitive_council_min_valid") or 2)), len(selected))
        winner, consensus, valid_count, _ = consensus_summary(results)
        tie_breaker_used = False

        remaining = [row for row in selected if row[1].provider_id not in policy_dynamic_value('dyn_a48e1818fd1f9a80eb59915b', attempted)]
        while remaining and time.perf_counter() < council_deadline - 1.0 and (valid_count < min_valid or consensus < early_ratio):
            row = remaining.pop(0)
            tie_breaker_used = True
            results.extend(run_rows([row]))
            winner, consensus, valid_count, _ = consensus_summary(results)
            if valid_count >= min_valid and consensus >= early_ratio:
                break

        valid = [(answer, meta) for answer, meta in results if answer]
        if not valid:
            return {}, {
                "status": "FAILED", "council": True, "progressive": True,
                "members": [meta for _, meta in results], "tried": skipped,
            }

        action_weights: dict[str, float] = {}
        for answer, meta in valid:
            action = str(answer.get("action_kind") or "inspect").casefold()
            try:
                confidence = max(0.0, min(1.0, float(answer.get("confidence") or 0.5)))
            except Exception:
                confidence = 0.5
            weight = max(0.05, float(meta.get("score") or 0.5)) * (0.5 + 0.5 * confidence)
            action_weights[action] = action_weights.get(action, 0.0) + weight
        winner = max(action_weights, key=action_weights.get)
        same = [(answer, meta) for answer, meta in valid if str(answer.get("action_kind") or "inspect").casefold() == winner]
        representative, _ = max(same, key=lambda pair: float(pair[1].get("score") or 0.0) + float(pair[0].get("confidence") or 0.0))
        merged = dict(representative)
        validations: list[str] = []
        seen: set[str] = set()
        ordered = same + [pair for pair in valid if pair not in same]
        for answer, _ in ordered:
            for raw in answer.get("validation") or []:
                text = str(raw or "").strip()
                key = text.casefold()
                if text and key not in seen:
                    seen.add(key)
                    validations.append(text)
        if validations:
            merged["validation"] = validations[:8]
        total_weight = sum(action_weights.values()) or 1.0
        consensus = action_weights.get(winner, 0.0) / total_weight
        council_meta = {
            "status": "PASS", "council": True, "progressive": True,
            "provider_id": "a113_cognitive_council", "model": "progressive-weighted-consensus",
            "paid": any(bool(meta.get("paid")) for _, meta in valid),
            "estimated_cost_usd": round(sum(float(meta.get("estimated_cost_usd") or 0.0) for _, meta in valid), 6),
            "actual_cost_usd": round(sum(float(meta.get("actual_cost_usd") or 0.0) for _, meta in valid), 6),
            "latency_ms": round(max(float(meta.get("latency_ms") or 0.0) for _, meta in results), 2),
            "consensus_action": winner, "consensus_ratio": round(consensus, 4),
            "valid_member_count": len(valid), "member_count": len(results),
            "selected_member_count": len(selected),
            "members": [meta for _, meta in results], "tried": skipped,
            "hermes_participated": any(meta.get("provider_id") == "hermes_agent_local" and meta.get("status") == "PASS" for _, meta in results),
            "tie_breaker_used": tie_breaker_used,
            "early_consensus": bool(len(valid) >= min_valid and consensus >= early_ratio and len(results) < len(selected)),
            "local_parallelism_cap": 1,
            "council_total_budget_seconds": council_budget,
            "legacy_provider_evidence_used": bool(self._legacy_provider_evidence()),
            "raw_response_persisted": False,
        }
        return merged, council_meta

    def _call(
        self, provider: Provider, *, system: str, user: str, temperature: float,
        timeout_override: float | None = None, max_tokens_override: int | None = None,
    ) -> tuple[str, dict[str, Any]]:
        timeout = policy_dynamic_value('dyn_b5b9df1550c9016b0f3c90bd', float(timeout_override if timeout_override is not None else (self.settings.get("request_timeout_seconds") or 180.0)))
        max_tokens = int(max_tokens_override if max_tokens_override is not None else (self.settings.get("max_output_tokens") or 900))
        if provider.kind == 'ollama':
            payload = {
                "model": provider.model,
                "stream": False,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "options": {"temperature": float(temperature), "num_predict": max_tokens},
            }
            req = urllib.request.Request(
                provider.base_url.rstrip("/") + "/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _open_http_url(req, timeout=timeout) as response:
                data = json.loads(response.read().decode("utf-8", "replace"))
            return str((data.get("message") or {}).get("content") or ""), {
                "prompt_tokens": 0,
                "completion_tokens": int(data.get("eval_count") or 0),
            }

        if provider.kind in {"openai_compatible", "hermes_local", "local_openai"}:
            key = os.getenv(provider.key_env, "").strip() if provider.key_env else ""
            if provider.kind == 'openai_compatible' and not key:
                raise RuntimeError(f"missing credential env {provider.key_env}")
            payload = {
                "model": provider.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": float(temperature),
                "max_tokens": max_tokens,
                "response_format": {"type": "json_object"},
            }
            headers = {"Content-Type": "application/json"}
            if key:
                headers["Authorization"] = f"Bearer {key}"
            headers.update(provider.extra_headers)
            req = urllib.request.Request(
                provider.base_url.rstrip("/") + "/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with _open_http_url(req, timeout=timeout) as response:
                    data = json.loads(response.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")[:1200]
                if int(exc.code) in {400, 422} and "response_format" in payload:
                    fallback_payload = policy_dynamic_value('dyn_8e1fbee6c296b73c7256ad56', dict(payload))
                    fallback_payload.pop("response_format", None)
                    retry = policy_dynamic_value('dyn_9db60b117f3d49ac701d6543', urllib.request.Request(
                        provider.base_url.rstrip("/") + "/chat/completions",
                        data=json.dumps(fallback_payload).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    ))
                    try:
                        with _open_http_url(retry, timeout=timeout) as response:
                            data = json.loads(response.read().decode("utf-8", "replace"))
                    except urllib.error.HTTPError as retry_exc:
                        retry_body = policy_dynamic_value('dyn_64255ec11c400120affcdb55', retry_exc.read().decode("utf-8", "replace")[:1200])
                        raise RuntimeError(f"HTTP {retry_exc.code}: {retry_body}") from retry_exc
                else:
                    raise RuntimeError(f"HTTP {exc.code}: {body}") from exc
            choices = data.get("choices") or []
            content = ''
            if choices:
                content = policy_dynamic_value('dyn_30c8b72265d21f009505ef33', str(((choices[0] or {}).get("message") or {}).get("content") or ""))
            return content, dict(data.get("usage") or {})

        raise RuntimeError(f"unsupported provider kind: {provider.kind}")

    def _actual_cost(self, provider: Provider, usage: dict[str, Any], estimated: float) -> float:
        if not provider.paid:
            return 0.0
        prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        if provider.input_per_million_usd > 0 or provider.output_per_million_usd > 0:
            return (prompt_tokens / 1_000_000.0) * provider.input_per_million_usd + (completion_tokens / 1_000_000.0) * provider.output_per_million_usd
        return float(estimated)


# BEGIN NOVELFINDER A1.13.14.3.2 COMPUTER USE BINDING
try:
    from novelfinder.services.computer_use_authority_a1131432 import (
        broker_capability as computer_use_broker_capability_a1131432,
        execute as computer_use_execute_a1131432,
        status as computer_use_status_a1131432,
        supervisor_capability as computer_use_supervisor_capability_a1131432,
    )
    COMPUTER_USE_A1131432_AVAILABLE = True
except Exception:
    COMPUTER_USE_A1131432_AVAILABLE = False

    def computer_use_status_a1131432():
        return {
            "version": "A1.13.14.3.2",
            "ready": False,
        }

    def computer_use_execute_a1131432(request):
        raise RuntimeError(
            "A1.13.14.3.2 Computer Use authority unavailable"
        )

    def computer_use_broker_capability_a1131432():
        return {
            "kind": "computer_use",
            "available": False,
        }

    def computer_use_supervisor_capability_a1131432():
        return {
            "capability": "computer_use",
            "ready": False,
        }
# END NOVELFINDER A1.13.14.3.2 COMPUTER USE BINDING


# BEGIN NOVELFINDER A1.13.14.3.5 LOCAL ACTION PLANNER
try:
    from novelfinder.services.computer_use_local_action_planner_a1131435 import (
        capability as computer_use_local_planner_capability_a1131435,
        plan_task as computer_use_plan_task_a1131435,
        select_model as computer_use_select_model_a1131435,
    )
    COMPUTER_USE_LOCAL_ACTION_PLANNER_A1131435_AVAILABLE = True
except Exception:
    COMPUTER_USE_LOCAL_ACTION_PLANNER_A1131435_AVAILABLE = False

    def computer_use_plan_task_a1131435(task, **kwargs):
        return {
            "version": "A1.13.14.3.5",
            "status": "UNAVAILABLE",
            "task": task,
            "automatic_paid": False,
            "plan": None,
        }

    def computer_use_local_planner_capability_a1131435():
        return {
            "capability": "local_action_planner",
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_select_model_a1131435(models=None):
        return None
# END NOVELFINDER A1.13.14.3.5 LOCAL ACTION PLANNER


# BEGIN NOVELFINDER A1.13.14.3.6 PLAN EXECUTION POLICY
try:
    from novelfinder.services.computer_use_plan_execution_policy_a1131436 import (
        authorize_plan as computer_use_authorize_plan_a1131436,
        capability as computer_use_execution_policy_capability_a1131436,
        classify_plan as computer_use_classify_plan_a1131436,
        plan_and_execute as computer_use_plan_and_execute_a1131436,
    )
    COMPUTER_USE_EXECUTION_POLICY_A1131436_AVAILABLE = True
except Exception:
    COMPUTER_USE_EXECUTION_POLICY_A1131436_AVAILABLE = False

    def computer_use_execution_policy_capability_a1131436():
        return {
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_classify_plan_a1131436(plan):
        return {
            "valid": False,
            "automatic_paid": False,
        }

    def computer_use_authorize_plan_a1131436(plan, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "automatic_paid": False,
        }

    def computer_use_plan_and_execute_a1131436(task, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "executed": False,
            "automatic_paid": False,
        }
# END NOVELFINDER A1.13.14.3.6 PLAN EXECUTION POLICY


# BEGIN NOVELFINDER A1.13.14.3.7 CLOSED LOOP AGENT
try:
    from novelfinder.services.computer_use_closed_loop_agent_a1131437 import (
        capability as computer_use_closed_loop_capability_a1131437,
        evaluate_goal as computer_use_evaluate_goal_a1131437,
        run_closed_loop as computer_use_run_closed_loop_a1131437,
    )
    COMPUTER_USE_CLOSED_LOOP_A1131437_AVAILABLE = True
except Exception:
    COMPUTER_USE_CLOSED_LOOP_A1131437_AVAILABLE = False

    def computer_use_closed_loop_capability_a1131437():
        return {
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_run_closed_loop_a1131437(task, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "task": task,
            "automatic_paid": False,
        }

    def computer_use_evaluate_goal_a1131437(*args, **kwargs):
        return {
            "done": False,
            "confidence": 0.0,
        }
# END NOVELFINDER A1.13.14.3.7 CLOSED LOOP AGENT


# BEGIN NOVELFINDER A1.13.14.3.8 VISUAL GROUNDING
try:
    from novelfinder.services.computer_use_visual_grounding_a1131438 import (
        accessible_controls as computer_use_accessible_controls_a1131438,
        capability as computer_use_visual_grounding_capability_a1131438,
        discover_vision_models as computer_use_discover_vision_models_a1131438,
        ground_accessibility as computer_use_ground_accessibility_a1131438,
        ground_target as computer_use_ground_target_a1131438,
    )
    COMPUTER_USE_VISUAL_GROUNDING_A1131438_AVAILABLE = True
except Exception:
    COMPUTER_USE_VISUAL_GROUNDING_A1131438_AVAILABLE = False

    def computer_use_visual_grounding_capability_a1131438():
        return {
            "ready": False,
            "automatic_click": False,
            "automatic_paid": False,
        }

    def computer_use_discover_vision_models_a1131438():
        return {
            "vision_models": [],
            "selected_vision_model": None,
        }

    def computer_use_ground_accessibility_a1131438(target):
        return {
            "ok": False,
            "target": target,
        }

    def computer_use_ground_target_a1131438(target):
        return {
            "ok": False,
            "target": target,
            "automatic_paid": False,
        }

    def computer_use_accessible_controls_a1131438(**kwargs):
        return {
            "ok": False,
            "items": [],
        }
# END NOVELFINDER A1.13.14.3.8 VISUAL GROUNDING
