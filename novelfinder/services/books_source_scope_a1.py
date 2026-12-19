"""Keep chapter candidates inside the authorized work and outside index pages."""
from __future__ import annotations

import re
from urllib.parse import urlparse

_INDEX_PARTS = {"dir", "directory", "catalog", "catalogue", "chapters", "toc", "list"}


def candidate_matches(*, source_url: str, candidate_url: str, candidate_title: str, chapter_number: int) -> bool:
    source = urlparse(source_url); candidate = urlparse(candidate_url)
    if (source.hostname or "").casefold() != (candidate.hostname or "").casefold():
        return False
    candidate_parts = {part.casefold() for part in candidate.path.strip("/").split("/") if part}
    if candidate_parts & _INDEX_PARTS:
        return False
    work_ids = re.findall(r"\d{4,}", source.path)
    if work_ids and not any(work_id in candidate.path for work_id in work_ids):
        return False
    number = str(int(chapter_number))
    combined = candidate.path + " " + candidate.query + " " + candidate_title
    return bool(re.search(rf"(?<!\d){re.escape(number)}(?!\d)", combined))
