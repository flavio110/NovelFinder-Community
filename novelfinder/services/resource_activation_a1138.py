from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import argparse
import ipaddress
import importlib
import importlib.util
import inspect
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "A1.13.8-resource-activation-completion-1"


def _sanitize(value: Any, depth: int = 0) -> Any:
    if depth > 7:
        return "<TRUNCATED>"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in list(value.items())[:200]:
            low = str(key).casefold()
            if any(marker in low for marker in ("token", "secret", "password", "api_key", "apikey", "credential")) and low not in {"credential_present", "credentials_present", "credential_store"}:
                out[str(key)] = "<REDACTED>" if isinstance(item, str) else bool(item)
            else:
                out[str(key)] = _sanitize(item, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [_sanitize(item, depth + 1) for item in list(value)[:200]]
    if isinstance(value, str):
        return value[:4000]
    return value


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_call(obj: Any, name: str) -> dict[str, Any]:
    fn = getattr(obj, name, None)
    if not callable(fn):
        return {"status": "UNAVAILABLE", "reason": "method_missing"}
    try:
        sig = inspect.signature(fn)
        required = [
            p for p in sig.parameters.values()
            if p.default is inspect._empty
            and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        ]
        if required:
            return {"status": "SKIPPED", "reason": "required_arguments", "required": [p.name for p in required]}
        value = fn()
        return {"status": "PASS", "result": value}
    except Exception as exc:
        return {"status": "FAILED", "reason": type(exc).__name__}


def _instantiate(module_name: str, class_name: str, root: Path) -> tuple[Any | None, dict[str, Any]]:
    try:
        module = importlib.import_module(module_name)
        cls = getattr(module, class_name)
    except Exception as exc:
        return None, {"status": "MISSING", "reason": type(exc).__name__}
    try:
        sig = inspect.signature(cls)
        kwargs: dict[str, Any] = {}
        args: list[Any] = []
        for p in sig.parameters.values():
            if p.name in {"root", "project_root", "base_root"}:
                kwargs[p.name] = root
            elif p.default is inspect._empty and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
                args.append(root)
                break
        obj = cls(*args, **kwargs)
        return obj, {"status": "PRESENT", "class": class_name}
    except Exception as exc:
        return None, {"status": "PRESENT_INIT_FAILED", "reason": type(exc).__name__, "class": class_name}


def _credential_presence() -> dict[str, bool]:
    aliases = {
        "openrouter": ["OPENROUTER_API_KEY"],
        "groq": ["GROQ_API_KEY"],
        "cerebras": ["CEREBRAS_API_KEY"],
        "together": ["TOGETHER_API_KEY"],
        "nvidia_nim": ["NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"],
        "gemini": ["GEMINI_API_KEY"],
        "mistral": ["MISTRAL_API_KEY"],
        "cohere": ["COHERE_API_KEY"],
        "huggingface": ["HF_TOKEN", "HUGGINGFACE_TOKEN"],
        "cloudflare": ["CLOUDFLARE_API_TOKEN"],
        "siliconflow": ["SILICONFLOW_API_KEY"],
        "runpod": ["RUNPOD_API_KEY"],
        "tavily": ["TAVILY_API_KEY"],
        "exa": ["EXA_API_KEY"],
        "jina": ["JINA_API_KEY"],
        "brave": ["BRAVE_API_KEY"],
        "omniroute": ["OMNIROUTE_API_KEY"],
    }
    return {name: any(bool(os.getenv(key, "").strip()) for key in keys) for name, keys in aliases.items()}


def _load_credentials() -> dict[str, Any]:
    try:
        from novelfinder.services.api_credentials import apply_api_credentials_to_environment
        apply_api_credentials_to_environment(overwrite=False)
        return {"status": "PASS", "secret_exposed": False}
    except Exception as exc:
        return {"status": "WARN", "reason": type(exc).__name__, "secret_exposed": False}


def _runpod(root: Path, probe_network: bool) -> dict[str, Any]:
    result: dict[str, Any] = {
        "module_present": False,
        "credential_present": bool(os.getenv("RUNPOD_API_KEY", "").strip()),
        "serverless_endpoint_configured": bool(
            os.getenv("RUNPOD_ENDPOINT_ID", "").strip() or os.getenv("RUNPOD_SERVERLESS_ENDPOINT_ID", "").strip()
        ),
        "pod_mutation_performed": False,
        "automatic_spend_performed": False,
    }
    try:
        from novelfinder.services import runpod
        result["module_present"] = True
        result["capabilities"] = [
            name for name in ("test_connection", "list_pods", "discover_gpu_market", "evaluate_cost_guard", "recommend_gpu_tiers")
            if callable(getattr(runpod, name, None))
        ]
    except Exception as exc:
        result.update({"status": "MISSING", "reason": type(exc).__name__})
        return result
    if not result["credential_present"]:
        result["status"] = "CREDENTIAL_MISSING"
        return result
    if not probe_network:
        result["status"] = "DISCOVERY_READY_NOT_PROBED"
        return result
    key = os.getenv("RUNPOD_API_KEY", "").strip()
    try:
        connection = runpod.test_connection(key, timeout_seconds=6.0)
    except Exception as exc:
        connection = {"ok": False, "error_type": type(exc).__name__}
    try:
        discovery = runpod.discover_gpu_market(
            key,
            minimum_vram_gb=16,
            max_authorized_usd_per_hour=0.0,
            timeout_seconds=8.0,
        )
    except Exception as exc:
        discovery = {"ok": False, "error_type": type(exc).__name__}
    safe_connection = {
        "ok": bool(connection.get("ok")),
        "pod_count": int(connection.get("pod_count") or 0),
        "active_pod_count": int(connection.get("active_pod_count") or 0),
        "active_cost_per_hour": float(connection.get("active_cost_per_hour") or 0.0),
    }
    guard = dict(discovery.get("cost_guard") or {})
    safe_discovery = {
        "ok": bool(discovery.get("ok")),
        "gpu_count": int(discovery.get("gpu_count") or len(discovery.get("gpu_market") or [])),
        "cost_guard_state": str(guard.get("state") or ""),
        "priced_count": int(guard.get("priced_count") or 0),
        "eligible_count": int(guard.get("eligible_count") or 0),
        "tiers": discovery.get("tiers") or {},
        "graphql_mutation": bool(discovery.get("graphql_mutation", False)),
        "pod_creation_authorized": bool(discovery.get("pod_creation_authorized", False)),
        "automatic_cloud_spend_authorized": bool(discovery.get("automatic_cloud_spend_authorized", False)),
    }
    result["connection"] = safe_connection
    result["discovery"] = safe_discovery
    result["status"] = "DISCOVERY_ACTIVE" if safe_discovery["ok"] else "CREDENTIAL_PRESENT_PROBE_FAILED"
    result["remote_execution_status"] = (
        "SERVERLESS_ENDPOINT_CONFIGURED" if result["serverless_endpoint_configured"] else "EXECUTOR_ENDPOINT_NOT_CONFIGURED"
    )
    return result


class _RejectRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so the OmniRoute Bearer never leaves loopback."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


def _open_omniroute_request(request: urllib.request.Request, *, timeout: float) -> Any:
    opener = urllib.request.build_opener(_RejectRedirectHandler)
    try:
        return opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise


def _validated_loopback_http_base(value: str) -> str | None:
    try:
        parsed = urllib.parse.urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme.lower() != "http"
        or not hostname
        or "%" in hostname
        or parsed.username is not None
        or parsed.password is not None
        or "?" in value
        or "#" in value
        or port is None
        or not 1 <= port <= 65535
    ):
        return None
    try:
        loopback = ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        loopback = hostname.casefold() == "localhost"
    if not loopback:
        return None
    return value.rstrip("/")


