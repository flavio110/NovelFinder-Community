"""'Criar backup limpo' — a diagnostics-only ZIP the user can attach to a
support request. It never includes video/audio content, credentials, or
biometric voice samples: only logs, diagnostic reports, redacted policy
config, and an environment snapshot, so a maintainer can see what happened
without receiving anything private.
"""
from __future__ import annotations

import json
import platform
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from novelfinder.release import DISPLAY_VERSION, VERSION

# Only these data/ subfolders are diagnostic (logs, doctor/economic reports,
# non-secret policy toggles); everything else under data/ is either user
# content (analyses/ videos, novelvoice/ voice samples), private business
# data, or credentials, and must never leave the machine in this ZIP.
_INCLUDED_DATA_DIRS = ("diagnostics", "logs", "config")
_EXCLUDED_NAME_MARKERS = ("credential", "cookie", "token", "secret", "api_key", "oauth", "client_secret")
_EXCLUDED_SUFFIXES = {
    ".mp4", ".mkv", ".webm", ".avi", ".mov", ".wav", ".mp3", ".flac", ".m4a", ".ogg", ".opus",
    ".jpg", ".jpeg", ".png", ".gif", ".bmp",
}
_MAX_TEXT_FILE_BYTES = 4 * 1024 * 1024  # a single runaway log should not blow up the bundle


def _is_excluded(path: Path) -> str:
    lowered = path.name.casefold()
    if path.suffix.casefold() in _EXCLUDED_SUFFIXES:
        return "extensão de mídia"
    for marker in _EXCLUDED_NAME_MARKERS:
        if marker in lowered:
            return f"nome sugere segredo ({marker})"
    return ""


def _tool_version(*command: str) -> str:
    try:
        completed = subprocess.run(list(command), capture_output=True, text=True, timeout=8)
        output = (completed.stdout or completed.stderr or "").strip().splitlines()
        return output[0][:200] if output else ""
    except Exception as exc:
        return f"indisponível: {exc}"[:200]


def _environment_snapshot(project_root: Path) -> dict[str, Any]:
    git_commit = ""
    try:
        completed = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=8,
        )
        if completed.returncode == 0:
            git_commit = completed.stdout.strip()
    except Exception:
        git_commit = ""
    return {
        "novelfinder_version": VERSION,
        "novelfinder_display_version": DISPLAY_VERSION,
        "git_commit": git_commit,
        "python_version": sys.version.replace("\n", " "),
        "platform": platform.platform(),
        "processor": platform.processor(),
        "ffmpeg_version": _tool_version(str(project_root / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe") if (project_root / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe").is_file() else "ffmpeg", "-version"),
        "yt_dlp_version": _tool_version(str(project_root / "venv" / "Scripts" / "yt-dlp.exe") if (project_root / "venv" / "Scripts" / "yt-dlp.exe").is_file() else "yt-dlp", "--version"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def _iter_diagnostic_files(data_dir: Path) -> list[tuple[Path, str]]:
    """(absolute path, arcname) pairs for every included, non-excluded file."""
    entries: list[tuple[Path, str]] = []
    for folder_name in _INCLUDED_DATA_DIRS:
        folder = data_dir / folder_name
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            if not path.is_file():
                continue
            reason = _is_excluded(path)
            if reason:
                continue
            arcname = str(Path("data") / path.relative_to(data_dir))
            entries.append((path, arcname))
    return entries


def create_clean_support_backup(project_root: Path | str) -> dict[str, Any]:
    """Zip diagnostics/logs/config plus an environment snapshot into
    data/support_backups/. Returns {"path", "size_bytes", "file_count",
    "included_dirs", "excluded_count", "created_at"}; raises if nothing at
    all could be collected (an empty ZIP would not help support anyway)."""
    project_root = Path(project_root).resolve()
    data_dir = project_root / "data"
    backups_dir = data_dir / "support_backups"
    backups_dir.mkdir(parents=True, exist_ok=True)

    all_candidates: list[Path] = []
    for folder_name in _INCLUDED_DATA_DIRS:
        folder = data_dir / folder_name
        if folder.is_dir():
            all_candidates.extend(path for path in folder.rglob("*") if path.is_file())
    excluded_count = sum(1 for path in all_candidates if _is_excluded(path))
    entries = _iter_diagnostic_files(data_dir)

    environment = _environment_snapshot(project_root)
    manifest = {
        "novelfinder_support_backup_version": "1.0.2-dev-1",
        "created_at": environment["generated_at"],
        "included_dirs": list(_INCLUDED_DATA_DIRS),
        "file_count": len(entries),
        "excluded_count": excluded_count,
        "excluded_reason": "credenciais, cookies, vídeos/áudio/imagens e amostras de voz nunca entram neste backup",
        "files": [arcname for _, arcname in entries],
    }
    if not entries and not environment:
        raise RuntimeError("Nada para incluir no backup: nenhum diagnóstico encontrado ainda.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    zip_path = backups_dir / f"novelfinder_support_backup_{stamp}.zip"
    tmp_path = zip_path.with_suffix(".zip.tmp")
    tmp_path.unlink(missing_ok=True)
    with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        archive.writestr("environment.json", json.dumps(environment, ensure_ascii=False, indent=2))
        for path, arcname in entries:
            try:
                if path.stat().st_size > _MAX_TEXT_FILE_BYTES:
                    archive.writestr(arcname + ".truncated.txt", path.read_bytes()[-_MAX_TEXT_FILE_BYTES:])
                else:
                    archive.write(path, arcname)
            except OSError as exc:
                archive.writestr(arcname + ".read_error.txt", f"Não foi possível ler este arquivo: {exc}")
    tmp_path.replace(zip_path)

    # Keep only the 5 most recent support backups; old ones only take up disk.
    existing = sorted(backups_dir.glob("novelfinder_support_backup_*.zip"), key=lambda item: item.stat().st_mtime)
    for stale in existing[:-5]:
        stale.unlink(missing_ok=True)

    return {
        "path": str(zip_path),
        "size_bytes": zip_path.stat().st_size,
        "file_count": len(entries),
        "excluded_count": excluded_count,
        "included_dirs": list(_INCLUDED_DATA_DIRS),
        "created_at": environment["generated_at"],
    }
