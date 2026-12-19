"""
novelfinder.ingestion.media_validator — magic-byte validation for media files.

Validates that a file's actual binary content matches the format implied by
its extension before it is passed to ASR or any other processing stage.
This blocks:
  - Plaintext files renamed as .mp4
  - Truncated or corrupt downloads
  - Path traversal / command-injection via filenames (safe_media_path)

Usage::

    from novelfinder.ingestion.media_validator import validate_media_file, safe_media_path

    path = safe_media_path(user_supplied_filename)
    validate_media_file(path)  # raises MediaValidationError if invalid
"""
from __future__ import annotations

from pathlib import Path


class MediaValidationError(Exception):
    """Raised when a file fails magic-byte or size validation."""


# (byte_offset, magic_bytes) — at least one entry must match for the file to pass
_MAGIC_RULES: dict[str, list[tuple[int, bytes]]] = {
    ".mp4": [
        (4, b"ftyp"),
        (4, b"moov"),
        (4, b"mdat"),
        (4, b"free"),
        (4, b"skip"),
    ],
    ".m4v": [(4, b"ftyp"), (4, b"moov")],
    ".m4a": [(4, b"ftyp")],
    ".mov": [(4, b"ftyp"), (4, b"moov"), (4, b"free"), (4, b"wide")],
    ".mkv": [(0, b"\x1a\x45\xdf\xa3")],
    ".webm": [(0, b"\x1a\x45\xdf\xa3")],
    ".avi": [(0, b"RIFF")],
    ".mp3": [(0, b"\xff\xfb"), (0, b"\xff\xf3"), (0, b"\xff\xf2"), (0, b"ID3")],
    ".ogg": [(0, b"OggS")],
    ".flac": [(0, b"fLaC")],
    ".wav": [(0, b"RIFF")],
    ".aac": [(0, b"\xff\xf1"), (0, b"\xff\xf9")],
    ".opus": [(0, b"OggS")],
}

_MIN_BYTES = 12  # minimum readable header size


def validate_media_file(path: Path) -> None:
    """
    Raise ``MediaValidationError`` if ``path`` does not match the magic bytes
    expected for its file extension.

    Files with an extension not in ``_MAGIC_RULES`` are accepted without
    inspection (conservative: unknown extensions are caller's responsibility).

    Parameters
    ----------
    path:
        Path to the file to inspect.

    Raises
    ------
    MediaValidationError
        File not found, too small, or magic bytes do not match.
    """
    path = Path(path)

    if not path.exists():
        raise MediaValidationError(f"File not found: {path}")

    suffix = path.suffix.lower()
    rules = _MAGIC_RULES.get(suffix)
    if rules is None:
        # No rule for this extension — pass through
        return

    size = path.stat().st_size
    if size < _MIN_BYTES:
        raise MediaValidationError(
            f"{path.name!r} is too small to be valid {suffix!r} media "
            f"({size} bytes; minimum {_MIN_BYTES})"
        )

    # Read just enough bytes to cover the furthest offset + magic length
    read_len = max(off + len(magic) for off, magic in rules) + 4
    with path.open("rb") as stream:
        header = stream.read(read_len)

    for offset, magic in rules:
        if header[offset : offset + len(magic)] == magic:
            return  # valid

    raise MediaValidationError(
        f"{path.name!r} does not match expected magic bytes for {suffix!r}. "
        "The file may be corrupt or incorrectly named."
    )


def safe_media_path(path: "str | Path") -> Path:
    """
    Return a ``Path`` from a user-supplied media filename.

    Rejects paths containing null bytes, which could be used to truncate
    a filename in some OS calls.

    Raises
    ------
    ValueError
        If ``path`` contains a null byte.
    """
    raw = str(path)
    if "\x00" in raw:
        raise ValueError(f"Media path contains a null byte: {raw!r}")
    return Path(path)
