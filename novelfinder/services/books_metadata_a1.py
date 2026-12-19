"""Deterministic metadata extraction from an already fetched page."""
from __future__ import annotations
import re

def extract_metadata(html: str, url: str = "") -> dict[str, str]:
    title = ""
    m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)', html, re.I)
    if m: title = m.group(1).strip()
    if not title:
        m = re.search(r'<title[^>]*>(.*?)</title>', html, re.I | re.S)
        title = re.sub(r'\s+', ' ', m.group(1)).strip() if m else ""
    author = ""
    m = re.search(r'<meta[^>]+(?:name|property)=["\'](?:author|book:author)["\'][^>]+content=["\']([^"\']+)', html, re.I)
    if m: author = m.group(1).strip()
    return {"title": title, "author": author, "source_url": url}
