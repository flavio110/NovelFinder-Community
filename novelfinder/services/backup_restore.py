"""Backup and Restore Service for NovelFinder

This module handles isolated backup and restoration of project state.
Critical for RV-NF-004: Prove backup and restore in isolation.

Format v2 additionally covers runtime state that v1 missed: SQLite
databases and config/state files under ``data/`` and ``config/``.
Databases are copied with the SQLite backup API (never as hot files,
so ``-wal``/``-shm`` sidecars are folded into a consistent copy).
Known secret files (see ``.gitignore``: ``.env*``, ``*.secret``,
``config/secrets.*``, ``config/cloud_workers/``, ``secrets/``,
``data/settings/api_credentials.json``, ``*.pem``/``*.key``) are
deliberately excluded from packages.

Restore validates the whole package (manifest, hashes, SQLite
integrity) before touching the destination, snapshots the current
state into a ``rollback-*`` directory next to the backups, and on
any failure mid-restore automatically puts that snapshot back.
Legacy v1 packages (no ``format_version``) remain restorable;
unknown versions are rejected explicitly. Restore assumes the app
is stopped: it replaces database files and drops their stale
``-wal``/``-shm``/``-journal`` sidecars.
"""

import json
import hashlib
import os
import shutil
import sqlite3
import uuid
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set, Tuple

FORMAT_VERSION = 2
SUPPORTED_FORMAT_VERSIONS = (1, 2)

CORE_FILES = ["app.py", "requirements.txt", ".gitignore", "README.md"]
CORE_DIRS = ["novelfinder", "tests"]
STATE_DIRS = ["data", "config"]
DATABASE_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
# Config-like state only: media, caches and job artifacts under data/
# (audio, images, logs, locks) are not project state worth restoring.
STATE_FILE_SUFFIXES = {".json", ".toml", ".yaml", ".yml", ".ini", ".cfg"}
SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
PRUNED_DIR_NAMES = {"__pycache__", ".git", "node_modules", "cache", "caches", ".cache"}
SQLITE_MAGIC = b"SQLite format 3\x00"
METADATA_NAME = ".backup_metadata.json"
ROLLBACK_METADATA_NAME = ".rollback_metadata.json"


def _is_sidecar(name: str) -> bool:
    return name.lower().endswith(SIDECAR_SUFFIXES)


def _is_secret(rel: str) -> bool:
    """Known credential locations, mirroring .gitignore."""
    parts = rel.lower().split("/")
    name = parts[-1]
    if name.startswith(".env") or name.endswith((".secret", ".pem", ".key")):
        return True
    if "secrets" in parts[:-1]:
        return True
    if parts[:2] == ["config", "cloud_workers"]:
        return True
    if parts[0] == "config" and name.startswith("secrets."):
        return True
    if rel.lower() == "data/settings/api_credentials.json":
        return True
    if rel.lower().startswith("data/settings/api_credentials.json."):
        return True
    return False


def _is_sqlite_file(path: Path) -> bool:
    try:
        if path.stat().st_size == 0:
            return path.suffix.lower() in DATABASE_SUFFIXES
        with open(path, "rb") as f:
            return f.read(len(SQLITE_MAGIC)) == SQLITE_MAGIC
    except OSError:
        return False


def _safe_rel_path(rel) -> Optional[str]:
    """Normalize a manifest entry, rejecting anything escaping the root."""
    if not isinstance(rel, str) or not rel:
        return None
    normalized = rel.replace("\\", "/")
    parts = normalized.split("/")
    if normalized.startswith("/") or ":" in parts[0]:
        return None
    if any(part in ("", ".", "..") for part in parts):
        return None
    if normalized == METADATA_NAME:
        return None
    return normalized


