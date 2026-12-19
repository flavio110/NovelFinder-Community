from __future__ import annotations

from pathlib import Path
from typing import Any

from novelfinder.services.media_identity import sampled_file_fingerprint
from novelfinder.services.safe_io import atomic_write_json


REQUIRED_ASSET_KINDS = frozenset({"visual", "narration", "music", "thumbnail", "script"})
_ALLOWED_ORIGINS = frozenset({"original", "licensed"})


def inspect_original_asset_evidence(assets: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Inspect declared local assets; does not create, copy, tag, or upload files."""
    records: list[dict[str, Any]] = []
    kinds_present: set[str] = set()
    problems: list[str] = []
    for item in assets or []:
        if not isinstance(item, dict):
            problems.append("invalid_asset_record")
            continue
        kind = str(item.get("kind") or "").strip().casefold()
        origin = str(item.get("origin") or "").strip().casefold()
        path = Path(str(item.get("path") or "")).expanduser()
        exists = path.is_file()
        license_reference = str(item.get("license_reference") or "").strip()
        valid_origin = origin in _ALLOWED_ORIGINS
        license_ok = origin != "licensed" or bool(license_reference)
        accepted = bool(kind in REQUIRED_ASSET_KINDS and exists and valid_origin and license_ok)
        if accepted:
            kinds_present.add(kind)
        else:
            problems.append(kind or "asset_kind_missing")
        records.append({
            "kind": kind,
            "path": str(path.resolve()) if exists else str(path),
            "exists": exists,
            "origin": origin,
            "license_reference_present": bool(license_reference),
            "sampled_sha256": sampled_file_fingerprint(path) if exists else "",
            "accepted": accepted,
        })
    missing = sorted(REQUIRED_ASSET_KINDS - kinds_present)
    return {
        "ready": not problems and not missing,
        "publication_allowed": False,
        "required_asset_kinds": sorted(REQUIRED_ASSET_KINDS),
        "present_asset_kinds": sorted(kinds_present),
        "missing_asset_kinds": missing,
        "problems": problems,
        "assets": records,
        "boundary": "Evidence inspection only; human review and publication authorization remain required.",
    }


def write_original_asset_evidence(root: Path | str, family: str, assets: list[dict[str, Any]]) -> tuple[Path, dict[str, Any]]:
    """Persist only a validated local evidence manifest; never copies media."""
    report = inspect_original_asset_evidence(assets)
    if not report["ready"]:
        raise ValueError("ASSET_EVIDENCE_INCOMPLETE:" + ",".join(report["missing_asset_kinds"] or report["problems"]))
    safe_name = "".join(char if char.isalnum() else "_" for char in str(family or "")).strip("_") or "unknown_family"
    target = Path(root) / "data" / "youtube_claim_monitor" / "family_asset_evidence" / f"{safe_name}.json"
    payload = {
        "family": str(family or "").strip(),
        "assets": [
            {
                "kind": item["kind"],
                "path": item["path"],
                "origin": item["origin"],
                "license_reference": "declared" if item["license_reference_present"] else "",
                "sampled_sha256": item["sampled_sha256"],
            }
            for item in report["assets"]
        ],
        "inspection": report,
        "boundary": "Local evidence record only; it does not authorize publication or change any media file.",
    }
    atomic_write_json(target, payload)
    return target, payload
