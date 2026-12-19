from __future__ import annotations

"""A1.12.0.4.5 canonical operators promoted from proven MathIR duplicates."""

import hashlib

VERSION = "A1.12.0.4.5"

def file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

__all__ = ["file_sha256"]