def _omniroute() -> dict[str, Any]:
    configured_base = os.getenv("OMNIROUTE_BASE_URL") or "http://127.0.0.1:20128/v1"
    base = _validated_loopback_http_base(configured_base)
    if base is None:
        return {"status": "REJECTED_NON_LOOPBACK", "base_url": "<NON_LOOPBACK>"}
    root_base = base[:-3] if base.endswith("/v1") else base
    headers = {"Accept": "application/json"}
    key = os.getenv("OMNIROUTE_API_KEY", "").strip()
    if key:
        headers["Authorization"] = "Bearer " + key

    health_ready = False
    health_reason = ""
    try:
        req = urllib.request.Request(root_base + "/api/monitoring/health", headers={"Accept": "application/json"}, method="GET")
        with _open_omniroute_request(req, timeout=2.5) as response:
            health_ready = int(getattr(response, "status", 200)) < 500
    except Exception as exc:
        health_reason = type(exc).__name__

    models: list[str] = []
    model_status = "SKIPPED_SERVICE_OFFLINE" if not health_ready else "UNKNOWN"
    model_reason = ""
    if health_ready:
        try:
            req = urllib.request.Request(base + "/models", headers=headers, method="GET")
            with _open_omniroute_request(req, timeout=2.5) as response:
                payload = json.loads(response.read().decode("utf-8", "replace"))
            for item in payload.get("data") or payload.get("models") or []:
                if isinstance(item, dict):
                    name = str(item.get("id") or item.get("name") or "").strip()
                else:
                    name = str(item or "").strip()
                if name:
                    models.append(name)
            model_status = "PASS" if models else "EMPTY"
        except urllib.error.HTTPError as exc:
            model_status = "AUTH_REQUIRED" if int(getattr(exc, "code", 0) or 0) in (401, 403) else "HTTP_ERROR"
            model_reason = f"HTTP_{getattr(exc, 'code', '')}"
        except Exception as exc:
            model_status = "FAILED"
            model_reason = type(exc).__name__

    if health_ready:
        return {
            "status": "ACTIVE",
            "loopback_only": True,
            "base_url": base,
            "health_ready": True,
            "model_discovery_status": model_status,
            "model_count": len(models),
            "models": models[:10],
            "reason": model_reason,
        }

    dev_adapter = derive_project_root() / "dev" / "1.0.2" / "omniroute_gateway" / "gateway.py"
    return {
        "status": "EXTERNAL_RUNTIME_MISSING" if dev_adapter.is_file() else "NOT_INSTALLED",
        "loopback_only": True,
        "base_url": base,
        "health_ready": False,
        "dev_adapter_present": dev_adapter.is_file(),
        "reason": health_reason or "health_unavailable",
    }


