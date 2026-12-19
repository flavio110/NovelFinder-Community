from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import os
from typing import Any, Dict, List, Optional

VERSION = "3.0"
PERMISSIVE_LICENSES = {
    "apache-2.0", "apache 2.0", "mit", "bsd-2-clause", "bsd-3-clause", "isc", "mpl-2.0",
    "python-2.0", "unlicense", "0bsd", "cc0-1.0",
}
HIGH_RISK_KINDS = {"driver", "kernel_module", "source_archive", "admin_installer"}


def _norm_license(value: Any) -> Optional[str]:
    if value is None:
        return None
    return str(value).strip().lower()


def _available_ram_gb(resource_inventory: List[Dict[str, Any]]) -> Optional[float]:
    for item in resource_inventory:
        if item.get("source") == "local_hardware" and item.get("external_id") == "cpu":
            try:
                return float((item.get("metadata") or {}).get("ram_gb"))
            except Exception:
                return None
    return None


def _available_vram_gb(resource_inventory: List[Dict[str, Any]]) -> float:
    best = 0.0
    for item in resource_inventory:
        if item.get("source") == "local_hardware" and str(item.get("external_id", "")).startswith("gpu:"):
            try:
                best = max(best, float((item.get("metadata") or {}).get("vram_mb") or 0) / 1024.0)
            except Exception:
                pass
    return best


class ResourceCapabilityProbeR30:
    def probe(self, resource: Dict[str, Any], local_inventory: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        inv = list(local_inventory or [])
        metadata = dict(resource.get("metadata") or {})
        kind = str(resource.get("kind") or "unknown").lower()
        reasons: List[str] = []
        compatible = True
        review_required = False
        score = float(resource.get("verification_score", 0.0) or 0.0)

        if kind in HIGH_RISK_KINDS:
            compatible = False
            reasons.append("high_risk_install_kind")

        target_os = str(metadata.get("os") or metadata.get("target_os") or "").lower()
        if target_os:
            current = "windows" if os.name == "nt" else "linux" if os.name == "posix" else os.name
            allowed = policy_dynamic_value('dyn_9d1b80525a36c7f107772031', {x.strip() for x in target_os.replace(";", ",").split(",") if x.strip()})
            if allowed and current not in allowed and "any" not in allowed and "cross-platform" not in allowed:
                compatible = False
                reasons.append(f"os_mismatch:{current}")

        req_ram = policy_dynamic_value('dyn_d733262e87e2222f4e1ea83d', _float(metadata.get("required_ram_gb")))
        avail_ram = _available_ram_gb(inv)
        if req_ram is not None and avail_ram is not None and req_ram > policy_dynamic_value('dyn_e6a4dee96cc4ebc37d7a1688', avail_ram):
            compatible = False
            reasons.append(f"ram_insufficient:{avail_ram:.1f}<{req_ram:.1f}")

        req_vram = policy_dynamic_value('dyn_c30ba3319424f7f8e4f21b36', _float(metadata.get("required_vram_gb")))
        if req_vram is not None:
            avail_vram = _available_vram_gb(inv)
            if req_vram > policy_dynamic_value('dyn_f617ff4898d5a0e333ff486f', avail_vram):
                compatible = False
                reasons.append(f"vram_insufficient:{avail_vram:.1f}<{req_vram:.1f}")

        license_name = _norm_license(metadata.get("license"))
        if kind in {"python_package", "wheel", "repository"}:
            if not license_name or license_name in {"other", "unknown", "noassertion"}:
                review_required = True
                reasons.append("license_requires_review")
            elif license_name not in PERMISSIVE_LICENSES:
                review_required = True
                reasons.append(f"non_permissive_or_unrecognized_license:{license_name}")
            else:
                score = max(score, 0.8)

        official_url = metadata.get("official_url") or metadata.get("project_url")
        if official_url:
            if str(official_url).startswith("https://"):
                score = min(1.0, score + 0.08)
            else:
                review_required = True
                reasons.append("official_url_not_https")

        if resource.get("local") and resource.get("ready"):
            score = max(score, 0.95)

        if not reasons:
            reasons.append("compatible_no_blocker_detected")

        return {
            "compatible": bool(compatible),
            "review_required": bool(review_required),
            "verification_score": round(max(0.0, min(score, 1.0)), 4),
            "reasons": reasons,
            "capabilities": list(resource.get("capabilities") or []),
        }

    def wheel_gate(self, resource: Dict[str, Any]) -> Dict[str, Any]:
        metadata = dict(resource.get("metadata") or {})
        license_name = _norm_license(metadata.get("license"))
        wheel_url = str(metadata.get("wheel_url") or "")
        sha256 = str(metadata.get("sha256") or "").lower()
        issues: List[str] = []
        if resource.get("kind") not in {"wheel", "python_package"}:
            issues.append("not_python_wheel_resource")
        if not wheel_url.startswith("https://") or not wheel_url.lower().endswith(".whl"):
            issues.append("wheel_https_url_required")
        if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            issues.append("valid_sha256_required")
        if license_name not in PERMISSIVE_LICENSES:
            issues.append("permissive_license_required")
        if metadata.get("requires_admin"):
            issues.append("admin_install_forbidden")
        if metadata.get("driver"):
            issues.append("driver_install_forbidden")
        return {"allowed": not issues, "issues": issues}


def _float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except Exception:
        return None
