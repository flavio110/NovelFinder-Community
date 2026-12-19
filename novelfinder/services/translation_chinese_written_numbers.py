"""Conservative PT numeric cross-check for explicit written Chinese quantities.

Return blocking issues only; never rewrite content, authorize a translation,
or guess an amount from approximate/idiomatic text. Keep this companion small.
"""
from __future__ import annotations

import re
from decimal import Decimal
from novelfinder.services.subtitle_quality import (
    _parse_zh_financial_number, _parse_target_number_words,
    _PT_NUMBER_WORDS, _ascii_fold,
)

_ZH_NUM = "零〇○一二两三四五六七八九十百千万亿"
_ZH_PERCENT_NUMBER = r"\d+(?:[.,]\d+)*|[零〇○一二两三四五六七八九十百千]+(?:点[零〇一二三四五六七八九]+)?"
_ZH_COLLOQUIAL_PROBABILITY = re.compile(r"八成是")
_PT_PROBABILITY_WORDING = re.compile(
    r"\b(?:provavelmente|muito provavelmente|talvez|possivelmente|"
    r"quase certamente|[eé] prov[aá]vel(?: que)?|alta probabilidade)\b",
    re.IGNORECASE,
)
_PT_EXPLICIT_PERCENT = re.compile(
    r"(?:\d+(?:[.,]\d+)?\s*%|\d+(?:[.,]\d+)?\s+por\s+cento)",
    re.IGNORECASE,
)


def _mask_translated_colloquial_probability(source: str, target: str) -> str:
    """Consume only 八成是 rendered by an explicit PT probability expression."""
    source, target = str(source or ""), str(target or "")
    if not _ZH_COLLOQUIAL_PROBABILITY.search(source):
        return source
    if _PT_EXPLICIT_PERCENT.search(target) or not _PT_PROBABILITY_WORDING.search(target):
        return source
    return _ZH_COLLOQUIAL_PROBABILITY.sub(
        lambda match: " " * len(match.group()), source
    )


_ZH_PERCENT_PATTERNS = (
    (re.compile(rf"百分之(?P<number>{_ZH_PERCENT_NUMBER})"), 1),
    (re.compile(rf"(?P<number>{_ZH_PERCENT_NUMBER})\s*(?:[个個]?百分点|[%％])"), 1),
    (re.compile(r"(?<![零〇一二两三四五六七八九十百千\d])(?P<number>10|[0-9一二两三四五六七八九十])成(?!功|立|长|長|为|為|名|家|熟|品|不[变變])"), 10),
)
_ZH_RE = re.compile(
    rf"(?<![{_ZH_NUM}\d])([{_ZH_NUM}]{{2,}})(?![{_ZH_NUM}\d])"
)
_DATE_YEAR = re.compile(r"(?<![零〇○一二三四五六七八九])([零〇○一二三四五六七八九]{4})(?=年)")
_NORMALIZE = str.maketrans({"兩": "两", "萬": "万", "億": "亿", "點": "点"})
_PT_WORDS = set(_PT_NUMBER_WORDS) | {
    "e", "mil", "milhao", "milhoes", "bilhao", "bilhoes",
    "trilhao", "trilhoes",
}
_DISTANCE_NUM = re.compile(
    r"(?<!\w)(?P<number>\d+(?:[.,]\d+)*)"
    r"(?:\s*(?:milhao|milhoes|bilhao|bilhoes|mil))?\s*(?:de\s+)?"
    r"(?P<unit>quilometros?|kms?|km|metros?|m)\b"
)
_DISTANCE_UNITS = {"quilometro", "quilometros", "km", "kms", "metro", "metros", "m"}
_ZH_DISTANCE_NUM = re.compile(
    r"(?<![0-9A-Za-z万萬亿億])(?P<number>\d+(?:[.,]\d+)*(?:[万萬]\s*\d|[万萬亿億])?)"
    r"\s*(?P<unit>公里|千米|米)"
)


