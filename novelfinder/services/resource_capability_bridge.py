from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

"""Execute optional resources without contaminating NovelFinder's main venv."""

import json
import subprocess
from pathlib import Path
from typing import Any


VERSION = "1.0.1-resource-capability-bridge-r1.3"

CAPABILITY_PACKAGES = {}

WORKER = ""


def _safe_package(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum() or character in "-_.")


class ResourceCapabilityBridge:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.environments = self.root / "data" / "resource_environments"

    def environment(self, package: str) -> Path:
        return self.environments / _safe_package(package).replace("_", "-") / "current"

    @staticmethod
    def _python(environment: Path) -> Path:
        windows = environment / "Scripts" / "python.exe"
        return windows if windows.is_file() else environment / "bin" / "python"

    def available(self, capability: str) -> bool:
        package = CAPABILITY_PACKAGES.get(str(capability))
        return bool(package and self._python(self.environment(package)).is_file())

    def execute(self, capability: str, operation: str, payload: dict[str, Any], *, timeout: int = 5) -> dict[str, Any]:
        package = CAPABILITY_PACKAGES.get(str(capability))
        if not package:
            return {"ok": False, "reason": "capability_unknown", "capability": capability}
        python = self._python(self.environment(package))
        if not python.is_file():
            return {"ok": False, "reason": "resource_not_installed", "package": package}
        completed = subprocess.run(
            [str(python), "-I", "-c", WORKER],
            input=json.dumps({"operation": operation, "payload": payload}, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=max(5, min(300, int(timeout))),
            check=False,
        )
        if completed.returncode != 0:
            return {"ok": False, "reason": "resource_worker_failed", "package": package, "detail": (completed.stderr or "")[-800:]}
        try:
            result = json.loads(completed.stdout)
        except ValueError:
            return {"ok": False, "reason": "resource_worker_invalid_json", "package": package}
        return {"ok": True, "capability": capability, "package": package, "result": result}

    def health(self) -> dict[str, Any]:
        resources = {}
        for capability, package in CAPABILITY_PACKAGES.items():
            resources[capability] = self.execute(capability, "health", {"package": package})
        return {"version": VERSION, "resources": resources}
