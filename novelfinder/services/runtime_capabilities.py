from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from importlib import import_module
import inspect
from typing import Any, Callable

from novelfinder.services.unified_capability_runtime_a133 import CAPABILITIES as _UNIFIED_CAPABILITIES

# Legacy compatibility surface: some diagnostics assert this historical map
# stays empty. Real capability resolution comes from the canonical A133 registry.
_CAPABILITIES = {}

def _capability_mapping() -> dict[str, tuple[str, str, str]]:
    return {
        name: (spec.module, spec.symbol if spec.method else "", spec.method or spec.symbol)
        for name, spec in _UNIFIED_CAPABILITIES.items()
    }

def capability_domains() -> tuple[str, ...]:
    return tuple(_capability_mapping())

def resolve_runtime_capability(domain: str) -> Callable[..., Any]:
    key = str(domain or "").strip()
    mapping = _capability_mapping()
    if key not in mapping:
        raise KeyError(key)
    module_name, owner_name, symbol_name = mapping[key]
    module = import_module(module_name)
    target: Any = module
    if owner_name:
        target = getattr(target, owner_name)
    value = getattr(target, symbol_name)
    if not callable(value):
        raise TypeError(f"{key} resolved to non-callable {value!r}")
    return value

def runtime_capability_status() -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for domain in capability_domains():
        try:
            fn = resolve_runtime_capability(domain)
            result[domain] = {
                "available": True,
                "module": getattr(fn, "__module__", ""),
                "name": getattr(fn, "__qualname__", getattr(fn, "__name__", "")),
            }
        except Exception as exc:
            result[domain] = {
                "available": False,
                "error": type(exc).__name__ + ": " + str(exc),
            }
    return result

# A11312109C_RUNTIME_INVOCATION_SURFACE

def has_runtime_capability(domain: str) -> bool:
    try:
        resolve_runtime_capability(domain)
        return True
    except Exception:
        return False

def runtime_capability_contract(domain: str) -> dict[str, Any]:
    fn = resolve_runtime_capability(domain)
    try:
        signature = str(inspect.signature(fn))
    except Exception:
        signature = ""
    return {
        "domain": str(domain),
        "module": getattr(fn, "__module__", ""),
        "qualname": getattr(fn, "__qualname__", getattr(fn, "__name__", "")),
        "signature": signature,
        "callable": callable(fn),
    }

def invoke_runtime_capability(domain: str, *args: Any, **kwargs: Any) -> Any:
    fn = resolve_runtime_capability(domain)
    return fn(*args, **kwargs)

def runtime_capability_contracts() -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for domain in capability_domains():
        try:
            result[domain] = runtime_capability_contract(domain)
            result[domain]["available"] = True
        except Exception as exc:
            result[domain] = {
                "domain": domain,
                "available": False,
                "error": type(exc).__name__ + ": " + str(exc),
            }
    return result