def _source_percentage_occurrences(source: str) -> list[tuple[float, int, int]]:
    """Share source percentage values and occupied spans across both audits."""
    from novelfinder.services.translation_review_signals import _HAN, _normalized_numbers
    text = str(source or "").translate(_NORMALIZE)
    if not _HAN.search(text):
        return []
    values: list[tuple[float, int, int]] = []
    for pattern, multiplier in _ZH_PERCENT_PATTERNS:
        for match in pattern.finditer(text):
            if any(start < match.end() and match.start() < end for _value, start, end in values):
                continue
            numeral = match.group("number")
            # 统一成 / 統一成 is the verb "unify into", not 一成.
            if multiplier == 10 and numeral == "一" and text[max(0, match.start() - 1):match.start()] in {"统", "統"}:
                continue
            if re.search(r"\d", numeral):
                parsed = _normalized_numbers(numeral, "pt-BR", source=True)
                value = parsed[0] if len(parsed) == 1 else None
            else:
                value = _parse_zh_financial_number(numeral)
            if value is not None:
                values.append((round(float(value) * multiplier, 6), *match.span()))
    return sorted(values, key=lambda item: item[1])


def _nonliteral_number(text: str, match: re.Match[str]) -> bool:
    """Do not invent exact anchors for indefinite counts or lexicalized words."""
    raw = match.group(1)
    before = text[max(0, match.start() - 4):match.start()]
    after = text[match.end():match.end() + 5]
    if raw in {"千千万万", "亿万", "万一"}:
        return True
    if raw == "万万" and after.startswith(("没想到", "沒想到")):
        return True
    if raw in {"千万", "千萬"} and after.startswith("小心"):
        return True
    if raw == "万万" and (before.endswith("岁") or after.startswith("岁")):
        return True
    explicit_approximation = before.endswith("差不多") and raw[0] in "零〇○一二两三四五六七八九"
    if before.endswith(("几", "数", "上", "近", "约", "逾", "超", "过", "多")) and not explicit_approximation:
        return True
    if before.endswith("超过") or before.endswith("大约"):
        return True
    if after.startswith(("多万", "多亿", "余万", "余亿", "左右")):
        return True
    if raw in {"千万", "百万", "亿万"} and after.startswith(("别", "不要", "不会", "不能", "富翁")):
        return True
    return False


def _written_zh_occurrences(source: str) -> list[tuple[int | float, int, int]]:
    text = str(source or "").translate(_NORMALIZE)
    from novelfinder.services.translation_quantity_guard import (
        _mask_vague_source, _classified_chinese_scales, _profit_threshold_occurrences,
    )
    text = _mask_vague_source(text)
    values: list[tuple[int | float, int, int]] = []
    # 八九十万 is an approximate 800,000–900,000 range, not one exact
    # 900,000 value. Record both endpoints so the written-number audit can
    # compare it to a Portuguese range without discarding numeric fidelity.
    range_pattern = re.compile(
        r"(?<![零〇一二两兩三四五六七八九十百千万萬亿億])八九十(?P<scale>万|萬)"
    )
    range_chars = list(text)
    for match in range_pattern.finditer(text):
        multiplier = 100_000
        values.extend([(8 * multiplier, *match.span()), (9 * multiplier, *match.span())])
        range_chars[match.start():match.end()] = " " * (match.end() - match.start())
    text = "".join(range_chars)
    for value, start, end, _relation in _classified_chinese_scales(text):
        # This helper audits Chinese-written numerals. Arabic digits such as
        # 400 in ``400多斤`` are already counted by _source_numeric_values;
        # classifying them here as a second, written occurrence makes a
        # correct ``mais de 400 jin`` look like one missing 400.
        if not re.search(r"[零〇○一二两兩三四五六七八九十百]", text[start:end]):
            continue
        values.append((int(value), start, end))
    values.extend((int(value), start, end) for value, start, end in _profit_threshold_occurrences(text))
    percentages = _source_percentage_occurrences(source)
    values.extend(percentages)
    chars = list(text)
    for _value, start, end in percentages:
        chars[start:end] = " " * (end - start)
    text = "".join(chars)
    for match in _DATE_YEAR.finditer(text):
        year_digits = {"零": "0", "〇": "0", "○": "0", **{
            glyph: str(index) for index, glyph in enumerate("一二三四五六七八九", 1)
        }}
        year = int("".join(year_digits[glyph] for glyph in match.group(1)))
        if 1000 <= year <= 2999:
            values.append((year, *match.span()))
    decimal_pattern = re.compile(r"([一二两三四五六七八九])点([零一二三四五六七八九]+)([万亿])")
    for match in decimal_pattern.finditer(text):
        value = _parse_zh_financial_number(match.group())
        if value is not None and value == int(value):
            amount = int(value)
            if text[match.end():].startswith("公里"):
                amount *= 1000
            values.append((amount, *match.span()))
    for match in _ZH_RE.finditer(decimal_pattern.sub(lambda item: " " * len(item.group()), text)):
        if any(start < match.end() and match.start() < end for _value, start, end in values):
            continue
        if _nonliteral_number(text, match):
            continue
        value = _parse_zh_financial_number(match.group(1))
        if value is None or value < 1000 or value != int(value):
            continue
        amount = int(value)
        if text[match.end():].startswith("公里"):
            amount *= 1000
        values.append((amount, *match.span()))
    return values