def audit_resources(root: Path | str, probe_network: bool = False) -> dict[str, Any]:
    root = Path(root).resolve()
    credential_load = _load_credentials()
    credentials = _credential_presence()

    mesh_obj, mesh_meta = _instantiate(
        "novelfinder.services.zero_cost_compute_mesh_r451", "ZeroCostComputeMeshR451", root
    )
    mesh = dict(mesh_meta)
    if mesh_obj is not None:
        mesh["configured_status"] = _safe_call(mesh_obj, "configured_status")
        mesh["summary"] = _safe_call(mesh_obj, "summary")
        mesh["status"] = "ACTIVE_BRIDGE_READY"

    broker_obj, broker_meta = _instantiate(
        "novelfinder.services.resource_compute_broker", "ResourceComputeBroker", root
    )
    legacy_broker = dict(broker_meta)
    if broker_obj is not None:
        legacy_broker["sync_discovered_resources"] = _safe_call(broker_obj, "sync_discovered_resources")
        legacy_broker["providers_status"] = _safe_call(broker_obj, "providers_status")
        legacy_broker["summary"] = _safe_call(broker_obj, "summary")
        legacy_broker["status"] = "ACTIVE_BRIDGE_READY"

    current_pool: dict[str, Any]
    try:
        from novelfinder.services.completion_store_a113 import CompletionStore
        from novelfinder.services.adaptive_resource_broker_a113 import AdaptiveResourceBroker
        store = CompletionStore(root / "data" / "work_control" / "a113_completion.sqlite")
        broker = AdaptiveResourceBroker(root, store)
        provider_ids = policy_dynamic_value('dyn_371a288ace5ea211bf5ba487', [p.provider_id for p in broker.providers])
        available: dict[str, list[str]] = {}
        for role in ("reasoning", "research", "code", "tools", "general"):
            try:
                available[role] = [p.provider_id for p in broker.available(role)]
            except Exception:
                available[role] = []
        current_pool = {
            "status": "PASS",
            "registered_provider_count": len(provider_ids),
            "registered_provider_ids": provider_ids,
            "available_by_role": available,
            "available_union": sorted({x for values in available.values() for x in values}),
        }
    except Exception as exc:
        current_pool = {"status": "FAILED", "reason": type(exc).__name__}

    runpod = policy_dynamic_value('dyn_befecd8a7befc9725889e474', _runpod(root, probe_network=probe_network))
    omniroute = _omniroute()
    report = {
        "version": VERSION,
        "generated_at": utc_now(),
        "root": str(root),
        "probe_network": bool(probe_network),
        "credential_store": credential_load,
        "credentials_present": credentials,
        "components": {
            "runpod": runpod,
            "zero_cost_compute_mesh": mesh,
            "resource_compute_broker": legacy_broker,
            "omniroute": omniroute,
            "a113_provider_pool": current_pool,
        },
        "resident_services_added": 0,
        "pod_mutation_performed": False,
        "automatic_spend_performed": False,
        "secret_exposed": False,
    }
    report = _sanitize(report)
    out = root / "data" / "diagnostics" / "a113_completion" / "resource_activation_a1138.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=out.name + ".", suffix=".tmp", dir=str(out.parent))
    os.close(fd)
    temp = Path(temp_name)
    try:
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
        os.replace(temp, out)
    finally:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass
    report["report_path"] = str(out)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(derive_project_root()))
    parser.add_argument("--probe-network", action="store_true")
    args = parser.parse_args()
    report = audit_resources(Path(args.root), probe_network=args.probe_network)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
