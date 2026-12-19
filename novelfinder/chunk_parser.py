from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import re
from typing import Any

from novelfinder.utils import unique_strings


TAGS = {
    "FACTS",
    "CHARACTERS",
    "RELATIONSHIPS",
    "LOCATIONS",
    "ORGANIZATIONS",
    "TECHNIQUES_POWERS_ITEMS",
    "SYSTEMS",
    "CHRONOLOGY",
    "UNIQUE_PHRASES",
    "LANGUAGES",
    "SEARCH_QUERIES",
}


def _sections(text: str) -> dict[str, str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    pattern = re.compile(
        r"(?im)^\s*(?:\[)?("
        + "|".join(sorted(TAGS, key=len, reverse=True))
        + r")(?:\])?\s*:\s*"
    )
    matches = list(pattern.finditer(normalized))
    output: dict[str, str] = {}

    for index, match in enumerate(matches):
        start = match.end()
        end = (
            matches[index + 1].start()
            if index + 1 < len(matches)
            else len(normalized)
        )
        output[match.group(1).upper()] = normalized[start:end].strip()

    return output


def _list(value: str, limit: int = policy_site_value('legacy.novelfinder.chunk_parser._list.limit.L46', 'site_a6a5bd3874cb7a74166229e6')) -> list[str]:
    values: list[str] = []
    for line in value.splitlines():
        line = re.sub(r"^\s*[-*•]\s*", "", line).strip()
        if not line:
            continue
        if ";" in line and len(value.splitlines()) <= 1:
            values.extend(item.strip() for item in line.split(";"))
        else:
            values.append(line)
    return unique_strings(values, limit=limit)


def _characters(value: str) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for line in _list(value, limit=15):
        parts = [item.strip() for item in line.split("|")]
        name = parts[0] if parts else ""
        if not name:
            continue
        output.append(
            {
                "name": name,
                "aliases": _list(parts[1], 4) if len(parts) > 1 else [],
                "role": parts[2] if len(parts) > 2 else "",
                "evidence": parts[3] if len(parts) > 3 else "",
            }
        )
    return output


def parse_tagged_chunk(text: str) -> dict[str, Any]:
    values = _sections(text)
    return {
        "observed_facts": _list(values.get("FACTS", ""), 12),
        "characters": _characters(values.get("CHARACTERS", "")),
        "relationships": _list(values.get("RELATIONSHIPS", ""), 12),
        "locations": _list(values.get("LOCATIONS", ""), 12),
        "organizations": _list(values.get("ORGANIZATIONS", ""), 12),
        "techniques_powers_items": _list(
            values.get("TECHNIQUES_POWERS_ITEMS", ""),
            12,
        ),
        "systems": _list(values.get("SYSTEMS", ""), 10),
        "chronology": _list(values.get("CHRONOLOGY", ""), 12),
        "unique_phrases": _list(values.get("UNIQUE_PHRASES", ""), 10),
        "languages_detected": _list(values.get("LANGUAGES", ""), 6),
        "search_queries": _list(values.get("SEARCH_QUERIES", ""), 12),
        "_chunk_mode": "tagged_text",
        "_raw_chunk_text": text[:12000],
    }