def written_zh_values(source: str) -> list[int | float]:
    return [value for value, _start, _end in _written_zh_occurrences(source)]

def _source_numeric_values(source: str) -> list[float]:
    """Normalize digit distances and explicit small Chinese counts once."""
    from novelfinder.services.translation_review_signals import _normalized_numbers
    from novelfinder.services.translation_quantity_guard import _extract_quantities, _fold

    text = str(source or "")
    chars = list(text)
    values: list[float] = []
    for _value, start, end in _source_percentage_occurrences(source):
        chars[start:end] = " " * (end - start)
    for match in _ZH_DISTANCE_NUM.finditer(text):
        amounts = _normalized_numbers(match.group("number"), "pt-BR", source=True)
        if len(amounts) != 1:
            continue
        factor = 1 if match.group("unit") == "米" else 1000
        values.append(round(amounts[0] * factor, 6))
        chars[match.start():match.end()] = " " * (match.end() - match.start())
    values.extend(_normalized_numbers("".join(chars), "pt-BR", source=True))
    # Percentage spans have their own unit-aware audit above. Mask them in
    # the generic quantity parser too, otherwise 百分之 is re-read as the
    # unrelated cardinal 100 and creates a false magnitude mismatch.
    quantity_text = "".join(chars)
    folded = _fold(quantity_text)
    covered = [(start, end) for _value, start, end in _written_zh_occurrences(text)]
    for quantity in _extract_quantities(quantity_text):
        if quantity.unit == "PERSON_ORDINAL":
            continue
        token = folded[quantity.start:quantity.end]
        if re.search(r"[0-9几幾]", token):
            continue
        if quantity.value >= 1000:
            # Reuse explicit bases already recognized by the quantity
            # guard, including 大约三十亿 and 三百多万. Span ownership
            # prevents an equal exact amount elsewhere from hiding it.
            if not re.search(r"[零〇一二两兩三四五六七八九十百]", token):
                continue
            if any(start < quantity.end and quantity.start < end for start, end in covered):
                continue
            factor = 1000 if text[quantity.end:].startswith("公里") else 1
            values.append(float(quantity.value) * factor)
            continue
        if quantity.value < 0:
            continue
        if quantity.unit == "PERSON" and quantity.value == 1:
            continue
        if re.search(r"[0-9几幾]", token) or not re.search(r"[零〇一二两兩三四五六七八九十百]", token):
            continue
        values.append(float(quantity.value))
    return values


