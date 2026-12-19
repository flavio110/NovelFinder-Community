from __future__ import annotations

import unicodedata
from pathlib import Path
from typing import Iterable


def _decode_batch(data: bytes) -> str:
    for encoding in (
        "utf-8-sig",
        "utf-8",
        "cp1252",
        "cp850",
    ):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def _ascii_batch_text(text: str) -> str:
    if "\n" not in text and "\\n" in text:
        text = text.replace("\\r\\n", "\n").replace("\\n", "\n")
    value = unicodedata.normalize("NFKD", text)
    value = value.encode(
        "ascii",
        errors="ignore",
    ).decode("ascii")
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    return value.replace("\n", "\r\n")


def normalize_batch_file(path: Path) -> bool:
    original = path.read_bytes()
    text = _decode_batch(original)
    normalized = _ascii_batch_text(text).encode("ascii")
    if original == normalized:
        return False
    path.write_bytes(normalized)
    return True


def normalize_batch_tree(
    root: Path,
    *,
    exclude_names: Iterable[str] = (),
) -> list[str]:
    excluded = {
        str(name).casefold()
        for name in exclude_names
    }
    changed: list[str] = []
    for path in sorted(root.rglob("*")):
        if (
            not path.is_file()
            or path.suffix.casefold()
            not in {".bat", ".cmd"}
            or path.name.casefold() in excluded
        ):
            continue
        if normalize_batch_file(path):
            changed.append(str(path.relative_to(root)))
    return changed


def validate_windows_batch(path: Path) -> list[str]:
    errors: list[str] = []
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        errors.append("possui BOM UTF-8")
    if any(byte >= 128 for byte in data):
        errors.append("possui bytes nao ASCII")
    if b"\n" in data and b"\r\n" not in data:
        errors.append("usa LF sem CRLF")
    first = data.splitlines()[0] if data else b""
    if first.lower() not in {
        b"@echo off",
        b"@call",
    }:
        errors.append(
            "primeira linha nao e um comando CMD valido"
        )
    return errors
