"""Loop-safe pagination bookkeeping for chapter indexes."""
from __future__ import annotations
from hashlib import sha256

def page_fingerprint(url: str, body: str) -> str:
    return sha256((url + "\n" + body).encode("utf-8")).hexdigest()

def should_follow(*, seen: set[str], url: str, body: str, new_chapters: int) -> bool:
    fp = page_fingerprint(url, body)
    if fp in seen or new_chapters <= 0:
        return False
    seen.add(fp)
    return True
