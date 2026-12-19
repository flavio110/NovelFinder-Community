from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

_NF_ROOT: Path = Path(__file__).resolve().parents[2]

_BOOTSTRAPPED = False
_LAST_STATUS: dict[str, Any] = {}
_WATCH_THREAD: threading.Thread | None = None
_ORIGINAL_FREE_EVIDENCE = None
_ORIGINAL_MULTI_SEARCH = None


def _extend_credential_store() -> dict[str, Any]:
    from novelfinder.services import api_credentials

    extra_secret = ("FIRECRAWL_API_KEY", "PARALLEL_API_KEY")
    original = tuple(api_credentials.SECRET_ENV_KEYS)
    api_credentials.SECRET_ENV_KEYS = tuple(dict.fromkeys((*original, *extra_secret)))
    return {"before": len(original), "after": len(api_credentials.SECRET_ENV_KEYS), "added": [x for x in extra_secret if x not in original]}


def _patch_compute_broker() -> bool:
    global _ORIGINAL_FREE_EVIDENCE
    from novelfinder.services import resource_compute_broker as broker_module
    from novelfinder.services.provider_policy_intelligence_r452 import ProviderPolicyIntelligenceR452, PROVIDER_MAP

    if getattr(broker_module.ResourceComputeBroker._free_evidence, "_r452_wrapped", False):
        return True
    original = broker_module.ResourceComputeBroker._free_evidence
    _ORIGINAL_FREE_EVIDENCE = original

    def wrapped(self, spec):
        provider_id = policy_dynamic_value('dyn_ff89c42fdea034b67e36fd42', str(getattr(spec, "provider_id", "") or "").casefold())
        if provider_id in policy_dynamic_value('dyn_f28c4ed9bd87976bfecc38c6', PROVIDER_MAP):
            try:
                engine = ProviderPolicyIntelligenceR452(self.root)
                engine.ensure_provider_current(provider_id)
                engine.publish_resource_evidence(provider_id)
            except Exception:
                pass
        return original(self, spec)

    wrapped._r452_wrapped = True
    broker_module.ResourceComputeBroker._free_evidence = policy_dynamic_value('dyn_e434966257742529106feb2a', wrapped)
    return True


def _patch_search_mesh() -> bool:
    global _ORIGINAL_MULTI_SEARCH
    from novelfinder.services import search_providers as search_module
    from novelfinder.services.provider_policy_intelligence_r452 import ProviderPolicyIntelligenceR452

    if getattr(search_module.multi_provider_search, "_r452_wrapped", False):
        return True
    original = search_module.multi_provider_search
    _ORIGINAL_MULTI_SEARCH = original

    def allowed(root, provider_id: str) -> bool:
        try:
            engine = ProviderPolicyIntelligenceR452(root)
            status = engine.ensure_provider_current(provider_id)
            return bool(status.get("auto_use_safe"))
        except Exception:
            return False

    def wrapped(*args, **kwargs):
        root = _NF_ROOT
        if kwargs.get("brave_api_key") and not allowed(root, "brave"):
            kwargs["brave_api_key"] = ""
        if kwargs.get("tavily_api_key") and not allowed(root, "tavily"):
            kwargs["use_tavily"] = False
        if kwargs.get("jina_api_key") and not allowed(root, "jina"):
            kwargs["use_jina_search"] = False
        if kwargs.get("exa_api_key") and not allowed(root, "exa"):
            kwargs["use_exa"] = False
        return original(*args, **kwargs)

    wrapped._r452_wrapped = True
    search_module.multi_provider_search = policy_dynamic_value('dyn_c2a7aa962ec3a67b01be6e8f', wrapped)
    return True


def _watch_loop() -> None:
    from novelfinder.services.provider_policy_intelligence_r452 import ProviderPolicyIntelligenceR452, load_config

    root = _NF_ROOT
    time.sleep(20)
    while True:
        try:
            config = load_config(root)
            if config.enabled and config.automatic_official_policy_refresh:
                ProviderPolicyIntelligenceR452(root).refresh_stale(maximum=2)
        except Exception as exc:  # 19/12: refresh failures must leave a trace
            try:
                sys.stderr.write(
                    f"[provider_policy_watch] refresh failed: {type(exc).__name__}: {str(exc)[:300]}\n"
                )
                sys.stderr.flush()
            except Exception:
                pass
        time.sleep(30 * 60)


def _start_watch_if_runtime() -> bool:
    global _WATCH_THREAD
    if _WATCH_THREAD is not None and _WATCH_THREAD.is_alive():
        return True
    runtime = any("streamlit" in str(arg).casefold() or "uvicorn" in str(arg).casefold() for arg in sys.argv)
    runtime = runtime or os.environ.get("NOVELFINDER_PROVIDER_POLICY_WATCH", "").strip() == "1"
    if not runtime or os.environ.get("NOVELFINDER_DISABLE_PROVIDER_POLICY_WATCH", "").strip() == "1":
        return False
    _WATCH_THREAD = threading.Thread(target=_watch_loop, name="novelfinder-provider-policy-r452", daemon=True)
    _WATCH_THREAD.start()
    return True


def bootstrap() -> dict[str, Any]:
    global _BOOTSTRAPPED, _LAST_STATUS
    if _BOOTSTRAPPED:
        return dict(_LAST_STATUS)
    if os.environ.get("NOVELFINDER_DISABLE_PROVIDER_POLICY_INTELLIGENCE", "").strip() == "1":
        _LAST_STATUS = {"enabled": False, "version": "4.5.2", "reason": "disabled_by_env"}
        return dict(_LAST_STATUS)
    try:
        extension = _extend_credential_store()
        patch_errors = {}
        try:
            compute_patch = _patch_compute_broker()
        except Exception as exc:
            compute_patch = False
            patch_errors["compute"] = type(exc).__name__ + ":" + str(exc)[:180]
        try:
            search_patch = _patch_search_mesh()
        except Exception as exc:
            search_patch = False
            patch_errors["search"] = type(exc).__name__ + ":" + str(exc)[:180]
        try:
            watch = _start_watch_if_runtime()
        except Exception as exc:
            watch = False
            patch_errors["watch"] = type(exc).__name__ + ":" + str(exc)[:180]
        _BOOTSTRAPPED = True
        _LAST_STATUS = {
            "enabled": True,
            "version": "4.5.2",
            "credential_extension": extension,
            "compute_broker_policy_guard": compute_patch,
            "search_mesh_policy_guard": search_patch,
            "background_official_policy_watch": watch,
            "patch_errors": patch_errors,
            "auto_use_verified_zero_cost": True,
            "automatic_spend": False,
            "automatic_plan_upgrade": False,
            "automatic_payment_method": False,
        }
    except Exception as exc:
        _LAST_STATUS = {"enabled": False, "version": "4.5.2", "error_class": type(exc).__name__, "error": str(exc)[:300]}
    return dict(_LAST_STATUS)


def bootstrap_status() -> dict[str, Any]:
    return dict(_LAST_STATUS) if _LAST_STATUS else bootstrap()
