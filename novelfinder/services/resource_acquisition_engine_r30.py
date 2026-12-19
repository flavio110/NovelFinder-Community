from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .resource_access_manager_r30 import ResourceAccessManagerR30
from .resource_capability_probe_r30 import ResourceCapabilityProbeR30
from .resource_catalog_r30 import ResourceCatalogR30, project_root, sanitize_mapping
from .resource_evidence_resolver import open_public_http_request

VERSION = "3.0"


class ResourceAcquisitionEngineR30:
    """Plans every acquisition. Installation is explicit, isolated and fail-closed."""

    def __init__(self, catalog: Optional[ResourceCatalogR30] = None) -> None:
        self.catalog = catalog or ResourceCatalogR30()
        self.probe = ResourceCapabilityProbeR30()
        self.access = ResourceAccessManagerR30()

    def ingest(self, resources: Iterable[Dict[str, Any]], local_inventory: Optional[List[Dict[str, Any]]] = None) -> Dict[str, int]:
        counts = {"seen": 0, "compatible": 0, "review": 0, "blocked": 0, "ready": 0}
        inventory = list(local_inventory or [])
        for resource in resources:
            counts["seen"] += 1
            rid = self.catalog.upsert_resource(resource)
            saved = self.catalog.get(rid) or resource
            result = self.probe.probe(saved, inventory)
            if not result["compatible"]:
                self.catalog.set_state(rid, status="blocked", verification_score=result["verification_score"], ready=False)
                counts["blocked"] += 1
            elif result["review_required"]:
                self.catalog.set_state(rid, status="review", verification_score=result["verification_score"])
                counts["review"] += 1
            else:
                if saved.get("ready"):
                    status = "ready"
                elif saved.get("status") == "needs_credential":
                    status = "needs_credential"
                else:
                    status = "compatible"
                self.catalog.set_state(rid, status=status, verification_score=result["verification_score"])
                counts["compatible"] += 1
                if saved.get("ready"):
                    counts["ready"] += 1
        return counts

    def plan(self, resource_id: str) -> Dict[str, Any]:
        resource = policy_dynamic_value('dyn_8e3c56ff8c29a81b9fba4798', self.catalog.get(resource_id))
        if not resource:
            raise KeyError(resource_id)
        metadata = dict(resource.get("metadata") or {})
        decision = "review"
        reason = "manual_review_required"
        actions: List[str] = []

        if resource.get("ready"):
            decision, reason, actions = "register_ready", "resource_already_ready", ["broker_register"]
        elif resource.get("status") == "blocked":
            decision, reason, actions = "reject", "compatibility_gate_blocked", []
        elif resource.get("kind") in {"api_provider", "remote_model"}:
            env_name = metadata.get("credential_env")
            credential = self.access.credential_status(str(env_name) if env_name else None)
            if credential["required"] and not credential["available"]:
                decision, reason, actions = "needs_credential", "credential_missing", ["request_credential"]
            else:
                decision, reason, actions = "register_remote", "remote_access_available", ["connectivity_test", "broker_register"]
        elif resource.get("kind") in {"wheel", "python_package"}:
            gate = self.probe.wheel_gate(resource)
            if gate["allowed"]:
                decision, reason, actions = "review_install", "isolated_wheel_install_possible", ["human_approval", "isolated_install", "smoke_test"]
            else:
                decision, reason, actions = "reject_install", ";".join(gate["issues"]), []
        elif resource.get("kind") == "repository":
            decision, reason, actions = "research_only", "source_repository_never_auto_installed", ["inspect_release_metadata", "find_signed_or_hashed_artifact"]
        elif resource.get("local"):
            decision, reason, actions = "register_local", "local_resource_detected", ["broker_register"]

        plan = {
            "version": VERSION,
            "resource_id": resource_id,
            "decision": decision,
            "reason": reason,
            "actions": actions,
            "stable_core_mutation": False,
            "main_venv_mutation": False,
        }
        self.catalog.record_plan(resource_id, decision, reason, plan)
        return plan

    def install_isolated_wheel(self, resource_id: str, *, approved: bool = False, timeout: int = 2) -> Dict[str, Any]:
        if not approved:
            return {"ok": False, "resource_id": resource_id, "error": "explicit_approval_required"}
        resource = policy_dynamic_value('dyn_f26593386e75f01f27677262', self.catalog.get(resource_id))
        if not resource:
            return {"ok": False, "resource_id": resource_id, "error": "resource_not_found"}
        gate = self.probe.wheel_gate(resource)
        if not gate["allowed"]:
            return {"ok": False, "resource_id": resource_id, "error": "wheel_gate_blocked", "issues": gate["issues"]}
        metadata = dict(resource.get("metadata") or {})
        wheel_url = str(metadata["wheel_url"])
        expected = str(metadata["sha256"]).lower()
        runtime_dir = project_root() / "runtime_resources" / resource_id
        venv_dir = runtime_dir / "venv"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        tmp_root = Path(tempfile.mkdtemp(prefix="nf_r30_", dir=str(runtime_dir)))
        wheel_path = tmp_root / Path(wheel_url.split("?", 1)[0]).name
        try:
            req = urllib.request.Request(wheel_url, headers={"User-Agent": "NovelFinder-ResourceIntelligence-R3.0"})
            with open_public_http_request(req, min(max(timeout, 5), 300), source_url=wheel_url, require_https=True) as src, wheel_path.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            actual = _sha256_file(wheel_path)
            if actual.lower() != expected:
                return {"ok": False, "resource_id": resource_id, "error": "sha256_mismatch", "actual_sha256": actual}
            if venv_dir.exists():
                shutil.rmtree(venv_dir, ignore_errors=True)
            create = subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], capture_output=True, text=True, timeout=timeout, check=False)
            if create.returncode != 0:
                return {"ok": False, "resource_id": resource_id, "error": "venv_create_failed", "stderr": create.stderr[-1200:]}
            py = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            install = subprocess.run([str(py), "-m", "pip", "install", "--no-deps", str(wheel_path)], capture_output=True, text=True, timeout=timeout, check=False)
            if install.returncode != 0:
                shutil.rmtree(venv_dir, ignore_errors=True)
                return {"ok": False, "resource_id": resource_id, "error": "pip_install_failed", "stderr": install.stderr[-1200:]}
            smoke = subprocess.run([str(py), "-c", "import sys; print(sys.version_info[:2])"], capture_output=True, text=True, timeout=30, check=False)
            if smoke.returncode != 0:
                shutil.rmtree(venv_dir, ignore_errors=True)
                return {"ok": False, "resource_id": resource_id, "error": "post_install_smoke_failed"}
            self.catalog.set_state(resource_id, installed=True, ready=True, status="ready", reliability=0.7)
            self.catalog.record_observation(resource_id, "isolated_install", success=True, details={"runtime_dir": str(runtime_dir)})
            return {"ok": True, "resource_id": resource_id, "runtime_dir": str(runtime_dir), "venv": str(venv_dir)}
        except Exception as exc:
            self.catalog.record_observation(resource_id, "isolated_install", success=False, details={"error": f"{type(exc).__name__}: {exc}"})
            return {"ok": False, "resource_id": resource_id, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()