def _matched_doubling_factors(source: str, target: str) -> list[float]:
    """Represent an explicit Chinese ``翻/重一倍`` with its PT verbal equivalent.

    Quantity audits count the source multiplier as 2. The written-number audit
    also needs to see that value when Portuguese renders it as ``dobro`` or
    ``duplicando`` instead of a numeral.
    """
    from novelfinder.services.translation_quantity_guard import _TARGET_DOUBLING, _fold

    source_matches = list(re.finditer(r"(?:翻|重)(?:了)?(?:一|二)?倍", str(source or "")))
    if not source_matches:
        return []
    target_matches = list(_TARGET_DOUBLING.finditer(_fold(target)))
    matched = min(len(source_matches), len(target_matches))
    if matched <= 0:
        return []
    # If the target spells the multiplier out numerically (for example ``2x``),
    # _pt_numeric_occurrences already owns that occurrence.
    numeric_two_count = sum(
        1 for value, _explicit in _pt_numeric_occurrences(target)
        if abs(value - 2.0) < 0.000001
    )
    return [2.0] * max(0, matched - numeric_two_count)


_PT_HALF_WORDS = {"meio", "meia"}
_PT_HALF_SCALES = {
    "mil": 1000, "milhao": 1000000, "milhoes": 1000000,
    "bilhao": 1000000000, "bilhoes": 1000000000,
}
_PT_RANGE_SHARED_SCALE = re.compile(
    r"(?P<low>\d+(?:[.,]\d+)?)\s*(?:a|ate|[-–])\s*"
    r"(?P<high>\d+(?:[.,]\d+)?)\s*(?P<scale>milhoes|milhao|bilhoes|bilhao|mil)\b"
)
_PT_RANGE_SCALE_VALUES = {
    "mil": 1_000, "milhao": 1_000_000, "milhoes": 1_000_000,
    "bilhao": 1_000_000_000, "bilhoes": 1_000_000_000,
}


def _parse_pt_phrase_with_half(phrase: list[str]) -> Decimal | None:
    """Read "meio milhão" (0.5 x scale) and "<n> <scale> e meio" (+0.5 x scale).

    "meio/meia" counts only directly before a scale or as the final word
    after "<scale> e"; anywhere else (no meio da rua, meia hora) it is not
    a number and the phrase is left to the plain parser.
    """
    if phrase and phrase[0] in _PT_HALF_WORDS:
        if len(phrase) < 2 or phrase[1] not in _PT_HALF_SCALES:
            return None
        half = Decimal("0.5") * _PT_HALF_SCALES[phrase[1]]
        if len(phrase) == 2:
            return half
        # "meio milhão e quinhentos": the joined remainder adds to the half.
        if phrase[2] != "e" or len(phrase) < 4:
            return None
        rest = _parse_target_number_words(phrase[3:], "pt-BR")
        if rest is None:
            return None
        return half + Decimal(str(rest))
    if len(phrase) >= 3 and phrase[-1] in _PT_HALF_WORDS:
        if phrase[-2] != "e" or phrase[-3] not in _PT_HALF_SCALES:
            return None
        base = _parse_target_number_words(phrase[:-2], "pt-BR")
        if base is None:
            return None
        return base + Decimal("0.5") * _PT_HALF_SCALES[phrase[-3]]
    return _parse_target_number_words(phrase, "pt-BR")


