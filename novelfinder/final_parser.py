from __future__ import annotations

import re
from typing import Any

from novelfinder.utils import unique_strings


SCALAR_TAGS = {
    "IDENTIFIED",
    "CONFIDENCE",
    "ORIGINAL_NAME",
    "CHINESE_NAME",
    "ENGLISH_NAME",
    "PORTUGUESE_NAME",
    "AUTHOR",
    "OFFICIAL_PLATFORM",
    "PUBLISHER",
    "YEAR",
    "STATUS",
    "CHAPTER_COUNT",
    "APPROXIMATE_CHAPTER",
    "VOLUME",
    "ARC",
    "EVENT",
}

LIST_TAGS = {
    "GENRES",
    "TAGS",
    "ADAPTATIONS",
    "OBSERVED_EVIDENCE",
    "OBSERVATED_EVIDENCE",
    "OBSERVATION_EVIDENCE",
    "OBSERVATION_EVIDENCES",
    "OBSERVING_EVIDENCE",
    "OBSERVING_EVIDENCES",
    "SOURCE_SUPPORTED_FACTS",
    "INFERENCES",
    "CONFLICTS_OR_GAPS",
    "CHARACTERS",
    "RELATIONSHIPS",
    "LOCATIONS",
    "ORGANIZATIONS",
    "TECHNIQUES_POWERS_ITEMS",
    "SYSTEMS",
    "CHRONOLOGY",
    "OFFICIAL_READING",
    "LEGAL_ALTERNATIVES",
    "TOP_CANDIDATES",
}

ALL_TAGS = SCALAR_TAGS | LIST_TAGS | {"TECHNICAL_SUMMARY"}


def _clean(value: str) -> str:
    value = value.strip()
    value = re.sub(r"^[-*•]\s*", "", value)
    return value.strip()


def _split_simple_list(value: str) -> list[str]:
    value = _clean(value)
    if not value:
        return []
    if "\n" in value:
        parts = value.splitlines()
    else:
        parts = re.split(r"\s*(?:;|；|\|)\s*", value)
    return unique_strings((_clean(item) for item in parts), limit=50)


def _parse_bool(value: str) -> bool:
    normalized = _clean(value).casefold()
    return normalized in {"yes", "sim", "true", "1", "confirmed", "confirmada"}


def _parse_confidence(value: str) -> int:
    match = re.search(r"\d{1,3}", value or "")
    if not match:
        return 0
    return max(0, min(int(match.group(0)), 100))


