"""Separate an auction amount from its call only with matching source context."""
from __future__ import annotations

import re
import unicodedata

_DIGITS = "〇零一二两兩三四五六七八九十百千万萬亿億兆"
_CALL = re.compile(
    rf"\s*(?P<amount>[{_DIGITS}]+[万萬亿億兆])\s*(?P<call>[一二两兩三])次[。！？!?，,、\s]*"
)
_CALL_VALUES = {"一": 1, "二": 2, "两": 2, "兩": 2, "三": 3}
_PT_CALLS = {
    1: re.compile(r"\b(?:(?:uma|1)\s+vez|primeir[ao]\s+(?:chamada|vez))\b"),
    2: re.compile(r"\b(?:(?:duas|2)\s+vezes|segund[ao]\s+(?:chamada|vez))\b"),
    3: re.compile(r"\b(?:(?:tres|3)\s+vezes|terceir[ao]\s+(?:chamada|vez))\b"),
}


def contextual_numeric_source(
    source: str, *, target_language: str, context_before: str = "", context_after: str = "",
) -> tuple[str, int | None]:
    """Return a numeric view; never rewrite the source or infer an unsupported call."""
    if not str(target_language).casefold().startswith("pt") or len(source) > 120:
        return source, None
    match = _CALL.fullmatch(source)
    if not match:
        return source, None
    amount = match.group("amount")
    expected_call = _CALL_VALUES[match.group("call")]
    context = (str(context_before or "") + "\n" + str(context_after or ""))[:6000]
    other_calls = "".join(glyph for glyph, value in _CALL_VALUES.items() if value != expected_call)
    continuation = re.compile(rf"(?<![{_DIGITS}\d]){re.escape(amount)}(?:[{other_calls}]次|成交)")
    if not continuation.search(context):
        return source, None
    # 八亿一次 is an amount plus "going once" in this corroborated auction,
    # while 八亿零一次 remains a literal number and never matches this form.
    boundary = match.start("call")
    return source[:boundary] + "，" + source[boundary:], expected_call


def auction_call_issues(expected_call: int | None, translated: str) -> list[str]:
    if expected_call is None:
        return []
    folded = "".join(c for c in unicodedata.normalize("NFKD", str(translated).casefold())
                     if not unicodedata.combining(c))
    found = [(call, match) for call, pattern in _PT_CALLS.items() for match in pattern.finditer(folded)]
    if len(found) == 1 and found[0][0] == expected_call:
        prefix = re.split(r"[,;.!?]", folded[:found[0][1].start()])[-1]
        if not re.search(r"\b(?:nao|nunca|jamais|nem|sem)\b", prefix):
            return []
    actual = ",".join(str(call) for call, _match in sorted(found, key=lambda item: item[1].start())) or "missing"
    return [f"quantity magnitude mismatch: source_call={expected_call}; translated_call={actual}"]


def auction_numeric_target(expected_call: int | None, translated: str) -> str:
    """Expose an already verified ordinal call to the cardinal numeric audit.

    No call is removed; monetary amounts and additional numerals remain in
    the comparison. Use only after source context establishes an auction.
    """
    if expected_call is None or auction_call_issues(expected_call, translated):
        return translated
    ordinal = {1: "primeir[ao]", 2: "segund[ao]", 3: "terceir[ao]"}[expected_call]
    return re.sub(
        rf"\b{ordinal}\s+(?:chamada|vez)\b",
        f"{expected_call} {'vez' if expected_call == 1 else 'vezes'}",
        translated, count=1, flags=re.IGNORECASE,
    )
