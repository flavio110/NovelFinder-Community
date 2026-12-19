"""Chinese text helpers shared by search, OCR and candidate verification.

Simplified/Traditional variants come from OpenCC when it is installed (the
UI reports it through opencc_available()); without it the helpers still
normalize width, wrapping punctuation and ASR/OCR spacing, they just cannot
produce the other script.
"""
from __future__ import annotations

import importlib.util
import re
import unicodedata
from functools import lru_cache
from typing import Any, Iterable, Optional

_HAN_RE = re.compile(r"[㐀-鿿]")
_LIST_MARKER_RE = re.compile(r"^(?:[-*•·]|\d+[.)、])\s*")
_TRAILING_NOTE_RE = re.compile(r"\s*[(\[【][^()\[\]【】]{1,24}[)\]】]\s*$")
_HAN_SPACING_RE = re.compile(r"(?<=[㐀-鿿])\s+(?=[㐀-鿿])")
_EDGE_CHARACTERS = " \t\r\n-–—•·*:;,.!?、|/\\~…《》〈〉「」『』【】〔〕“”‘’\"'`<>"
_OPENCC_CONFIGS = ("t2s", "s2t", "s2tw", "tw2s")


def opencc_available() -> bool:
    """Return True if the opencc package is importable."""
    return importlib.util.find_spec("opencc") is not None


@lru_cache(maxsize=len(_OPENCC_CONFIGS))
def _converter(config: str) -> Optional[Any]:
    try:
        import opencc
    except ImportError:
        return None
    for name in (config, f"{config}.json"):
        try:
            return opencc.OpenCC(name)
        except Exception:
            continue
    return None


def clean_chinese_entity(value: Any) -> str:
    """Normalize an extracted entity (name, place, title, item) for matching:
    NFKC width folding, list markers, one trailing parenthetical note such as
    "（主角）", wrapping quotes/brackets like 《》 and stray spaces that ASR or
    OCR put between Han characters. Returns "" for empty input."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = re.sub(r"\s+", " ", text).strip()
    text = _LIST_MARKER_RE.sub("", text)
    without_note = _TRAILING_NOTE_RE.sub("", text).strip()
    if without_note:
        text = without_note
    text = text.strip(_EDGE_CHARACTERS)
    return _HAN_SPACING_RE.sub("", text).strip()


def expand_chinese_variants(value: Any, maximum: int = 24) -> list[str]:
    """The cleaned value plus its other-script forms (when OpenCC is present),
    deduplicated and capped at `maximum`."""
    base = clean_chinese_entity(value)
    if not base:
        return []
    variants = [base]
    if _HAN_RE.search(base):
        for config in _OPENCC_CONFIGS:
            converter = _converter(config)
            if converter is None:
                continue
            try:
                variants.append(str(converter.convert(base)))
            except Exception:
                continue
    seen: set[str] = set()
    output: list[str] = []
    for variant in variants:
        key = variant.casefold()
        if variant and key not in seen:
            seen.add(key)
            output.append(variant)
        if len(output) >= max(1, int(maximum)):
            break
    return output


def normalize_text_variants(values: Iterable[Any], maximum: int = 40) -> list[str]:
    """Clean each value and add its script variants, deduplicated in order."""
    if isinstance(values, str):
        values = [values]
    seen: set[str] = set()
    output: list[str] = []
    for value in values or []:
        for variant in expand_chinese_variants(value, maximum=6):
            key = variant.casefold()
            if key in seen:
                continue
            seen.add(key)
            output.append(variant)
            if len(output) >= max(1, int(maximum)):
                return output
    return output
