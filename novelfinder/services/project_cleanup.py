"""Safe project cleanup: preview, reversible quarantine, and restore.

Only regenerable caches and clearly-stale legacy-version marker files are
ever candidates. Anything holding project state (data/, novelfinder/,
tests/, docs/) is never even walked, so it can never appear as a candidate.
"""
from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_PROTECTED_TOP_LEVEL = {
    "data", "novelfinder", "tests", "docs", ".git",
    "downloads", "videos", "models", "voices", "translations",
    "checkpoints", "credentials", "dubbing_cache", "multimedia",
}

_CACHE_DIR_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".ipynb_checkpoints"}
_CACHE_FILE_SUFFIXES = (".pyc", ".pyo")
_OS_JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
_LEGACY_ROOT_PREFIXES = ("leia_primeiro", "atualizador", "updater")
_LEGACY_ROOT_SUFFIXES = (".old", ".bak")


@dataclass
class CleanupCandidate:
    absolute_path: str
    relative_path: str
    category: str
    reason: str
    size_bytes: int
    is_dir: bool


@dataclass
class CleanupPlan:
    project_root: str
    candidates: list[CleanupCandidate] = field(default_factory=list)
    skipped_protected: list[str] = field(default_factory=list)
    total_bytes: int = 0
    created_at: float = field(default_factory=time.time)


@dataclass
class CleanupManifest:
    path: Path
    data: dict[str, Any]


def _dir_size(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return total


def scan_project(project_root: Path, include_legacy: bool = True) -> CleanupPlan:
    project_root = Path(project_root)
    plan = CleanupPlan(project_root=str(project_root))
    try:
        top_level = list(project_root.iterdir())
    except OSError:
        return plan

    for entry in top_level:
        if entry.name in _PROTECTED_TOP_LEVEL:
            plan.skipped_protected.append(entry.name)
            continue

        if entry.is_dir():
            if entry.name in _CACHE_DIR_NAMES:
                size = _dir_size(entry)
                plan.candidates.append(CleanupCandidate(
                    absolute_path=str(entry), relative_path=entry.name,
                    category="cache_tool" if entry.name != "__pycache__" else "cache_python",
                    reason="Cache regenerável automaticamente.", size_bytes=size, is_dir=True,
                ))
                plan.total_bytes += size
                continue
            # Recurse into non-protected directories looking only for nested caches.
            for nested in entry.rglob("*"):
                if nested.is_dir() and nested.name in _CACHE_DIR_NAMES:
                    size = _dir_size(nested)
                    plan.candidates.append(CleanupCandidate(
                        absolute_path=str(nested), relative_path=str(nested.relative_to(project_root)),
                        category="cache_tool" if nested.name != "__pycache__" else "cache_python",
                        reason="Cache regenerável automaticamente.", size_bytes=size, is_dir=True,
                    ))
                    plan.total_bytes += size
            continue

        # Top-level files.
        lowered = entry.name.casefold()
        if entry.name in _OS_JUNK_NAMES:
            size = entry.stat().st_size
            plan.candidates.append(CleanupCandidate(
                absolute_path=str(entry), relative_path=entry.name, category="cache_os",
                reason="Arquivo de metadados do sistema operacional.", size_bytes=size, is_dir=False,
            ))
            plan.total_bytes += size
        elif entry.suffix in _CACHE_FILE_SUFFIXES:
            size = entry.stat().st_size
            plan.candidates.append(CleanupCandidate(
                absolute_path=str(entry), relative_path=entry.name, category="cache_python",
                reason="Bytecode Python regenerável automaticamente.", size_bytes=size, is_dir=False,
            ))
            plan.total_bytes += size
        elif include_legacy and (
            lowered.startswith(_LEGACY_ROOT_PREFIXES) or lowered.endswith(_LEGACY_ROOT_SUFFIXES)
        ):
            size = entry.stat().st_size
            plan.candidates.append(CleanupCandidate(
                absolute_path=str(entry), relative_path=entry.name, category="legacy_update",
                reason="Arquivo de atualização de uma versão antiga.", size_bytes=size, is_dir=False,
            ))
            plan.total_bytes += size

    return plan


def apply_cleanup(plan: CleanupPlan) -> dict[str, Any]:
    project_root = Path(plan.project_root)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    quarantine_dir = project_root / "data" / "cleanup_quarantine" / stamp
    manifests_dir = project_root / "data" / "cleanup_manifests"
    quarantine_dir.mkdir(parents=True, exist_ok=True)
    manifests_dir.mkdir(parents=True, exist_ok=True)

    moved: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for candidate in plan.candidates:
        source = Path(candidate.absolute_path)
        destination = quarantine_dir / candidate.relative_path
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
        except OSError as exc:
            errors.append({"relative_path": candidate.relative_path, "error": str(exc)})
            continue
        moved.append({
            "relative_path": candidate.relative_path,
            "quarantine_path": str(destination),
            "category": candidate.category,
            "size_bytes": candidate.size_bytes,
            "is_dir": candidate.is_dir,
        })

    manifest_path = manifests_dir / f"{stamp}.json"
    manifest_data = {
        "created_at": time.time(),
        "project_root": str(project_root),
        "quarantine_dir": str(quarantine_dir),
        "moved": moved,
        "errors": errors,
    }
    from novelfinder.services.safe_io import atomic_write_text
    atomic_write_text(manifest_path, json.dumps(manifest_data, indent=2, ensure_ascii=False), encoding="utf-8")

    return {"moved_count": len(moved), "errors": errors, "manifest_path": str(manifest_path)}


def list_cleanup_manifests(project_root: Path) -> list[CleanupManifest]:
    manifests_dir = Path(project_root) / "data" / "cleanup_manifests"
    if not manifests_dir.is_dir():
        return []
    entries = []
    for manifest_path in manifests_dir.glob("*.json"):
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        entries.append(CleanupManifest(path=manifest_path, data=data))
    entries.sort(key=lambda item: item.data.get("created_at", 0), reverse=True)
    return entries


def restore_cleanup(manifest: CleanupManifest) -> dict[str, Any]:
    project_root = Path(manifest.data.get("project_root") or "")
    remaining: list[dict[str, Any]] = []
    restored_count = 0
    errors: list[dict[str, str]] = []
    conflicts: list[str] = []

    for item in manifest.data.get("moved", []):
        destination = project_root / item["relative_path"]
        source = Path(item["quarantine_path"])
        if destination.exists():
            conflicts.append(item["relative_path"])
            remaining.append(item)
            continue
        if not source.exists():
            errors.append({"relative_path": item["relative_path"], "error": "Arquivo em quarentena não encontrado."})
            continue
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
        except OSError as exc:
            errors.append({"relative_path": item["relative_path"], "error": str(exc)})
            remaining.append(item)
            continue
        restored_count += 1

    if remaining:
        manifest.data["moved"] = remaining
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(manifest.path, json.dumps(manifest.data, indent=2, ensure_ascii=False), encoding="utf-8")
    else:
        manifest.path.unlink(missing_ok=True)
        quarantine_dir = manifest.data.get("quarantine_dir")
        if quarantine_dir:
            try:
                next(Path(quarantine_dir).iterdir())
            except StopIteration:
                Path(quarantine_dir).rmdir()
            except OSError:
                pass

    return {"restored_count": restored_count, "errors": errors, "conflicts": conflicts}