def _pt_numeric_occurrences(target: str) -> list[tuple[float, bool]]:
    """Return each occurrence once plus whether an unmatched value is explicit."""
    from novelfinder.services.translation_review_signals import _normalized_numbers
    from novelfinder.services.translation_quantity_guard import _extract_quantities, _mask_indefinite_pt_counts

    # Preserve the Portuguese copula before accent folding: é is not
    # the numeric conjunction e in "quatrocentos milhões é uma...".
    target = re.sub(r"\bé\b", ":", str(target or ""), flags=re.IGNORECASE)
    folded = re.sub(r"\bpor\s+cento\b", "%", _ascii_fold(target))
    folded = _mask_indefinite_pt_counts(folded)
    chars = list(folded)
    output: list[tuple[float, bool]] = []
    # Fractional durations ("meia hora", "uma hora e meia") belong to the
    # quantity guard; here "meio/meia" only counts against a scale.
    for match in _PT_RANGE_SHARED_SCALE.finditer(folded):
        multiplier = _PT_RANGE_SCALE_VALUES[match.group("scale")]
        low = float(match.group("low").replace(",", ".")) * multiplier
        high = float(match.group("high").replace(",", ".")) * multiplier
        output.extend(((round(low, 6), True), (round(high, 6), True)))
        chars[match.start():match.end()] = " " * (match.end() - match.start())
    folded = "".join(chars)
    chars = list(folded)
    for match in _DISTANCE_NUM.finditer(folded):
        amounts = _normalized_numbers(match.group(), "pt-BR", source=False)
        if len(amounts) != 1:
            continue
        factor = 1000 if match.group("unit") in {"quilometro", "quilometros", "km", "kms"} else 1
        output.append((round(amounts[0] * factor, 6), True))
        chars[match.start():match.end()] = " " * (match.end() - match.start())
    folded = "".join(chars)
    output.extend((value, True) for value in _normalized_numbers(folded, "pt-BR", source=False))
    from novelfinder.services.translation_review_signals import _NUM
    chars = list(folded)
    for literal in _NUM.finditer(folded):
        scale = re.match(r"\s*(?:milhoes|milhao|bilhoes|bilhao|mil)\b", folded[literal.end():])
        end = literal.end() + (scale.end() if scale else 0)
        chars[literal.start():end] = " " * (end - literal.start())
    folded = "".join(chars)
    counted = _extract_quantities(folded)
    output.extend((float(item.value), True) for item in counted if item.unit == "PERSON_ORDINAL")
    tokens = list(re.finditer(r"[a-z]+", folded))
    index = 0
    def _adjacent(left: int, right: int) -> bool:
        return bool(re.fullmatch(r"[\s-]+", folded[tokens[left].end():tokens[right].start()]))

    while index < len(tokens):
        word = tokens[index].group()
        # "meio/meia" opens a phrase only directly before a scale word.
        # A cardinal glued before it ("dez meio milhão") is not a half amount.
        half_head = (
            word in _PT_HALF_WORDS and index + 1 < len(tokens)
            and tokens[index + 1].group() in _PT_HALF_SCALES and _adjacent(index, index + 1)
            and not (
                index > 0 and tokens[index - 1].group() in _PT_WORDS
                and tokens[index - 1].group() != "e" and _adjacent(index - 1, index)
            )
        )
        if (word not in _PT_WORDS or word == "e") and not half_head:
            index += 1
            continue
        if half_head:
            end = index + 2
            # "meio milhão e quinhentos" is one amount (500,500), not
            # 500,000 plus an unanchored 500.
            if (
                end + 1 < len(tokens) and tokens[end].group() == "e"
                and tokens[end + 1].group() in _PT_WORDS
                and tokens[end + 1].group() != "e"
                and _adjacent(end - 1, end) and _adjacent(end, end + 1)
            ):
                end += 1
                while (
                    end < len(tokens)
                    and tokens[end].group() in _PT_WORDS
                    and _adjacent(end - 1, end)
                ):
                    end += 1
        else:
            end = index + 1
            while (
                end < len(tokens)
                and tokens[end].group() in _PT_WORDS
                and _adjacent(end - 1, end)
            ):
                end += 1
            # "<n> <scale> e meio|meia": the half closes the same amount.
            if (
                end < len(tokens) and end - index >= 2
                and tokens[end].group() in _PT_HALF_WORDS
                and tokens[end - 1].group() == "e"
                and tokens[end - 2].group() in _PT_HALF_SCALES
                and _adjacent(end - 1, end)
            ):
                end += 1
        phrase = [token.group() for token in tokens[index:end]]
        start_pos, end_pos = tokens[index].start(), tokens[end - 1].end()
        has_half = any(word in _PT_HALF_WORDS for word in phrase)
        explicit_cardinal = any(word in _PT_NUMBER_WORDS for word in phrase)
        bare_thousand = phrase == ["mil"] and not re.search(r"\d[\d.,]*\s*$", folded[:start_pos])
        if explicit_cardinal or bare_thousand or has_half:
            value = _parse_pt_phrase_with_half(phrase)
            if value is not None:
                next_word = end + 1 if end < len(tokens) and tokens[end].group() == "de" else end
                unit = tokens[next_word].group() if next_word < len(tokens) else ""
                factor = 1000 if unit in {"quilometro", "quilometros", "km", "kms"} else 1
                amount = round(float(value) * factor, 6)
                anchored = any(
                    item.start <= start_pos and end_pos <= item.end
                    and item.value == value
                    and not (item.unit == "PERSON" and value == 1)
                    for item in counted
                )
                explicit = bool(
                    (amount >= 1000 or unit in _DISTANCE_UNITS or anchored
                     or re.match(r"\s*%", folded[end_pos:]))
                    # Bare article "um/uma" is an ambiguous 1, never explicit.
                    and phrase not in (["um"], ["uma"])
                )
                output.append((amount, explicit))
        index = end
    return output


