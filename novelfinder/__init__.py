from __future__ import annotations

import os
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_LOCAL_FFMPEG_BIN = _ROOT / "tools" / "ffmpeg" / "bin"
if _LOCAL_FFMPEG_BIN.is_dir():
    current = os.environ.get("PATH", "")
    entry = str(_LOCAL_FFMPEG_BIN)
    if entry.casefold() not in [part.casefold() for part in current.split(os.pathsep) if part]:
        os.environ["PATH"] = entry + os.pathsep + current
