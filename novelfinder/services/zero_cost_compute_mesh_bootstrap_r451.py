from __future__ import annotations

import os
from typing import Any

_BOOTSTRAPPED = False
_LAST_STATUS: dict[str, Any] = {}


def bootstrap() -> dict[str, Any]:
    global _BOOTSTRAPPED, _LAST_STATUS
    if str(os.environ.get("NOVELFINDER_DISABLE_ZERO_COST_COMPUTE_MESH", "")).strip() == "1":
        _LAST_STATUS = {"enabled": False, "version": "4.5.1", "reason": "disabled_by_env"}
        return dict(_LAST_STATUS)
    try:
        from novelfinder.services.zero_cost_compute_mesh_r451 import extend_existing_credential_store
        from novelfinder.services.api_credentials import apply_api_credentials_to_environment

        extension = extend_existing_credential_store()
        applied = apply_api_credentials_to_environment(overwrite=False)
        _BOOTSTRAPPED = True
        _LAST_STATUS = {
            "enabled": True,
            "version": "4.5.1",
            "credential_extension": extension,
            "applied_credential_names": sorted(applied),
            "secret_values_exposed": False,
            "automatic_remote_inference": False,
            "automatic_spend": False,
            "automatic_broker_activation": False,
        }
    except Exception as exc:  # noqa: BLE001
        _LAST_STATUS = {
            "enabled": False,
            "version": "4.5.1",
            "error_class": type(exc).__name__,
            "error": str(exc)[:300],
            "secret_values_exposed": False,
        }
    return dict(_LAST_STATUS)


def bootstrap_status() -> dict[str, Any]:
    if not _LAST_STATUS:
        return bootstrap()
    return dict(_LAST_STATUS)
