from __future__ import annotations

import re
from collections import defaultdict
from typing import Any
from urllib.parse import urlparse

from novelfinder.utils import unique_strings

RANGE_RE = re.compile(
    r"第?\s*(\d{1,5})\s*[~～—–-]\s*(\d{1,5})\s*(?:章|章节|話|话)"
)
SINGLE_RE = re.compile(r"第\s*(\d{1,5})\s*(?:章|話|话)")
CHAPTER_URL_RE = re.compile(
    r"(?:chapter|chap|chapterid|chapter_id)[/_=-]?(\d{1,5})(?:\D|$)",
    flags=re.I,
)


def _source_compilation_ranges(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for source in sources:
        title = str(source.get("title") or "")
        for start, end in RANGE_RE.findall(title):
            output.append(
                {
                    "start": int(start),
                    "end": int(end),
                    "url": source.get("url"),
                    "title": title,
                    "source_kind": source.get("source_kind"),
                }
            )
    return output


def _credible_match(match: dict[str, Any]) -> bool:
    number = match.get("chapter_number")
    if not isinstance(number, int) or number <= 0:
        return False

    source = str(match.get("chapter_number_source") or "")
    if source in {"page_title", "description", "chapter_url", "chapter_heading"}:
        return True

    title_numbers = {int(value) for value in SINGLE_RE.findall(str(match.get("page_title") or ""))}
    if number in title_numbers:
        return True

    url_match = CHAPTER_URL_RE.search(str(match.get("url") or ""))
    return bool(url_match and int(url_match.group(1)) == number)


def estimate_chapter_coverage(
    *,
    result: dict[str, Any],
    chapter_matches: list[dict[str, Any]],
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    scored: dict[int, dict[str, Any]] = defaultdict(
        lambda: {
            "score": 0,
            "matched_terms": [],
            "pages": [],
            "official": False,
            "domains": [],
        }
    )
    rejected_matches: list[dict[str, Any]] = []

    for match in chapter_matches:
        if not _credible_match(match):
            rejected_matches.append(
                {
                    "chapter_number": match.get("chapter_number"),
                    "page_title": match.get("page_title"),
                    "url": match.get("url"),
                    "reason": "O número não aparece em um cabeçalho ou URL de capítulo confiável.",
                }
            )
            continue

        number = int(match["chapter_number"])
        score = int(match.get("score") or 0)
        terms = unique_strings(match.get("matched_terms") or [], limit=20)
        entry = scored[number]
        entry["score"] = max(entry["score"], score)
        entry["matched_terms"] = unique_strings(
            [*entry["matched_terms"], *terms], limit=30
        )
        url = str(match.get("url") or "")
        domain = (urlparse(url).hostname or "").removeprefix("www.")
        entry["domains"] = unique_strings([*entry["domains"], domain], limit=10)
        entry["pages"].append(
            {
                "title": match.get("page_title"),
                "url": url,
                "score": score,
                "number_source": match.get("chapter_number_source"),
            }
        )
        entry["official"] = bool(entry["official"] or match.get("official"))

    ranked = sorted(
        ({"chapter": number, **data} for number, data in scored.items()),
        key=lambda item: (
            int(item["score"]),
            len(item["matched_terms"]),
            len(item["domains"]),
            bool(item["official"]),
        ),
        reverse=True,
    )
    strong = [
        item
        for item in ranked
        if int(item["score"]) >= 36 and len(item["matched_terms"]) >= 2
    ][:6]

    start_chapter: int | None = None
    end_chapter: int | None = None
    possible_chapter: int | None = None
    confidence = 0
    status = "insufficient_evidence"
    method = "no_credible_numeric_chapter_match"

    if strong:
        numbers = sorted(item["chapter"] for item in strong)
        clusters: list[list[int]] = []
        for number in numbers:
            if not clusters or number - clusters[-1][-1] > 18:
                clusters.append([number])
            else:
                clusters[-1].append(number)
        best_cluster = max(
            clusters,
            key=lambda cluster: (
                len(cluster),
                sum(scored[number]["score"] for number in cluster),
            ),
        )

        if len(best_cluster) >= 2:
            start_chapter = min(best_cluster)
            end_chapter = max(best_cluster)
            average_score = sum(scored[n]["score"] for n in best_cluster) / len(best_cluster)
            term_count = len(
                unique_strings(
                    (
                        term
                        for n in best_cluster
                        for term in scored[n]["matched_terms"]
                    ),
                    limit=60,
                )
            )
            domain_count = len(
                unique_strings(
                    (
                        domain
                        for n in best_cluster
                        for domain in scored[n]["domains"]
                    ),
                    limit=30,
                )
            )
            official_bonus = 8 if any(scored[n]["official"] for n in best_cluster) else 0
            confidence = min(
                92,
                int(30 + average_score * 0.30 + term_count * 3 + domain_count * 3 + official_bonus),
            )
            status = "estimated"
            method = "corroborated_chapter_sequence"
        else:
            single = strong[0]
            possible_chapter = int(single["chapter"])
            corroborated = len(single["domains"]) >= 2 or len(single["pages"]) >= 2
            if corroborated or (
                single["official"]
                and int(single["score"]) >= 70
                and len(single["matched_terms"]) >= 3
            ):
                status = "possible_single_chapter"
                method = "single_chapter_candidate"
                confidence = min(62, 30 + int(single["score"] * 0.25) + len(single["matched_terms"]) * 3)
            else:
                status = "single_match_unverified"
                method = "single_uncorroborated_chapter_page"
                confidence = min(38, 15 + int(single["score"] * 0.20))

    compilation_ranges = _source_compilation_ranges(sources)
    claimed_end = max((item["end"] for item in compilation_ranges), default=None)
    if status == "insufficient_evidence" and compilation_ranges:
        status = "adaptation_range_only"
        method = "adaptation_title_claim"
        confidence = 30

    evidence: list[str] = []
    for item in strong[:5]:
        evidence.append(
            f"Capítulo candidato {item['chapter']}: força {item['score']}; "
            + ", ".join(item["matched_terms"][:6])
        )
    if compilation_ranges:
        evidence.append(
            "Faixas anunciadas em títulos de adaptação: "
            + ", ".join(f"{item['start']}–{item['end']}" for item in compilation_ranges[:5])
        )

    output = {
        "status": status,
        "method": method,
        "estimated_start_chapter": start_chapter,
        "estimated_end_chapter": end_chapter,
        "possible_chapter": possible_chapter,
        "confidence": confidence,
        "adaptation_claimed_end_chapter": claimed_end,
        "adaptation_claimed_ranges": compilation_ranges,
        "evidence": evidence,
        "matched_chapters": strong,
        "rejected_matches": rejected_matches,
        "disclaimer": (
            "A faixa só é estimada quando há capítulos próximos corroborados. "
            "Uma página de índice, um capítulo isolado ou uma compilação anunciada "
            "no título do vídeo não prova a cobertura integral da adaptação."
        ),
    }

    correspondence = result.setdefault("correspondence", {})
    for key in ("approximate_chapter", "chapter_confidence", "estimated_end_chapter"):
        correspondence.pop(key, None)
    if status == "insufficient_evidence":
        for key in ("chapter_match_candidates", "chapter_match_status", "chapter_note"):
            correspondence.pop(key, None)

    if status == "estimated" and end_chapter is not None:
        correspondence["approximate_chapter"] = f"Capítulos {start_chapter}–{end_chapter}"
        correspondence["chapter_confidence"] = confidence
        correspondence["estimated_end_chapter"] = end_chapter
    elif possible_chapter is not None:
        correspondence["possible_chapter"] = possible_chapter
        correspondence["possible_chapter_confidence"] = confidence
    else:
        correspondence.pop("possible_chapter", None)
        correspondence.pop("possible_chapter_confidence", None)

    if claimed_end is not None:
        correspondence["adaptation_claimed_end_chapter"] = claimed_end

    result["chapter_analysis"] = output
    return output