def _extract_sections(text: str) -> dict[str, str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return {}

    tag_pattern = "|".join(sorted((re.escape(tag) for tag in ALL_TAGS), key=len, reverse=True))
    pattern = re.compile(
        rf"(?im)^\s*(?:\[)?({tag_pattern})(?:\])?\s*:\s*"
    )

    matches = list(pattern.finditer(normalized))
    sections: dict[str, str] = {}

    for index, match in enumerate(matches):
        tag = match.group(1).upper()
        tag = {
            "OBSERVATED_EVIDENCE": "OBSERVED_EVIDENCE",
            "OBSERVATION_EVIDENCE": "OBSERVED_EVIDENCE",
            "OBSERVATION_EVIDENCES": "OBSERVED_EVIDENCE",
            "OBSERVING_EVIDENCE": "OBSERVED_EVIDENCE",
            "OBSERVING_EVIDENCES": "OBSERVED_EVIDENCE",
        }.get(tag, tag)
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(normalized)
        value = normalized[start:end].strip()
        if value:
            sections[tag] = value

    return sections


def _parse_candidates(value: str) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []

    for raw_line in value.splitlines():
        line = _clean(raw_line)
        if not line:
            continue

        parts = [item.strip() for item in line.split("|")]
        name = parts[0] if parts else ""
        compatibility = _parse_confidence(parts[1]) if len(parts) > 1 else 0
        reason = parts[2] if len(parts) > 2 else ""
        matching = _split_simple_list(parts[3]) if len(parts) > 3 else []
        differences = _split_simple_list(parts[4]) if len(parts) > 4 else []

        if name:
            output.append(
                {
                    "name": name,
                    "compatibility": compatibility,
                    "matching_points": matching,
                    "differences": differences,
                    "reason": reason,
                }
            )

        if len(output) >= 10:
            break

    return output


def parse_tagged_final_report(
    text: str,
    *,
    fallback_evidence: list[str] | None = None,
) -> dict[str, Any]:
    sections = _extract_sections(text)

    technical_summary = sections.get("TECHNICAL_SUMMARY", "").strip()
    if not technical_summary:
        technical_summary = text.strip()[:6000]

    result = {
        "identified": _parse_bool(sections.get("IDENTIFIED", "")),
        "confidence": _parse_confidence(sections.get("CONFIDENCE", "")),
        "identification": {
            "original_name": _clean(sections.get("ORIGINAL_NAME", "")),
            "chinese_name": _clean(sections.get("CHINESE_NAME", "")),
            "english_name": _clean(sections.get("ENGLISH_NAME", "")),
            "portuguese_name": _clean(sections.get("PORTUGUESE_NAME", "")),
            "author": _clean(sections.get("AUTHOR", "")),
            "official_platform": _clean(sections.get("OFFICIAL_PLATFORM", "")),
            "publisher": _clean(sections.get("PUBLISHER", "")),
            "year": _clean(sections.get("YEAR", "")),
            "status": _clean(sections.get("STATUS", "")),
            "chapter_count": _clean(sections.get("CHAPTER_COUNT", "")),
            "genres": _split_simple_list(sections.get("GENRES", "")),
            "tags": _split_simple_list(sections.get("TAGS", "")),
            "adaptations": _split_simple_list(sections.get("ADAPTATIONS", "")),
        },
        "correspondence": {
            "approximate_chapter": _clean(
                sections.get("APPROXIMATE_CHAPTER", "")
            ),
            "volume": _clean(sections.get("VOLUME", "")),
            "arc": _clean(sections.get("ARC", "")),
            "event": _clean(sections.get("EVENT", "")),
        },
        "observed_evidence": _split_simple_list(
            sections.get("OBSERVED_EVIDENCE", "")
        ),
        "source_supported_facts": _split_simple_list(
            sections.get("SOURCE_SUPPORTED_FACTS", "")
        ),
        "inferences": _split_simple_list(sections.get("INFERENCES", "")),
        "conflicts_or_gaps": _split_simple_list(
            sections.get("CONFLICTS_OR_GAPS", "")
        ),
        "top_candidates": _parse_candidates(
            sections.get("TOP_CANDIDATES", "")
        ),
        "entities": {
            "characters": _split_simple_list(sections.get("CHARACTERS", "")),
            "relationships": _split_simple_list(
                sections.get("RELATIONSHIPS", "")
            ),
            "locations": _split_simple_list(sections.get("LOCATIONS", "")),
            "organizations": _split_simple_list(
                sections.get("ORGANIZATIONS", "")
            ),
            "techniques_powers_items": _split_simple_list(
                sections.get("TECHNIQUES_POWERS_ITEMS", "")
            ),
            "systems": _split_simple_list(sections.get("SYSTEMS", "")),
            "chronology": _split_simple_list(sections.get("CHRONOLOGY", "")),
        },
        "where_to_read": {
            "official": _split_simple_list(
                sections.get("OFFICIAL_READING", "")
            ),
            "legal_alternatives": _split_simple_list(
                sections.get("LEGAL_ALTERNATIVES", "")
            ),
        },
        "technical_summary": technical_summary,
        "_raw_final_text": text.strip(),
        "_final_mode": "tagged_text",
    }

    if not result["observed_evidence"] and fallback_evidence:
        result["observed_evidence"] = unique_strings(
            fallback_evidence,
            limit=15,
        )

    # Segurança: sem nome e sem candidato, não aceite "identified=true".
    identification = result["identification"]
    has_name = any(
        identification.get(key)
        for key in (
            "original_name",
            "chinese_name",
            "english_name",
            "portuguese_name",
        )
    )
    if result["identified"] and not has_name:
        result["identified"] = False
        result["confidence"] = min(result["confidence"], 39)
        result["conflicts_or_gaps"].append(
            "O modelo marcou a obra como identificada, mas não forneceu um nome."
        )

    # Sem fatos apoiados por fontes, limite uma afirmação excessivamente forte.
    if result["identified"] and not result["source_supported_facts"]:
        result["confidence"] = min(result["confidence"], 79)
        result["conflicts_or_gaps"].append(
            "Não foram fornecidos fatos confirmados por fontes para sustentar confiança alta."
        )

    result["conflicts_or_gaps"] = unique_strings(
        result["conflicts_or_gaps"],
        limit=15,
    )
    return result
