from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from novelfinder.services.universal_cross_system_active_controller_a112042 import active_domain_control

import hashlib
import re
import time
import unicodedata
from collections import Counter
from typing import Any, Iterable


RESEARCH_BRAIN_VERSION = policy_site_value('legacy.novelfinder.services.research_brain.RESEARCH_BRAIN_VERSION.L12', 'site_424ca66d0afc1950a658b524')
_SPACE_RE = re.compile(r"\s+")
_HAN_RE = re.compile(r"[\u3400-\u9fff]")


def _clean(value: Any, maximum: int = 1200) -> str:
    return _SPACE_RE.sub(" ", str(value or "")).strip()[:maximum]


def _normal(value: Any) -> str:
    return _clean(unicodedata.normalize("NFKC", str(value or "")), 3000).casefold()


def _unique(values: Iterable[Any], maximum: int) -> list[str]:
    output: list[str] = []
    seen: set[str] = set()
    for value in values:
        if isinstance(value, dict):
            value = value.get("name") or value.get("title") or value.get("text") or ""
        text = _clean(value)
        key = _normal(text)
        if not text or not key or key in seen:
            continue
        seen.add(key)
        output.append(text)
        if len(output) >= maximum:
            break
    return output


def dossier_terms(dossier: dict[str, Any], *, maximum: int = 180) -> list[str]:
    values: list[Any] = []
    for field in (
        "characters", "relationships", "locations", "organizations",
        "techniques_powers_items", "systems", "chronology", "unique_phrases",
        "observed_facts", "ocr_clues",
    ):
        values.extend(dossier.get(field) or [])
    tokens: list[str] = []
    for value in values:
        text = _clean(value, 800)
        if not text:
            continue
        if _HAN_RE.search(text):
            tokens.extend(re.findall(r"[\u3400-\u9fff]{2,14}", text))
        tokens.extend(re.findall(r"[\wÀ-ÿ-]{4,}", text, flags=re.UNICODE))
    frequent = Counter(_normal(item) for item in tokens if _normal(item))
    return [item for item, _ in frequent.most_common(maximum)]


def build_video_evidence_dossier(
    *,
    transcript: str,
    ocr_records: list[dict[str, Any]],
    chunk_analyses: list[dict[str, Any]],
    video: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Join every local clue before any external research is planned."""
    fields = {
        "characters": 40,
        "relationships": 40,
        "locations": 32,
        "organizations": 32,
        "techniques_powers_items": 48,
        "systems": 30,
        "chronology": 50,
        "unique_phrases": 50,
        "observed_facts": 60,
    }
    collected: dict[str, list[Any]] = {key: [] for key in fields}
    languages: list[Any] = []
    degraded = 0
    for analysis in chunk_analyses:
        if not isinstance(analysis, dict):
            continue
        degraded += int(bool(analysis.get("_degraded")))
        for field in fields:
            collected[field].extend(analysis.get(field) or [])
        languages.extend(analysis.get("languages_detected") or [])
    ocr_values: list[str] = []
    for item in ocr_records:
        if not isinstance(item, dict):
            continue
        ocr_values.extend(
            str(value or "")
            for value in (
                item.get("text"), item.get("easyocr_text"), item.get("paddleocr_text"),
                *(item.get("alternatives") or []),
            )
        )
    dossier: dict[str, Any] = {
        "version": RESEARCH_BRAIN_VERSION,
        "created_at_unix": time.time(),
        "video": dict(video or {}),
        "source_statistics": {
            "transcript_characters": len(str(transcript or "")),
            "transcript_lines": len([line for line in str(transcript or "").splitlines() if line.strip()]),
            "ocr_records": len(ocr_records),
            "analysis_chunks": len(chunk_analyses),
            "degraded_chunks": degraded,
        },
        "ocr_clues": _unique(ocr_values, 50),
        "languages_detected": _unique(languages, 12),
    }
    for field, maximum in fields.items():
        dossier[field] = _unique(collected[field], maximum)
    terms = dossier_terms(dossier)
    dossier["fingerprint_terms"] = terms
    fingerprint_payload = "|".join(sorted(terms[:120]))
    dossier["fingerprint"] = hashlib.sha256(fingerprint_payload.encode("utf-8")).hexdigest()
    dossier["evidence_count"] = sum(
        len(dossier.get(field) or []) for field in (*fields, "ocr_clues")
    )
    return dossier


@active_domain_control("research")
def build_explainable_research_plan(
    *,
    dossier: dict[str, Any],
    base_queries: Iterable[str],
    memory_queries: Iterable[str] | None = None,
    maximum: int = 60,
) -> dict[str, Any]:
    memory_keys = {_normal(item) for item in (memory_queries or []) if _clean(item)}
    evidence = {
        "personagens": dossier.get("characters") or [],
        "lugares": dossier.get("locations") or [],
        "organizações": dossier.get("organizations") or [],
        "itens/poderes": dossier.get("techniques_powers_items") or [],
        "frases raras": dossier.get("unique_phrases") or [],
        "OCR": dossier.get("ocr_clues") or [],
    }
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    candidates = [*(memory_queries or []), *base_queries]
    for query in candidates:
        clean_query = _clean(query, 500)
        key = _normal(clean_query)
        if not clean_query or key in seen:
            continue
        seen.add(key)
        matched: list[str] = []
        sources: list[str] = []
        for source, values in evidence.items():
            for value in values:
                clean_value = _clean(value, 240)
                if clean_value and (_normal(clean_value) in key or any(
                    token in key for token in dossier_terms({"observed_facts": [clean_value]}, maximum=8)
                )):
                    matched.append(clean_value)
                    sources.append(source)
                    break
        learned = key in memory_keys
        kind = "memória_aprendida" if learned else (
            "entidades_cruzadas" if len(set(sources)) >= 2 else
            "frase_rara" if "frases raras" in sources else
            "plataforma_oficial" if "site:" in key else "descoberta"
        )
        priority = 100 if learned else 76 + min(18, len(set(sources)) * 6)
        output.append(
            {
                "query": clean_query,
                "kind": kind,
                "priority": priority,
                "why": (
                    "Esta consulta funcionou em um caso local semelhante."
                    if learned else
                    "Cruza pistas independentes do vídeo para reduzir resultados genéricos."
                    if len(set(sources)) >= 2 else
                    "Procura a pista local mais específica disponível."
                ),
                "evidence": _unique(matched, 4),
                "evidence_sources": sorted(set(sources)),
                "expected_target": "página da obra, sinopse, capítulo ou catálogo que confirme as pistas",
                "learned_from_memory": learned,
            }
        )
        if len(output) >= max(1, int(maximum)):
            break
    output.sort(key=lambda item: (-int(item["priority"]), item["query"]))
    return {
        "version": RESEARCH_BRAIN_VERSION,
        "dossier_fingerprint": dossier.get("fingerprint"),
        "created_at_unix": time.time(),
        "strategy": "evidência local → memória verificada → pesquisa externa adaptativa",
        "query_count": len(output),
        "queries": output,
    }
