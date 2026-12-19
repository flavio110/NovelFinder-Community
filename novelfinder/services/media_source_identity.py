"""Cheap local media identity; no video contents or model imports are read."""
from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any


def media_source_identity(path: Path) -> dict[str, Any]:
    resolved = Path(path).resolve(strict=True)
    info = resolved.stat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError("A origem de mídia não é um arquivo regular.")
    return {
        "schema": "local_media_stat_v1",
        "path": os.path.normcase(str(resolved)),
        "size": int(info.st_size),
        "mtime_ns": int(info.st_mtime_ns),
        "device": int(info.st_dev),
        "file_id": int(info.st_ino),
    }


def require_unchanged_media(path: Path, expected: dict[str, Any]) -> None:
    if media_source_identity(path) != expected:
        raise RuntimeError("A origem do vídeo mudou durante a leitura; o cache não foi validado.")