class BackupManager:
    """Manage project backups and restoration"""

    def __init__(self, project_root: Path, backup_dir: Optional[Path] = None):
        """Initialize backup manager

        Args:
            project_root: Root directory of NovelFinder project
            backup_dir: Directory for backups (default: project_root/.backups)
        """
        self.project_root = Path(project_root).resolve()
        self.backup_dir = (backup_dir or self.project_root / ".backups").resolve()
        self.backup_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Creation
    # ------------------------------------------------------------------
    def create_backup(self, name: Optional[str] = None) -> Tuple[Path, Dict]:
        """Create isolated backup of project state

        Covers core files/directories plus SQLite databases and
        config/state files under data/ and config/ (secrets excluded).
        Built in a staging directory and renamed into place only when
        complete, so a failed backup never leaves a half package.

        Args:
            name: Optional backup name (default: timestamp)

        Returns:
            Tuple of (backup_path, metadata)
        """
        if name is None:
            name = datetime.now(timezone.utc).isoformat().replace(":", "-")
        if not name or Path(name).name != name or name in (".", ".."):
            raise ValueError(f"Invalid backup name: {name!r}")

        backup_path = self.backup_dir / name
        if backup_path.exists():
            raise FileExistsError(f"Backup already exists: {backup_path}")
        staging = self.backup_dir / f".staging-{name}-{uuid.uuid4().hex[:8]}"
        staging.mkdir(parents=True)

        metadata = {
            "name": name,
            "format_version": FORMAT_VERSION,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "project_root": str(self.project_root),
            "backed_up_files": [],
            "backed_up_dirs": [],
            "backed_up_databases": [],
            "backed_up_state_files": [],
            "excluded_secrets_count": 0,
            "file_hashes": {},
            "integrity_status": "pending",
        }
        try:
            self._build_package(staging, metadata)
            metadata["integrity_status"] = "verified"
            with open(staging / METADATA_NAME, "w", encoding="utf-8") as f:
                json.dump(metadata, f, indent=2)
            os.replace(staging, backup_path)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return backup_path, metadata

    def _build_package(self, staging: Path, metadata: Dict) -> None:
        hashes = metadata["file_hashes"]

        for file_name in CORE_FILES:
            src = self.project_root / file_name
            if src.is_file() and not src.is_symlink():
                dest = staging / file_name
                shutil.copy2(src, dest)
                metadata["backed_up_files"].append(file_name)
                hashes[file_name] = self._hash_file(dest)

        for dir_name in CORE_DIRS:
            src = self.project_root / dir_name
            if not src.is_dir():
                continue
            dest = staging / dir_name
            shutil.copytree(src, dest, ignore=self._copytree_ignore)
            metadata["backed_up_dirs"].append(dir_name)
            for copied in sorted(dest.rglob("*")):
                if copied.is_file():
                    rel = copied.relative_to(staging).as_posix()
                    hashes[rel] = self._hash_file(copied)

        databases, state_files, excluded = self._discover_state()
        metadata["excluded_secrets_count"] = excluded
        for rel in databases:
            src = self.project_root / rel
            dest = staging / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if _is_sqlite_file(src):
                # Consistent copy via the backup API: committed -wal
                # content is included, sidecars are never copied.
                self._copy_database(src, dest)
                metadata["backed_up_databases"].append(rel)
            else:
                # A .db/.sqlite name that is not SQLite: plain state file.
                shutil.copy2(src, dest)
                if rel.split("/")[0] in STATE_DIRS:
                    metadata["backed_up_state_files"].append(rel)
            hashes[rel] = self._hash_file(dest)

        for rel in state_files:
            src = self.project_root / rel
            dest = staging / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            metadata["backed_up_state_files"].append(rel)
            hashes[rel] = self._hash_file(dest)

        metadata["backed_up_databases"].sort()
        metadata["backed_up_state_files"].sort()

    def _copytree_ignore(self, dirpath: str, names: List[str]) -> Set[str]:
        ignored = set()
        for entry in names:
            path = Path(dirpath) / entry
            if entry in PRUNED_DIR_NAMES or entry.endswith(".pyc"):
                ignored.add(entry)
            elif _is_sidecar(entry):
                ignored.add(entry)
            elif path.is_file() and path.suffix.lower() in DATABASE_SUFFIXES:
                # Databases go through the backup API, never copytree.
                ignored.add(entry)
            elif path.absolute() == self.backup_dir:
                ignored.add(entry)
        return ignored

    def _discover_state(self) -> Tuple[List[str], List[str], int]:
        """Find databases and state files under data/ and config/,
        plus databases inside the core directories.

        Depth is bounded (data/ holds huge media/cache trees): state
        files up to data/<dir>/<file> and config/<dir>/<dir>/<file>,
        databases one level deeper.
        """
        databases: List[str] = []
        state_files: List[str] = []
        excluded_secrets = 0

        for state_dir in STATE_DIRS:
            base = self.project_root / state_dir
            if not base.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(base):
                rel_dir = Path(dirpath).relative_to(self.project_root)
                dirnames[:] = [
                    d for d in dirnames
                    if d not in PRUNED_DIR_NAMES
                    and not (Path(dirpath) / d).is_symlink()
                    and len(rel_dir.parts) < 4
                ]
                for entry in filenames:
                    src = Path(dirpath) / entry
                    if src.is_symlink() or _is_sidecar(entry):
                        continue
                    if self._inside_backup_dir(src):
                        continue
                    rel = src.relative_to(self.project_root).as_posix()
                    suffix = src.suffix.lower()
                    is_db = suffix in DATABASE_SUFFIXES
                    is_state = suffix in STATE_FILE_SUFFIXES
                    if not (is_db or is_state):
                        continue
                    max_parts = 5 if is_db or state_dir == "config" else 3
                    if len(rel.split("/")) > max_parts:
                        continue
                    if _is_secret(rel):
                        excluded_secrets += 1
                        continue
                    (databases if is_db else state_files).append(rel)

        for src in sorted(self.project_root.iterdir()):
            if (src.is_file() and not src.is_symlink()
                    and src.suffix.lower() in DATABASE_SUFFIXES
                    and not _is_secret(src.name)):
                databases.append(src.name)

        for dir_name in CORE_DIRS:
            base = self.project_root / dir_name
            if not base.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = [
                    d for d in dirnames
                    if d not in PRUNED_DIR_NAMES
                    and not (Path(dirpath) / d).is_symlink()
                ]
                for entry in filenames:
                    src = Path(dirpath) / entry
                    if src.is_symlink() or _is_sidecar(entry):
                        continue
                    if src.suffix.lower() not in DATABASE_SUFFIXES:
                        continue
                    if self._inside_backup_dir(src):
                        continue
                    rel = src.relative_to(self.project_root).as_posix()
                    if _is_secret(rel):
                        excluded_secrets += 1
                        continue
                    databases.append(rel)

        return sorted(set(databases)), sorted(set(state_files)), excluded_secrets

    def _inside_backup_dir(self, path: Path) -> bool:
        try:
            path.absolute().relative_to(self.backup_dir)
            return True
        except ValueError:
            return False

    # ------------------------------------------------------------------
    # Verification
    # ------------------------------------------------------------------
    def verify_backup(self, backup_path: Path) -> Tuple[bool, Dict]:
        """Verify backup integrity without touching the destination.

        Checks the manifest structure and format version, that every
        manifest path is safe and present, that hashes match, and
        that packaged SQLite databases pass integrity_check.

        Args:
            backup_path: Path to backup directory

        Returns:
            Tuple of (is_valid, results)
        """
        backup_path = Path(backup_path).resolve()
        results = {
            "backup_path": str(backup_path),
            "exists": backup_path.exists(),
            "has_metadata": False,
            "metadata": None,
            "format_version": None,
            "files_present": [],
            "missing_files": [],
            "hashes_match": [],
            "hashes_differ": [],
            "manifest_files": [],
            "errors": [],
        }
        if not backup_path.is_dir():
            results["errors"].append(f"Backup path does not exist: {backup_path}")
            return False, results

        metadata_file = backup_path / METADATA_NAME
        if not metadata_file.is_file():
            results["errors"].append("Backup metadata missing")
            return False, results
        try:
            with open(metadata_file, encoding="utf-8") as f:
                metadata = json.load(f)
        except (OSError, ValueError) as e:
            results["errors"].append(f"Backup metadata is unreadable: {e}")
            return False, results
        if not isinstance(metadata, dict):
            results["errors"].append("Backup metadata is not an object")
            return False, results
        results["has_metadata"] = True
        results["metadata"] = metadata

        version = metadata.get("format_version", 1)
        results["format_version"] = version
        if version not in SUPPORTED_FORMAT_VERSIONS:
            results["errors"].append(
                f"Unsupported backup format version: {version!r} "
                f"(supported: {list(SUPPORTED_FORMAT_VERSIONS)})"
            )
            return False, results

        manifest = self._manifest(metadata, results)
        if manifest is None:
            return False, results
        results["manifest_files"] = sorted(manifest)

        for rel, expected_hash in sorted(manifest.items()):
            backup_file = backup_path / rel
            if not backup_file.is_file():
                results["missing_files"].append(rel)
                continue
            results["files_present"].append(rel)
            if expected_hash is None:
                continue  # oldest v1 packages recorded no hashes
            if self._hash_file(backup_file) == expected_hash:
                results["hashes_match"].append(rel)
            else:
                results["hashes_differ"].append(rel)

        for dir_name in metadata.get("backed_up_dirs", []) or []:
            if _safe_rel_path(dir_name) is None or not (backup_path / dir_name).is_dir():
                results["errors"].append(f"Backed up directory missing: {dir_name!r}")

        if not results["missing_files"] and not results["hashes_differ"]:
            for rel in self._package_databases(backup_path, metadata, manifest):
                error = self._sqlite_integrity_error(backup_path / rel)
                if error:
                    results["errors"].append(
                        f"SQLite integrity check failed for {rel}: {error}"
                    )

        is_valid = (
            results["has_metadata"]
            and not results["missing_files"]
            and not results["hashes_differ"]
            and not results["errors"]
        )
        return is_valid, results

    def _manifest(self, metadata: Dict, results: Dict) -> Optional[Dict[str, Optional[str]]]:
        """Validated {relative_path: sha256-or-None} from metadata."""
        file_hashes = metadata.get("file_hashes", {})
        if file_hashes is None:
            file_hashes = {}
        if not isinstance(file_hashes, dict):
            results["errors"].append("Backup manifest file_hashes is not an object")
            return None

        manifest: Dict[str, Optional[str]] = {}
        for rel, expected_hash in file_hashes.items():
            safe = _safe_rel_path(rel)
            if safe is None:
                results["errors"].append(f"Unsafe path in backup manifest: {rel!r}")
                return None
            if not (isinstance(expected_hash, str) and len(expected_hash) == 64
                    and all(c in "0123456789abcdef" for c in expected_hash.lower())):
                results["errors"].append(f"Invalid hash in backup manifest for {safe}")
                return None
            manifest[safe] = expected_hash.lower()

        listed: List[str] = []
        for key in ("backed_up_files", "backed_up_databases", "backed_up_state_files"):
            entries = metadata.get(key, []) or []
            if not isinstance(entries, list) or not all(
                isinstance(e, str) for e in entries
            ):
                results["errors"].append(f"Backup metadata {key} is not a list of paths")
                return None
            listed.extend(entries)

        if not manifest:
            # Oldest v1 packages only listed backed_up_files, no hashes.
            for rel in listed:
                safe = _safe_rel_path(rel)
                if safe is None:
                    results["errors"].append(f"Unsafe path in backup manifest: {rel!r}")
                    return None
                manifest[safe] = None
        else:
            for rel in listed:
                safe = _safe_rel_path(rel)
                if safe is None or safe not in manifest:
                    results["errors"].append(
                        f"File listed in backup metadata but absent from manifest: {rel!r}"
                    )
                    return None

        if not manifest:
            results["errors"].append("Backup manifest is empty")
            return None
        return manifest

    def _package_databases(
        self, backup_path: Path, metadata: Dict, manifest: Dict
    ) -> List[str]:
        declared = metadata.get("backed_up_databases") or []
        databases = [
            safe for rel in declared
            if (safe := _safe_rel_path(rel)) is not None and safe in manifest
        ]
        if not declared:
            # Legacy package: any packaged SQLite file must be sound.
            databases = [
                rel for rel in manifest
                if Path(rel).suffix.lower() in DATABASE_SUFFIXES
                and _is_sqlite_file(backup_path / rel)
            ]
        return sorted(set(databases))

    @staticmethod
    def _sqlite_integrity_error(path: Path) -> Optional[str]:
        try:
            conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                row = conn.execute("PRAGMA integrity_check").fetchone()
            finally:
                conn.close()
        except sqlite3.Error as e:
            return str(e)
        if not row or row[0] != "ok":
            return row[0] if row else "no result"
        return None

    # ------------------------------------------------------------------
    # Restore
    # ------------------------------------------------------------------
    def restore_backup(self, backup_path: Path, force: bool = False) -> Tuple[bool, Dict]:
        """Restore project from backup

        The package is fully validated before the destination is
        touched; an invalid package changes nothing. Before applying,
        the current state of every file that will be overwritten is
        snapshotted to a rollback-* directory (kept after success,
        reported as results["rollback_path"]). If applying fails
        partway, that snapshot is restored automatically.

        Args:
            backup_path: Path to backup directory
            force: Kept for compatibility; validation always runs

        Returns:
            Tuple of (success, results)
        """
        backup_path = Path(backup_path).resolve()
        results = {
            "backup_path": str(backup_path),
            "restored_files": [],
            "restored_dirs": [],
            "failed_files": [],
            "failed_dirs": [],
            "errors": [],
            "rollback_path": None,
            "rolled_back": False,
        }

        is_valid, verify_results = self.verify_backup(backup_path)
        if not is_valid:
            results["errors"].append(
                "Backup integrity check failed; destination left unchanged"
            )
            results["errors"].extend(verify_results["errors"])
            results["errors"].extend(
                f"Missing file in backup: {rel}"
                for rel in verify_results["missing_files"]
            )
            results["errors"].extend(
                f"Hash mismatch in backup: {rel}"
                for rel in verify_results["hashes_differ"]
            )
            return False, results

        metadata = verify_results["metadata"]
        manifest_files = verify_results["manifest_files"]
        manifest = {
            rel: (metadata.get("file_hashes") or {}).get(rel)
            for rel in manifest_files
        }
        databases = set(
            self._package_databases(backup_path, metadata, manifest)
        )

        try:
            rollback_path, snapshot = self._snapshot_current(
                backup_path, manifest_files, databases
            )
        except Exception as e:
            results["errors"].append(
                f"Restore aborted before applying: could not snapshot "
                f"current state for rollback: {e}"
            )
            return False, results
        results["rollback_path"] = str(rollback_path)

        try:
            for rel in manifest_files:
                dest = self.project_root / rel
                if rel in databases:
                    # Stale sidecars belong to the old database; leaving
                    # them would corrupt the restored one.
                    self._remove_sidecars(dest)
                self._copy_file_atomic(backup_path / rel, dest)
                results["restored_files"].append(rel)
            for rel in manifest_files:
                expected = manifest[rel]
                if expected and self._hash_file(self.project_root / rel) != expected:
                    raise IOError(f"Restored file failed hash check: {rel}")
        except Exception as e:
            rollback_errors = self._apply_rollback(rollback_path, snapshot, databases)
            results["rolled_back"] = not rollback_errors
            if rollback_errors:
                results["errors"].append(
                    f"Restore failed ({e}) and rollback was incomplete: "
                    + "; ".join(rollback_errors)
                    + f"; pre-restore snapshot kept at {rollback_path}"
                )
            else:
                results["errors"].append(
                    f"Restore failed ({e}); destination rolled back to "
                    f"its pre-restore state (snapshot: {rollback_path})"
                )
            results["failed_files"].append(("*", str(e)))
            return False, results

        results["restored_dirs"] = list(metadata.get("backed_up_dirs", []) or [])
        return True, results

    def _snapshot_current(
        self, backup_path: Path, manifest_files: List[str], databases: Set[str]
    ) -> Tuple[Path, Dict[str, bool]]:
        """Copy the current destination state aside for rollback.

        Databases are snapshotted through the backup API, so their
        -wal content is captured without copying sidecars.
        """
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        rollback_path = self.backup_dir / f"rollback-{stamp}-{uuid.uuid4().hex[:8]}"
        rollback_path.mkdir(parents=True)
        snapshot: Dict[str, bool] = {}
        try:
            for rel in manifest_files:
                dest = self.project_root / rel
                snapshot[rel] = dest.is_file()
                if not snapshot[rel]:
                    continue
                saved = rollback_path / rel
                saved.parent.mkdir(parents=True, exist_ok=True)
                if rel in databases and _is_sqlite_file(dest):
                    self._copy_database(dest, saved)
                else:
                    shutil.copy2(dest, saved)
            with open(rollback_path / ROLLBACK_METADATA_NAME, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "source_backup": str(backup_path),
                        "files_existed": snapshot,
                        "databases": sorted(databases),
                    },
                    f,
                    indent=2,
                )
        except BaseException:
            shutil.rmtree(rollback_path, ignore_errors=True)
            raise
        return rollback_path, snapshot

    def _apply_rollback(
        self, rollback_path: Path, snapshot: Dict[str, bool], databases: Set[str]
    ) -> List[str]:
        errors = []
        for rel, existed in snapshot.items():
            dest = self.project_root / rel
            try:
                if rel in databases:
                    self._remove_sidecars(dest)
                if existed:
                    self._copy_file_atomic(rollback_path / rel, dest)
                elif dest.is_file():
                    dest.unlink()
            except Exception as e:
                errors.append(f"{rel}: {e}")
        return errors

    @staticmethod
    def _remove_sidecars(db_path: Path) -> None:
        for suffix in SIDECAR_SUFFIXES:
            sidecar = db_path.with_name(db_path.name + suffix)
            try:
                sidecar.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def _copy_file_atomic(src: Path, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f"{dest.name}.restore-{uuid.uuid4().hex[:8]}.tmp")
        try:
            shutil.copy2(src, tmp)
            os.replace(tmp, dest)
        finally:
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def _copy_database(src: Path, dest: Path) -> None:
        """Consistent SQLite copy via the backup API."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.unlink()
        try:
            source = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True)
            # Probe now: a WAL database whose -shm cannot be read
            # read-only only fails on first access.
            source.execute("PRAGMA schema_version").fetchone()
        except sqlite3.Error:
            try:
                source.close()
            except Exception:
                pass
            source = sqlite3.connect(str(src))
        try:
            target = sqlite3.connect(str(dest))
            try:
                source.backup(target)
            finally:
                target.close()
        except BaseException:
            try:
                dest.unlink()
            except FileNotFoundError:
                pass
            raise
        finally:
            source.close()

    # ------------------------------------------------------------------
    # Listing / cleanup
    # ------------------------------------------------------------------
    def list_backups(self) -> List[Dict]:
        """List all available backups

        Returns:
            List of backup metadata
        """
        backups = []
        for backup_path in sorted(self.backup_dir.iterdir()):
            if not backup_path.is_dir():
                continue
            metadata_file = backup_path / METADATA_NAME
            if not metadata_file.is_file():
                continue  # rollback snapshots and staging dirs
            try:
                with open(metadata_file, encoding="utf-8") as f:
                    metadata = json.load(f)
            except (OSError, ValueError):
                continue
            if isinstance(metadata, dict):
                metadata["path"] = str(backup_path)
                backups.append(metadata)
        return backups

    def cleanup_old_backups(self, keep_count: int = 5) -> Dict:
        """Clean up old backups, keeping only the most recent

        Args:
            keep_count: Number of recent backups to keep

        Returns:
            Cleanup results
        """
        backups = self.list_backups()
        backups.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
        results = {
            "total_backups": len(backups),
            "kept": keep_count,
            "removed": [],
        }
        for backup in backups[keep_count:]:
            backup_path = Path(backup["path"])
            try:
                shutil.rmtree(backup_path)
                results["removed"].append(backup["name"])
            except Exception as e:
                results.setdefault("errors", []).append(
                    f"Failed to remove {backup['name']}: {e}"
                )
        return results

    @staticmethod
    def _hash_file(file_path: Path, algo: str = "sha256") -> str:
        """Compute file hash

        Args:
            file_path: Path to file
            algo: Hash algorithm

        Returns:
            Hex digest of file hash
        """
        hasher = hashlib.new(algo)
        with open(file_path, "rb") as f:
            while chunk := f.read(8192):
                hasher.update(chunk)
        return hasher.hexdigest()