def pt_values(target: str) -> list[int]:
    return [int(value) for value, _explicit in _pt_numeric_occurrences(target)
            if value == int(value)]


def _percentage_occurrences(text: str, *, source: bool) -> list[tuple[float, int, int]]:
    """Return percentage values and spans for the unit-aware numeric audit."""
    from novelfinder.services.translation_review_signals import _normalized_numbers
    if source:
        return _source_percentage_occurrences(text)
    folded = _ascii_fold(text).replace("％", "%")
    values: list[tuple[float, int, int]] = []
    for mark in re.finditer(r"%|\bpor\s+cento\b", folded):
        prefix = folded[:mark.start()]
        literal = re.search(r"(\d+(?:[.,]\d+)*)\s*$", prefix)
        if literal:
            values.extend(
                (float(value), literal.start(1), mark.end())
                for value in _normalized_numbers(literal.group(1), "pt-BR", source=False)
            )
            continue
        tokens = list(re.finditer(r"[a-z]+", prefix))
        selected: list[str] = []
        boundary = len(prefix)
        for token in reversed(tokens):
            if (
                token.group() not in _PT_WORDS | _PT_HALF_WORDS
                or not re.fullmatch(r"[\s-]*", prefix[token.end():boundary])
            ):
                break
            selected.insert(0, token.group())
            boundary = token.start()
        value = (
            Decimal("0.5")
            if len(selected) == 1 and selected[0] in _PT_HALF_WORDS
            else _parse_target_number_words(selected, "pt-BR")
        )
        if value is not None:
            values.append((float(value), boundary, mark.end()))
    return sorted(values, key=lambda item: (item[1], item[2]))


def _percentage_values(text: str, *, source: bool) -> list[float]:
    """Keep percentage units separate: an article cannot stand in for 1%."""
    return sorted(value for value, _start, _end in _percentage_occurrences(text, source=source))


def audit_written_zh_to_pt(source: str, target: str) -> list[str]:
    from novelfinder.services.translation_review_signals import (
        _HAN, _mask_translated_calendar_months,
        _normalize_discount_source_for_explicit_target,
    )
    if not _HAN.search(str(source or "")):
        return []
    from novelfinder.services.translation_quantity_guard import _numeric_comparison_texts
    source, target, context_issues = _numeric_comparison_texts(source, target)
    source = _mask_translated_calendar_months(source, target, "pt-BR")
    source = _normalize_discount_source_for_explicit_target(source, target, "pt-BR")
    source = _mask_translated_colloquial_probability(source, target)
    if _percentage_values(source, source=True) != _percentage_values(target, source=False):
        return [*context_issues, "number_mismatch_review"]
    written = written_zh_values(source)
    if not written:
        return context_issues
    # The written and digit paths share one pool: a rendered amount cannot
    # satisfy both an Arabic source mention and a separate Chinese mention.
    missing = [float(value) for value in written] + _source_numeric_values(source)
    observed = _pt_numeric_occurrences(target)
    observed.extend((value, False) for value in _matched_doubling_factors(source, target))
    extra = False
    # Match explicit occurrences before ambiguous articles such as "uma".
    for value, explicit in sorted(observed, key=lambda item: not item[1]):
        if value in missing:
            missing.remove(value)
        elif explicit:
            extra = True
    return [*context_issues, "number_mismatch_review"] if missing or extra else context_issues
