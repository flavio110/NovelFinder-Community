from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import json
import re
from typing import Any


ADULT_METADATA_VERSION = "1.0.0"
CATALOG_ID_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2,10}[-_][0-9]{2,7})(?![A-Za-z0-9])")

_AGE_OR_CONSENT_REVIEW_MARKERS = (
    "menor de idade", "idade incerta", "criança", "crianca", "adolescente",
    "underage", "minor ", "child ", "schoolgirl", "schoolboy",
    "未成年", "儿童", "兒童", "小女孩", "小男孩",
    "estupro", "rape", "forced sex", "sem consentimento", "coerção", "coercao",
    "tráfico sexual", "trafico sexual", "sexual trafficking", "强奸", "強姦",
)


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value or "")


def extract_adult_catalog_ids(value: Any, *, maximum: int = 24) -> list[str]:
    output: list[str] = []
    for match in CATALOG_ID_RE.finditer(_text(value)):
        identifier = match.group(1).replace("_", "-").upper()
        if identifier not in output:
            output.append(identifier)
        if len(output) >= max(0, int(maximum)):
            break
    return output


def classify_adult_metadata_reference(value: Any) -> dict[str, Any]:
    source = " ".join(_text(value).split()).strip()
    folded = source.casefold()
    identifiers = extract_adult_catalog_ids(source)
    review_markers = [
        marker
        for marker in _AGE_OR_CONSENT_REVIEW_MARKERS
        if marker.casefold() in folded
    ]
    return {
        "version": ADULT_METADATA_VERSION,
        "catalog_ids": identifiers,
        # A title, URL or code is metadata. It is not evidence of illegal content.
        "metadata_lookup_allowed": bool(identifiers),
        "classification": "catalog_metadata" if identifiers else "unclassified",
        "requires_adult_age_and_consent_verification": bool(review_markers),
        "review_markers": review_markers,
        "explicit_content_training_approved": False,
        "reason": (
            "Código de catálogo pode ser identificado; promoção para treinamento exige "
            "fontes que confirmem adultos e consentimento."
            if identifiers
            else "Nenhum código de catálogo adulto reconhecido."
        ),
    }


def adult_catalog_metadata_queries(value: Any, *, maximum: int = 8) -> list[str]:
    """Build metadata-only lookups; never ask for copies or explicit scene detail."""
    output: list[str] = []
    for identifier in extract_adult_catalog_ids(value):
        for suffix in (
            "title cast studio release date metadata",
            "作品情報 出演者 発売日 メーカー",
            "título elenco estúdio data de lançamento",
        ):
            query = f'"{identifier}" {suffix}'
            if query not in output:
                output.append(query)
            if len(output) >= max(0, int(maximum)):
                return output
    return output
