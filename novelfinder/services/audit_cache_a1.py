"""Small SHA-based audit cache to avoid rereading unchanged files."""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
import json
from datetime import datetime, timezone

def file_sha256(path: str | Path) -> str:
    return sha256(Path(path).read_bytes()).hexdigest()

def reusable(entry: dict, path: str | Path) -> bool:
    return entry.get("path") == str(path) and entry.get("sha256") == file_sha256(path)

def make_entry(path: str | Path, result: str, symbols: list[str] | None = None) -> dict:
    return {"path": str(path), "sha256": file_sha256(path), "last_audited": datetime.now(timezone.utc).isoformat(), "symbols": symbols or [], "result": result}

def save_entry(path: str | Path, entry: dict) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
