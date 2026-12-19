"""Conservative source repair plans backed by bounded local ASR evidence."""
from __future__ import annotations

import math
import re
from difflib import SequenceMatcher
from typing import Any, Iterable
import copy
import unicodedata


HAN_RE = re.compile(r"[\u3400-\u9fff]")
VISIBLE_RE = re.compile(r"\S")
DIGIT_SYMBOL_RE = re.compile(r"[\d\s.,:/%+\-=()\[\]{}#@!$^&*\\|<>~`\u00a5]")


def _read(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _segment_row(item: Any) -> dict[str, Any]:
    return {
        "id": int(_read(item, "id", 0) or 0),
        "start": float(_read(item, "start", 0.0) or 0.0),
        "end": float(_read(item, "end", 0.0) or 0.0),
        "text": str(_read(item, "text", "") or ""),
    }


def source_anomaly_reasons(item: Any) -> list[str]:
    """Classify evidence candidates; classification alone never suppresses text."""
    row = _segment_row(item)
    text = row["text"]
    visible = VISIBLE_RE.findall(text)
    han = HAN_RE.findall(text)
    duration = max(0.001, row["end"] - row["start"])
    digit_symbol_ratio = len(DIGIT_SYMBOL_RE.findall(text)) / max(1, len(visible))
    reasons: list[str] = []
    if len(han) <= 1 and len(visible) >= 4 and digit_symbol_ratio >= 0.65:
        reasons.append("numeric_symbol_noise_candidate")
    elif len(han) >= 2 and len(visible) >= 8 and digit_symbol_ratio >= 0.45:
        reasons.append("mixed_text_numeric_corruption_candidate")
    if len(han) / duration > 12.0:
        reasons.append("implausible_han_density")
    if re.search(r"\u51e0\u4e07(?:\u5757|\u5143)", text) and duration < 1.0:
        reasons.append("approximate_money_fragment_timing")
    return reasons


# Cost caps for local ASR windows (each window is at most max_window_seconds).
# RECOVERY_WINDOWS_DEFAULT_CAP bounds the context-only chunks of long merged
# regions; first coverage of every pending id may use more windows, but never
# more than RECOVERY_WINDOWS_COVERAGE_MAX (documented hard maximum, 64 windows
# of <=10 s by default, i.e. <=640 s of local ASR per run).
RECOVERY_WINDOWS_DEFAULT_CAP = 12
RECOVERY_WINDOWS_COVERAGE_MAX = 64


def recovery_windows(
    segments: Iterable[Any],
    unresolved_ids: Iterable[int],
    *,
    context_seconds: float = 2.0,
    max_window_seconds: float = 10.0,
    max_windows: int | None = None,
    coverage_max_windows: int | None = None,
    already_covered_ids: Iterable[int] | None = None,
) -> list[tuple[float, float]]:
    """Build merged short windows around unresolved source segments.

    Coverage first: every pending id gets its window(s) before any extra
    chunk of a long merged region is spent, so late ids are not starved by
    early ones. Limits (always bounded):
    - ``max_windows`` given explicitly: strict total cap (legacy contract),
      unless ``coverage_max_windows`` is also given.
    - ``max_windows`` omitted: extra chunks stop at RECOVERY_WINDOWS_DEFAULT_CAP
      and first coverage may use up to RECOVERY_WINDOWS_COVERAGE_MAX windows.
    - ``coverage_max_windows`` is clamped to RECOVERY_WINDOWS_COVERAGE_MAX.
    - ``already_covered_ids``: ids already recovered in previous runs are
      skipped so fresh windows prioritize ids never covered.
    """
    wanted = {int(value) for value in unresolved_ids}
    covered = {int(value) for value in (already_covered_ids or []) if value is not None}
    # Only ids not yet covered in previous runs compete for new windows.
    wanted -= covered
    raw: list[tuple[float, float]] = []
    for item in segments:
        row = _segment_row(item)
        if row["id"] not in wanted or not (
                math.isfinite(row["start"]) and math.isfinite(row["end"])):
            continue
        if row["end"] <= row["start"]:
            continue
        raw.append((max(0.0, row["start"] - context_seconds), row["end"] + context_seconds))
    merged: list[list[float]] = []
    for start, end in sorted(raw):
        if not merged or start > merged[-1][1] + 0.25:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    chunks: list[tuple[float, float]] = []
    for start, end in merged:
        cursor = start
        while cursor < end:
            chunk_end = min(end, cursor + max(1.0, float(max_window_seconds)))
            chunks.append((cursor, chunk_end))
            cursor = chunk_end
    if max_windows is None:
        extra_cap = RECOVERY_WINDOWS_DEFAULT_CAP
        coverage_cap = RECOVERY_WINDOWS_COVERAGE_MAX
    else:
        extra_cap = max(1, int(max_windows))
        coverage_cap = extra_cap
    if coverage_max_windows is not None:
        coverage_cap = min(RECOVERY_WINDOWS_COVERAGE_MAX, max(1, int(coverage_max_windows)))
    selected: set[int] = set()
    # Pass 1: one coverage per pending id, in time order; an id already inside
    # a selected chunk costs nothing (nearby ids share windows).
    for id_start, id_end in sorted(raw):
        needed = [
            index for index, (left, right) in enumerate(chunks)
            if index not in selected and right > id_start and left < id_end
        ]
        if not needed:
            continue
        if len(selected) + len(needed) > coverage_cap:
            # A long id that does not fit must not starve later, shorter ids.
            continue
        selected.update(needed)
    # Pass 2: remaining context-only chunks, bounded by the ordinary cap.
    for index in range(len(chunks)):
        if len(selected) >= extra_cap:
            break
        selected.add(index)
    return [(round(chunks[index][0], 3), round(chunks[index][1], 3)) for index in sorted(selected)]


def _overlap(start_a: float, end_a: float, start_b: float, end_b: float) -> float:
    return max(0.0, min(end_a, end_b) - max(start_a, start_b))


def _han_text(text: str) -> str:
    return "".join(HAN_RE.findall(str(text or "")))


def _text_similarity(left: str, right: str) -> float:
    a, b = _han_text(left), _han_text(right)
    if not a or not b:
        return 0.0
    return float(SequenceMatcher(None, a, b).ratio())


def _flatten_asr(report: dict[str, Any]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen: set[tuple[float, float, str]] = set()
    windows = report.get("windows") if isinstance(report, dict) else None
    for window_index, window in enumerate(windows if isinstance(windows, list) else []):
        if not isinstance(window, dict) or window.get("status") != "complete":
            continue
        window_segments = window.get("segments")
        for value in window_segments if isinstance(window_segments, list) else []:
            if not isinstance(value, dict):
                continue
            try:
                start, end = float(value.get("start")), float(value.get("end"))
            except (TypeError, ValueError):
                continue
            text = str(value.get("text") or "").strip()
            if not (math.isfinite(start) and math.isfinite(end)) or end <= start or not text:
                continue
            key = (round(start, 3), round(end, 3), text)
            if key in seen:
                continue
            seen.add(key)
            row = dict(value)
            row["start"], row["end"], row["text"] = start, end, text
            row["window_index"] = window_index
            output.append(row)
    return output


def _asr_is_usable(row: dict[str, Any]) -> bool:
    text = str(row.get("text") or "")
    if len(HAN_RE.findall(text)) < 2:
        return False
    try:
        no_speech = float(row.get("no_speech_prob", 0.0) or 0.0)
        logprob = float(row.get("avg_logprob", 0.0) or 0.0)
    except (TypeError, ValueError):
        return False
    probabilities: list[float] = []
    for word in row.get("words") or []:
        try:
            probabilities.append(float(word.get("probability", 0.0) or 0.0))
        except (AttributeError, TypeError, ValueError):
            continue
    strong_words = sum(value >= 0.7 for value in probabilities)
    word_supported = bool(
        probabilities
        and sum(probabilities) / len(probabilities) >= 0.55
        and strong_words >= max(2, int(math.ceil(len(probabilities) * 0.4)))
    )
    return logprob >= -1.5 and (no_speech <= 0.65 or word_supported)


def _evidence_complete(report: Any) -> bool:
    if not isinstance(report, dict) or report.get("verified") is not True:
        return False
    if report.get("status") != "complete" or report.get("offline") is not True:
        return False
    if report.get("engine") != "faster_whisper":
        return False
    if type(report.get("requested_windows")) is not int or \
            type(report.get("completed_windows")) is not int:
        return False
    windows = report.get("windows")
    if not isinstance(windows, list) or not windows:
        return False
    try:
        requested = int(report.get("requested_windows"))
        completed = int(report.get("completed_windows"))
    except (TypeError, ValueError):
        return False
    if requested != len(windows) or completed != len(windows):
        return False
    spans: list[tuple[float, float]] = []
    for window in windows:
        if not isinstance(window, dict) or window.get("status") != "complete":
            return False
        try:
            start, end = float(window.get("start")), float(window.get("end"))
        except (TypeError, ValueError):
            return False
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            return False
        spans.append((start, end))
        if not isinstance(window.get("segments"), list):
            return False
    spans.sort()
    return all(spans[index][1] <= spans[index + 1][0] + 0.002 for index in range(len(spans) - 1))


def _evidence_covers(report: dict[str, Any], rows: list[dict[str, Any]]) -> bool:
    start, end = _source_envelope(rows)
    spans = []
    for window in report.get("windows") or []:
        try:
            left, right = float(window["start"]), float(window["end"])
        except (KeyError, TypeError, ValueError):
            return False
        if not (math.isfinite(left) and math.isfinite(right)) or right <= left:
            return False
        spans.append((left, right))
    cursor = start
    for left, right in sorted(spans):
        if right <= cursor:
            continue
        if left > cursor:
            return False
        cursor = max(cursor, right)
        if cursor >= end:
            return True
    return False


def _high_confidence_contextual_mass_unit_correction(
    source: dict[str, Any],
    asr: dict[str, Any],
    rows: list[dict[str, Any]],
) -> tuple[str, list[int]] | None:
    """Correct only a 金/斤 ASR conflict with exact nearby quantity evidence."""
    source_text = str(source.get("text") or "")
    match = re.search(
        r"(?P<amount>\d+(?:[,.]\d+)?\s*[万萬])金(?P<suffix>只够半个月|只夠半個月)",
        source_text,
    )
    if not match:
        return None
    suffix = match.group("suffix")
    asr_text = _han_text(str(asr.get("text") or ""))
    if "斤" + suffix not in asr_text:
        return None
    try:
        start, end = float(source["start"]), float(source["end"])
        asr_start, asr_end = float(asr["start"]), float(asr["end"])
        logprob = float(asr.get("avg_logprob", -99.0))
        no_speech = float(asr.get("no_speech_prob", 1.0))
    except (KeyError, TypeError, ValueError):
        return None
    duration = max(0.001, end - start)
    if _overlap(start, end, asr_start, asr_end) / duration < 0.75:
        return None
    if logprob < -0.8 or no_speech > 0.35:
        return None
    unit_supported = False
    for word in asr.get("words") or []:
        try:
            probability = float(word.get("probability", 0.0) or 0.0)
        except (AttributeError, TypeError, ValueError):
            continue
        if "斤" in _han_text(str(word.get("text") or "")) and probability >= 0.9:
            unit_supported = True
            break
    if not unit_supported:
        return None

    amount = re.sub(r"\s+", "", match.group("amount"))
    midpoint = (start + end) / 2.0
    nearby = [
        row for row in rows
        if int(row.get("id") or 0) != int(source.get("id") or 0)
        and abs(((float(row.get("start", 0.0)) + float(row.get("end", 0.0))) / 2.0) - midpoint) <= 20.0
    ]
    mass_support_ids = [
        int(row["id"])
        for row in nearby
        if re.search(rf"(?<!\d){re.escape(amount)}\s*斤", str(row.get("text") or ""))
        and re.search(r"[粮糧米捐]", str(row.get("text") or ""))
    ]
    daily_consumption_ids = [
        int(row["id"])
        for row in nearby
        if re.search(
            r"(?:一天|每天|每日).{0,8}吃.{0,8}\d+\s*(?:多)?[万萬]\s*斤",
            str(row.get("text") or ""),
        )
    ]
    if not mass_support_ids or not daily_consumption_ids:
        return None
    corrected = source_text[:match.end("amount")] + "斤" + source_text[match.end("amount") + 1:]
    if corrected == source_text:
        return None
    return corrected, sorted(set(mass_support_ids + daily_consumption_ids))


def _longest_common_han_substring(source: str, asr_text: str) -> tuple[str, int, int]:
    source_han, asr_han = _han_text(source), _han_text(asr_text)
    if not source_han or not asr_han:
        return "", 0, 0
    match = SequenceMatcher(None, source_han, asr_han).find_longest_match()
    return source_han[match.a:match.a + match.size], match.a, match.a + match.size


def _clean_source_piece(source: str, asr_text: str) -> str:
    runs = re.findall(r"[\u3400-\u9fff]+", str(source or ""))
    source_han = max(runs, key=len) if runs else ""
    if not source_han:
        return ""
    common, start, end = _longest_common_han_substring(source_han, asr_text)
    # Trim only a short prefix/suffix disproved by ASR. Internal disagreements
    # can contain names or monetary facts, so the caption remains authoritative.
    if len(common) >= 4 and len(common) / len(source_han) >= 0.5:
        prefix, suffix = start, len(source_han) - end
        if (prefix <= 4 and suffix == 0) or (suffix <= 4 and prefix == 0):
            return common
    return source_han


def _merge_with_overlap(left: str, right: str) -> str:
    maximum = min(len(left), len(right))
    overlap = 0
    for size in range(1, maximum + 1):
        if left[-size:] == right[:size]:
            overlap = size
    return left + right[overlap:]


def _reconstruct_source_text(grouped: list[dict[str, Any]], asr_text: str) -> str:
    pieces = [_clean_source_piece(row["text"], asr_text) for row in grouped]
    pieces = [piece for piece in pieces if piece]
    if not pieces:
        return _han_text(asr_text)
    merged = pieces[0]
    for piece in pieces[1:]:
        if _text_similarity(merged, piece) >= 0.65:
            choices = [merged, piece]
            merged = max(
                choices,
                key=lambda value: (
                    _text_similarity(value, asr_text),
                    -abs(len(_han_text(value)) - len(_han_text(asr_text))),
                    -len(value),
                ),
            )
        else:
            merged = _merge_with_overlap(merged, piece)
    return merged


def _aligned_asr_bounds(asr: dict[str, Any], recovered_text: str) -> tuple[float, float]:
    start, end = float(asr["start"]), float(asr["end"])
    recovered_han = _han_text(recovered_text)
    asr_characters: list[str] = []
    asr_times: list[tuple[float, float]] = []
    words = asr.get("words")
    for word in words if isinstance(words, list) else []:
        if not isinstance(word, dict):
            continue
        text = _han_text(str(word.get("text") or ""))
        if not text:
            continue
        try:
            word_start, word_end = float(word.get("start")), float(word.get("end"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(word_start) and math.isfinite(word_end)) or word_end < word_start:
            continue
        for character in text:
            asr_characters.append(character)
            asr_times.append((word_start, word_end))
    asr_han = "".join(asr_characters)
    if not recovered_han or not asr_han or len(asr_times) != len(asr_han):
        return start, end
    matcher = SequenceMatcher(None, recovered_han, asr_han)
    matched_positions: list[int] = []
    matched_count = 0
    for block in matcher.get_matching_blocks():
        if not block.size:
            continue
        matched_count += block.size
        matched_positions.extend(range(block.b, block.b + block.size))
    if matched_count / len(recovered_han) < 0.75 or not matched_positions:
        return start, end
    aligned_start = min(asr_times[index][0] for index in matched_positions)
    aligned_end = max(asr_times[index][1] for index in matched_positions)
    if aligned_end <= aligned_start:
        return start, end
    return max(start, aligned_start), min(end, aligned_end)


_CN_DIGITS = {
    chr(0x96f6): 0, chr(0x3007): 0, chr(0x4e00): 1, chr(0x4e8c): 2,
    chr(0x4e09): 3, chr(0x56db): 4, chr(0x4e94): 5, chr(0x516d): 6,
    chr(0x4e03): 7, chr(0x516b): 8, chr(0x4e5d): 9,
}
_CN_SMALL_UNITS = {chr(0x5341): 10, chr(0x767e): 100, chr(0x5343): 1000}
_CN_SCALE_UNITS = {
    chr(0x4e07): 10_000, chr(0x842c): 10_000,
    chr(0x4ebf): 100_000_000, chr(0x5104): 100_000_000,
}
_CN_NUMERAL_CHARS = "".join(_CN_DIGITS) + "".join(_CN_SMALL_UNITS) + chr(0x4e24) + chr(0x5169)
_CN_SCALE_CHARS = "".join(_CN_SCALE_UNITS)
_SCALED_INTEGER_TOKEN_RE = re.compile(
    rf"[0-9]+[{re.escape(_CN_SCALE_CHARS)}]|[{re.escape(_CN_NUMERAL_CHARS)}]+[{re.escape(_CN_SCALE_CHARS)}]"
)
_ALIGNMENT_IGNORABLE = {" ", "\t", "\r", "\n", ",", chr(0xff0c), chr(0x3002)}
_ALIGNMENT_HAZARDS = set("+-*/_:#@%$^&\\|<>~`") | set("第负負正")
_CN_PLAIN_COUNTERS = (
    "分钟", "小时", "公斤", "公里", "个月", "辆", "名", "个", "条", "次",
    "年", "天", "只", "块", "元", "斤", "米", "岁", "倍", "台", "件", "张",
    "本", "间", "栋", "座", "户", "人", "家", "杯", "碗", "口", "颗", "份",
    "部", "场", "笔", "项", "吨", "升", "克", "匹", "头", "层", "页",
)
_PLAIN_QUANTITY_RE = re.compile(
    rf"(?P<number>[0-9]+|[{re.escape(_CN_NUMERAL_CHARS)}]+)"
    rf"(?P<unit>{'|'.join(re.escape(value) for value in sorted(set(_CN_PLAIN_COUNTERS), key=len, reverse=True))})"
)


def _plain_chinese_integer(token: str) -> int | None:
    if not token or not any(character in _CN_SMALL_UNITS for character in token):
        return None
    if token[0] in {chr(0x96f6), chr(0x3007)}:
        return None
    total = 0
    current: int | None = None
    last_unit = 10_000
    saw_unit = False
    for index, character in enumerate(token):
        digit = _CN_DIGITS.get(character)
        if character in {chr(0x4e24), chr(0x5169)}:
            digit = 2
        if digit is not None:
            if digit == 0 and (not saw_unit or total == 0):
                return None
            if current is not None and current != 0:
                return None
            current = digit
            continue
        unit = _CN_SMALL_UNITS.get(character)
        if unit is None or unit >= last_unit:
            return None
        if current is None:
            if character == chr(0x5341) and index == 0:
                current = 1
            else:
                return None
        if current == 0:
            return None
        total += current * unit
        current = None
        last_unit = unit
        saw_unit = True
    if current == 0:
        return None
    value = total + (current or 0)
    return value if 0 < value <= 9999 else None


def _scaled_integer_value(token: str) -> int | None:
    if not token or token[-1] not in _CN_SCALE_UNITS:
        return None
    numeral, scale = token[:-1], _CN_SCALE_UNITS[token[-1]]
    if not numeral:
        return None
    if numeral.isascii() and numeral.isdigit():
        if len(numeral) > 4 or numeral.startswith("0"):
            return None
        return int(numeral) * scale

    # The aligner accepts unambiguous Chinese cardinal spellings. It deliberately
    # leaves colloquial, ordinal, fractional, and accounting forms literal.
    if not numeral or numeral[0] in {chr(0x96f6), chr(0x3007)}:
        return None
    total = 0
    current: int | None = None
    last_unit = 10_000
    saw_unit = False
    for index, character in enumerate(numeral):
        if character in _CN_DIGITS:
            digit = _CN_DIGITS[character]
            if digit == 0 and (not saw_unit or total == 0):
                return None
            if current is not None and current != 0:
                return None
            current = digit
            continue
        unit = _CN_SMALL_UNITS.get(character)
        if unit is None or unit >= last_unit:
            return None
        if current is None:
            if character == chr(0x5341) and index == 0:
                current = 1
            else:
                return None
        if current == 0:
            return None
        total += current * unit
        current = None
        last_unit = unit
        saw_unit = True
    if current == 0:
        return None
    value = total + (current or 0)
    return value * scale if value > 0 else None


def _alignment_hazard_before(text: str, position: int) -> bool:
    before = text[:position]
    trimmed = before.rstrip()
    if not trimmed:
        return False
    previous = trimmed[-1]
    if previous in _CN_NUMERAL_CHARS or previous in _CN_SCALE_CHARS or previous in _ALIGNMENT_HAZARDS:
        return True
    if previous.isascii() and previous.isalnum():
        return True
    # A separated numeric prefix is still one ambiguous quantity (for example,
    # "3 300万"); do not normalize its suffix.
    if len(trimmed) < len(before):
        prefix = trimmed[:-1].rstrip()
        if prefix and (prefix[-1].isdigit() or prefix[-1] in _CN_NUMERAL_CHARS):
            return True
    return False


def _alignment_hazard_after(text: str, position: int) -> bool:
    if position >= len(text):
        return False
    following = text[position]
    return (
        following.isdigit()
        or following in _CN_NUMERAL_CHARS
        or following in _CN_SCALE_CHARS
    )


def _normalize_alignment_text(text: str) -> str:
    value = str(text or "")
    pieces: list[str] = []
    cursor = 0
    for match in _SCALED_INTEGER_TOKEN_RE.finditer(value):
        pieces.append(value[cursor:match.start()])
        token = match.group(0)
        number = _scaled_integer_value(token)
        if (
            number is not None
            and not _alignment_hazard_before(value, match.start())
            and not _alignment_hazard_after(value, match.end())
        ):
            pieces.append(f"\ue000{number}:{token[-1]}\ue001")
        else:
            pieces.append(token)
        cursor = match.end()
    pieces.append(value[cursor:])
    joined = "".join(pieces)

    def canonical_quantity(match: re.Match[str]) -> str:
        token = match.group("number")
        suffix = match.group("unit")
        if token.isascii() and token.isdigit():
            if len(token) > 12 or (len(token) > 1 and token.startswith("0")):
                return match.group(0)
            number = int(token)
        else:
            number = _plain_chinese_integer(token)
        if number is None:
            return match.group(0)
        if _alignment_hazard_before(joined, match.start()) or _alignment_hazard_after(joined, match.end()):
            return match.group(0)
        return f"\ue002{number}:{suffix}\ue003"

    joined = _PLAIN_QUANTITY_RE.sub(canonical_quantity, joined)
    return "".join(character for character in joined if character not in _ALIGNMENT_IGNORABLE)


def _complete_asr_alignment(
    text: str, rows: list[dict[str, Any]], report: dict[str, Any],
) -> tuple[bool, tuple[float, float] | None, list[dict[str, Any]]]:
    start, end = _source_envelope(rows)
    support = sorted(
        (row for row in _flatten_asr(report)
         if _asr_is_usable(row) and _overlap(start, end, row["start"], row["end"]) > 0.04),
        key=lambda row: (row["start"], row["end"], row["window_index"]),
    )
    if not support or any(
        right["start"] < left["end"] - 0.000001
        for left, right in zip(support, support[1:])
    ):
        return False, None, support
    needle = [value for value, _start, _end in _alignment_atoms(_alignment_text(text))]
    projected = "".join(_alignment_text(row["text"]) for row in support)
    atoms = _alignment_atoms(projected)
    haystack = [value for value, _start, _end in atoms]
    matches = [index for index in range(len(haystack) - len(needle) + 1)
               if needle and haystack[index:index + len(needle)] == needle]
    if len(matches) != 1 or matches[0] != 0 or len(haystack) != len(needle):
        return False, None, support
    # Slice the literal ASR positions, not the expanded comparison spelling.
    # A numeric atom owns all of its original characters and their word times.
    offset = atoms[matches[0]][1]
    limit = atoms[matches[0] + len(needle) - 1][2]
    # Do not crop a compound unit (e.g. 公斤/天 or 米²) at its base unit.
    if limit < len(projected) and projected[limit] in "/／²³":
        return False, None, support
    timed: list[tuple[float, float] | None] = []
    for row in support:
        word_text = ""
        word_times: list[tuple[float, float]] = []
        words = row.get("words")
        for word in words if isinstance(words, list) else []:
            try:
                piece = _alignment_text(word["text"])
                left, right = float(word["start"]), float(word["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if (not math.isfinite(left) or not math.isfinite(right) or right < left
                    or left < row["start"] - 0.000001 or right > row["end"] + 0.000001):
                continue
            word_text += piece
            word_times.extend([(left, right)] * len(piece))
        projected = _alignment_text(row["text"])
        if word_text == projected and len(word_times) == len(projected):
            timed.extend(word_times)
        else:
            timed.extend([None] * len(projected))
    selected = timed[offset:limit]
    if len(selected) != limit - offset or any(value is None for value in selected):
        return True, None, support
    intervals = [value for value in selected if value is not None]
    if any(right[0] < left[0] for left, right in zip(intervals, intervals[1:])):
        return True, None, support
    aligned = min(value[0] for value in intervals), max(value[1] for value in intervals)
    return True, aligned if aligned[1] > aligned[0] else None, support


def _window_for_segment(report: dict[str, Any], segment: dict[str, Any]) -> dict[str, Any] | None:
    windows = report.get("windows") if isinstance(report, dict) else None
    for window in windows if isinstance(windows, list) else []:
        if not isinstance(window, dict) or window.get("status") != "complete":
            continue
        try:
            start, end = float(window.get("start")), float(window.get("end"))
        except (TypeError, ValueError):
            continue
        if start <= segment["start"] and end >= segment["end"]:
            return window
    return None


def _bracketed_low_energy_source_absence(
    source: dict[str, Any], report: dict[str, Any],
) -> dict[str, Any] | None:
    """Require a malformed, implausibly dense cue inside a measured quiet gap."""
    reasons = source_anomaly_reasons(source)
    duration = max(0.001, float(source["end"]) - float(source["start"]))
    if (
        "implausible_han_density" not in reasons
        or len(HAN_RE.findall(str(source.get("text") or ""))) / duration <= 20.0
    ):
        return None
    speech = _flatten_asr(report)
    if any(
        _overlap(source["start"], source["end"], row["start"], row["end"]) > 0
        for row in speech
    ):
        return None
    window = _window_for_segment(report, source)
    if window is None:
        return None
    for activity in window.get("audio_activity") or []:
        if not isinstance(activity, dict):
            continue
        try:
            if (
                int(activity.get("source_id")) != int(source["id"])
                or abs(float(activity.get("source_start")) - float(source["start"])) > 0.001
                or abs(float(activity.get("source_end")) - float(source["end"])) > 0.001
            ):
                continue
            target = activity["target"]
            before, after = activity["before"], activity["after"]
            target_db = float(target["rms_dbfs"])
            before_db, after_db = float(before["rms_dbfs"]), float(after["rms_dbfs"])
            before_start, before_end = float(before["start"]), float(before["end"])
            after_start, after_end = float(after["start"]), float(after["end"])
            if not all(math.isfinite(value) for value in (
                target_db, before_db, after_db, before_start, before_end, after_start, after_end,
            )):
                continue
            if (
                target_db > -50.0
                or before_db - target_db < 20.0
                or after_db - target_db < 20.0
                or before_end <= before_start
                or after_end <= after_start
                or before_start > source["start"]
                or source["start"] - before_end > 2.5
                or after_end < source["end"]
                or after_start - source["end"] > 2.5
            ):
                continue
            before_matches = [
                row for row in speech
                if abs(row["start"] - before_start) <= 0.001
                and abs(row["end"] - before_end) <= 0.001
                and float(row.get("avg_logprob", -99.0)) >= -0.8
                and float(row.get("no_speech_prob", 1.0)) <= 0.2
            ]
            after_matches = [
                row for row in speech
                if abs(row["start"] - after_start) <= 0.001
                and abs(row["end"] - after_end) <= 0.001
                and float(row.get("avg_logprob", -99.0)) >= -0.8
                and float(row.get("no_speech_prob", 1.0)) <= 0.2
            ]
            if not before_matches or not after_matches:
                continue
            return copy.deepcopy(activity)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return None


# User decision A (2026-11-22): a caption that is not plausible as
# speech may be excluded as non-dialogue only under STRICT confirmed
# absence in the official local ASR evidence.
# numeric_symbol_noise_candidate keeps its legacy rule.


STRICT_ABSENCE_BASIS = "strict_local_asr_absence"


STRICT_ABSENCE_REASONS = ("implausible_han_density",)


STRICT_ABSENCE_MARGIN_SECONDS = 0.5


STRICT_ABSENCE_TEXT_SECONDS = 10.0


def _strict_speech_absence(
    source: dict[str, Any], rows: list[dict[str, Any]], report: Any,
) -> dict[str, Any] | None:
    """Prove absence: verified evidence, no ASR line near the cue, no partial text."""
    try:
        reasons = source_anomaly_reasons(source)
        if ("numeric_symbol_noise_candidate" in reasons
                or not any(reason in reasons for reason in STRICT_ABSENCE_REASONS)):
            return None
        if not _evidence_complete(report):
            return None
        start, end = float(source["start"]), float(source["end"])
        if not (math.isfinite(start) and math.isfinite(end)) or end <= start:
            return None
        source_han = _han_text(source.get("text") or "")
        if len(source_han) < 2:
            return None
        # Very dense captions can be corrupt subtitle overlays even when ASR
        # finds no speech in the cue interval. Require measured low energy
        # bracketed by confident speech before excluding this specific case.
        if len(source_han) / max(0.001, end - start) > 20.0:
            measured = _bracketed_low_energy_source_absence(source, report)
            if measured is None:
                return None
        before: list[dict[str, Any]] = []
        after: list[dict[str, Any]] = []
        for row in rows:
            if row["id"] == source["id"]:
                continue
            if row["start"] < start or (row["start"] == start and row["id"] < source["id"]):
                before.append(row)
            else:
                after.append(row)
        gap_before = max(0.0, start - max(row["end"] for row in before)) if before else math.inf
        gap_after = max(0.0, min(row["start"] for row in after) - end) if after else math.inf
        margin_before = min(STRICT_ABSENCE_MARGIN_SECONDS, gap_before)
        margin_after = min(STRICT_ABSENCE_MARGIN_SECONDS, gap_after)
        probe_start, probe_end = max(0.0, start - margin_before), end + margin_after
        if not _evidence_covers(report, [{"start": probe_start, "end": probe_end}]):
            return None
        # Any ASR line, usable or not, touching the probe denies absence.
        if any(_overlap(probe_start, probe_end, raw["start"], raw["end"]) > 0
               for raw in _flatten_asr(report)):
            return None
        window_text = ""
        windows_used: list[dict[str, float]] = []
        for window in report.get("windows") or []:
            left, right = float(window["start"]), float(window["end"])
            if right < start - STRICT_ABSENCE_TEXT_SECONDS or left > end + STRICT_ABSENCE_TEXT_SECONDS:
                continue
            windows_used.append({"start": left, "end": right})
            # A measured audio-activity record for this cue takes precedence:
            # only the bracketed low-energy rule may exclude it (a loud target
            # contradicts absence), so the strict ASR rule defers.
            for activity in window.get("audio_activity") or []:
                if isinstance(activity, dict) and str(activity.get("source_id")) == str(source["id"]):
                    return None
            for value in window.get("segments") or []:
                if isinstance(value, dict):
                    window_text += str(value.get("text") or "")
                    for word in value.get("words") or []:
                        if isinstance(word, dict):
                            window_text += str(word.get("text") or "")
        common, _left, _right = _longest_common_han_substring(source_han, window_text)
        if len(common) >= 2:
            return None
        return {
            "rule": "user_decision_a_2026_11_22",
            "probe_interval": {"start": round(probe_start, 6), "end": round(probe_end, 6)},
            "margins": {"before": round(margin_before, 6), "after": round(margin_after, 6)},
            "asr_lines_in_probe": 0,
            "longest_common_han_with_window_asr": common,
            "windows": windows_used,
            "source_anomaly_reasons": reasons,
        }
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return None


def _build_source_recovery_plan_v1(
    segments: Iterable[Any],
    unresolved_ids: Iterable[int],
    asr_report: dict[str, Any],
) -> dict[str, Any]:
    """Create an auditable plan; never changes segments or translation state."""
    if not isinstance(asr_report, dict):
        asr_report = {}  # corrupted evidence: nothing is recovered and the plan stays partial
    rows = [_segment_row(item) for item in segments]
    by_id = {row["id"]: row for row in rows}
    unresolved = sorted({int(value) for value in unresolved_ids if int(value) in by_id})
    asr_rows = [row for row in _flatten_asr(asr_report) if _asr_is_usable(row)]
    recoveries: list[dict[str, Any]] = []
    non_dialogue: list[dict[str, Any]] = []
    unresolved_after: list[int] = []
    claimed: set[int] = set()
    for identifier in unresolved:
        if identifier in claimed:
            continue
        source = by_id[identifier]
        duration = max(0.001, source["end"] - source["start"])
        candidates: list[tuple[float, dict[str, Any]]] = []
        for asr in asr_rows:
            overlap = _overlap(source["start"], source["end"], asr["start"], asr["end"])
            if overlap <= 0.04:
                continue
            score = overlap / duration + _text_similarity(source["text"], asr["text"])
            candidates.append((score, asr))
        if candidates:
            _score, best = max(candidates, key=lambda value: value[0])
            contextual_correction = _high_confidence_contextual_mass_unit_correction(
                source, best, rows
            )
            if contextual_correction:
                corrected_text, support_ids = contextual_correction
                recovered_start, recovered_end = _aligned_asr_bounds(best, corrected_text)
                recoveries.append({
                    "action": "replace_confusable_mass_unit_from_local_asr",
                    "anchor_id": identifier,
                    "source_ids": [identifier],
                    "text": corrected_text,
                    "start": recovered_start,
                    "end": recovered_end,
                    "original_segments": [source],
                    "evidence": {
                        "type": "local_asr",
                        "verified": True,
                        "engine": str(asr_report.get("engine") or "faster_whisper"),
                        "model_path": str(asr_report.get("model_path") or ""),
                        "asr_segment": best,
                        "text_authority": "high_confidence_unit_match_with_nearby_quantity_context",
                        "source_context_support_ids": support_ids,
                        "unit_substitution": {"source": "金", "candidate": "斤"},
                        "aligned_interval": {"start": recovered_start, "end": recovered_end},
                    },
                })
                claimed.add(identifier)
                continue
            grouped: list[dict[str, Any]] = []
            for row in rows:
                temporal = _overlap(row["start"], row["end"], best["start"], best["end"])
                if temporal <= 0.04:
                    continue
                if temporal / max(0.001, row["end"] - row["start"]) < 0.45:
                    continue
                if _text_similarity(row["text"], best["text"]) < 0.24:
                    continue
                grouped.append(row)
            if not any(row["id"] == identifier for row in grouped):
                grouped.append(source)
            grouped = sorted({row["id"]: row for row in grouped}.values(), key=lambda row: row["id"])
            anchor = grouped[0]["id"]
            source_ids = [row["id"] for row in grouped]
            recovered_text = _reconstruct_source_text(grouped, str(best["text"]))
            if len(HAN_RE.findall(recovered_text)) < 2:
                unresolved_after.append(identifier)
                continue
            recovered_start, recovered_end = _aligned_asr_bounds(best, recovered_text)
            if not any(set(source_ids) & set(item["source_ids"]) for item in recoveries):
                recoveries.append({
                    "action": "replace_or_merge_from_local_asr",
                    "anchor_id": anchor,
                    "source_ids": source_ids,
                    "text": recovered_text,
                    "start": recovered_start,
                    "end": recovered_end,
                    "original_segments": grouped,
                    "evidence": {
                        "type": "local_asr",
                        "verified": True,
                        "engine": str(asr_report.get("engine") or "faster_whisper"),
                        "model_path": str(asr_report.get("model_path") or ""),
                        "asr_segment": best,
                        "text_authority": "source_caption_reconstructed_with_local_asr_alignment",
                        "aligned_interval": {"start": recovered_start, "end": recovered_end},
                    },
                })
            claimed.update(source_ids)
            continue
        reasons = source_anomaly_reasons(source)
        window = _window_for_segment(asr_report, source)
        low_energy_absence = _bracketed_low_energy_source_absence(source, asr_report)
        if (
            ("numeric_symbol_noise_candidate" in reasons and window is not None)
            or low_energy_absence is not None
        ):
            speech_overlap = False
            for asr in asr_rows:
                if _overlap(source["start"], source["end"], asr["start"], asr["end"]) > 0.04:
                    speech_overlap = True
                    break
            if not speech_overlap:
                evidence = {
                    "type": "local_asr_absence",
                    "verified": True,
                    "speech_absent": True,
                    "window": {"start": window.get("start"), "end": window.get("end")},
                    "source_anomaly_reasons": reasons,
                }
                if low_energy_absence is not None and "numeric_symbol_noise_candidate" not in reasons:
                    evidence.update({
                        "absence_basis": "bracketed_low_energy_audio",
                        "audio_activity": low_energy_absence,
                    })
                non_dialogue.append({
                    "action": "exclude_non_dialogue",
                    "source_ids": [identifier],
                    "original_segments": [source],
                    "evidence": evidence,
                })
                claimed.add(identifier)
                continue
        unresolved_after.append(identifier)
    return {
        "schema_version": 1,
        "status": "complete" if asr_report.get("verified") is True else "partial",
        "offline": bool(asr_report.get("offline") is True),
        "recovery_count": len(recoveries),
        "non_dialogue_count": len(non_dialogue),
        "recoveries": recoveries,
        "non_dialogue": non_dialogue,
        "unresolved_ids": unresolved_after,
    }



SOURCE_RECOVERY_CONTRACT_VERSION = "source-recovery-v2"


def _join_source_rows(rows: list[dict[str, Any]]) -> str:
    ordered = sorted(rows, key=lambda row: (row["start"], row["end"], row["id"]))
    if not ordered:
        return ""
    text = ordered[0]["text"]
    for row in ordered[1:]:
        text = _merge_with_overlap(text, row["text"])
    return text


def _source_recovery_action(
    source_rows: list[dict[str, Any]],
    text: str,
    evidence: dict[str, Any],
    *,
    action_name: str = "replace_or_merge_from_local_asr",
) -> dict[str, Any]:
    source_ids = [row["id"] for row in source_rows]
    complete, bounds, support = _complete_asr_alignment(text, source_rows, evidence)
    start = min(row["start"] for row in source_rows)
    end = max(row["end"] for row in source_rows)
    basis = "canonical_envelope"
    if complete and bounds:
        start, end = bounds
        basis = "full_word_alignment"
    segments = support.get("asr_segments") or []
    first = segments[0] if segments else {}
    return {
        "action": action_name,
        "anchor_id": min(source_ids),
        "source_ids": source_ids,
        "text": text,
        "start": start,
        "end": end,
        "original_segments": source_rows,
        "evidence": {
            "type": "local_asr",
            "verified": True,
            "engine": str(evidence.get("engine") or "faster_whisper"),
            "model_path": str(evidence.get("model_path") or ""),
            "asr_segment": first,
            "text_authority": "complete_source_caption_with_local_asr",
            "interval_basis": basis,
            "alignment_support": support,
            "aligned_interval": {"start": start, "end": end},
        },
    }


def _plan_asr_evidence(report: Any) -> dict[str, Any]:
    """Bind ASR data and media content; the consumer validates the media locator."""
    evidence = copy.deepcopy(report) if isinstance(report, dict) else {}
    evidence.pop("media_path", None)
    return evidence


def _source_envelope(rows: list[dict[str, Any]]) -> tuple[float, float]:
    return min(row["start"] for row in rows), max(row["end"] for row in rows)


_ALIGNMENT_NUMERAL_GLYPHS = frozenset(
    "零〇一二三四五六七八九十百千万萬亿億兆两兩"
    "壹贰貳叁參肆伍陆陸柒捌玖拾佰仟廿卅卌"
)


def _alignment_text(text: str) -> str:
    # Matching only: never use this projection as output. Keep every letter,
    # numeric occurrence, sign, currency/percentage marker and decimal separator.
    output = []
    text = str(text or "")

    def numeric(character: str) -> bool:
        return (unicodedata.category(character).startswith("N")
                or character in _ALIGNMENT_NUMERAL_GLYPHS)

    anchors = [(index, character) for index, character in enumerate(text)
               if unicodedata.category(character)[:1] in {"L", "N"}]
    numeric_gaps = set()
    for (left, before), (right, after) in zip(anchors, anchors[1:]):
        if numeric(before) and numeric(after):
            numeric_gaps.update(range(left + 1, right))
    for index, character in enumerate(text):
        category = unicodedata.category(character)
        if category[:1] in {"L", "N"} or index in numeric_gaps:
            output.append(character)
        elif (category in {"Sm", "Sc"}
              or character in "%％‰+-−－﹣×÷=<>/／*＊^#＃@＠_"):
            output.append(character)
        elif character in ".．" and (
            (index > 0 and numeric(text[index - 1]))
            or (index + 1 < len(text) and numeric(text[index + 1]))
        ):
            output.append(character)
    return "".join(output)


def _alignment_atoms(projected: str) -> list[tuple[str, int, int]]:
    """Compare whole numeric spellings, retaining every original ASR position.

    Only a canonical positive 1..9999 coefficient followed by one literal
    万/萬/亿/億 is expanded. No arithmetic parser, scale conversion, leading
    zeros, decimal, sign, approximation, identifier or unit conversion.
    Unsupported atoms remain literal, including their numeric boundaries.
    """
    numeric_syntax = _ALIGNMENT_NUMERAL_GLYPHS | set("点點负負第几幾约約多余餘")

    def in_atom(character: str) -> bool:
        # Retained separators belong to the whole literal atom; they cannot
        # disappear or expose a numeric suffix as an independent match.
        return (not unicodedata.category(character).startswith("L")
                or character in numeric_syntax
                or (character.isascii() and character.isalpha()))

    output: list[tuple[str, int, int]] = []
    cursor = 0
    while cursor < len(projected):
        end = cursor + 1
        if in_atom(projected[cursor]):
            while end < len(projected) and in_atom(projected[end]):
                end += 1
        literal = projected[cursor:end]
        match = re.fullmatch(r"([1-9][0-9]{0,3})([万萬亿億])", literal)
        if match:
            coefficient, scale = match.groups()
            written: list[str] = []
            for index, digit in enumerate(coefficient):
                power = len(coefficient) - index - 1
                if digit == "0":
                    if (written and written[-1] != "零"
                            and any(value != "0" for value in coefficient[index + 1:])):
                        written.append("零")
                    continue
                if not (digit == "1" and power == 1 and not written):
                    written.append("零一二三四五六七八九"[int(digit)])
                written.append(("", "十", "百", "千")[power])
            literal = "".join(written) + scale
        output.append((literal, cursor, end))
        cursor = end
    return output


def _conserved_text_variants(rows: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    pieces = [row["text"] for row in rows]
    literal = "".join(pieces)
    variants = [(literal, [])]
    # Preserve literal repetition by default. The existing split "还有"/"有几万"
    # may share one grammatical 有 only when the complete ASR proves that form.
    # This is not an approximate deduplicator for names, quantities or negations.
    merged = pieces[0]
    overlaps = []
    for row, piece in zip(rows[1:], pieces[1:]):
        if merged.endswith(("还有", "還有")) and re.match(r"有(?:几|幾|\d)", piece):
            overlaps.append({"source_id": row["id"], "text": "有"})
            merged += piece[1:]
        else:
            merged += piece
    if overlaps and merged != literal:
        variants.append((merged, overlaps))
    return variants


def _approved_mass_text(
    item: dict[str, Any], originals: list[dict[str, Any]],
    rows: list[dict[str, Any]], report: dict[str, Any],
) -> str | None:
    if len(originals) != 1 or item.get("action") != "replace_confusable_mass_unit_from_local_asr":
        return None
    for asr in _flatten_asr(report):
        if not _asr_is_usable(asr):
            continue
        correction = _high_confidence_contextual_mass_unit_correction(originals[0], asr, rows)
        if correction and correction[0] == item.get("text"):
            return correction[0]
    return None


def build_source_recovery_plan(
    segments: Iterable[Any], unresolved_ids: Iterable[int], asr_report: dict[str, Any],
    *, decision_rules: Iterable[str] = (),
) -> dict[str, Any]:
    """Produce v2 actions only after preserving all original source content.

    ``decision_rules`` opts in to later user decisions and is stored in the
    plan, so plans saved before a decision replay exactly as they were built.
    """
    from .translation_source_caption_rules import (
        CAPTION_RULES_VERSION, CONFIRMED_ACTION, CONFIRMED_AUDIO_VERSION, NEIGHBOUR_BASIS,
        REPLACE_ACTION, caption_text_groups, caption_text_proof, confirmed_text_proof,
        OWNED_NEIGHBOUR_VERSION, neighbour_ownership_proof, owned_neighbour_ids,
    )
    rules = [value for value in dict.fromkeys(decision_rules)
             if value in (CAPTION_RULES_VERSION, CONFIRMED_AUDIO_VERSION, OWNED_NEIGHBOUR_VERSION)]
    failed_groups: list[list[int]] = []
    rows = [_segment_row(row) for row in segments]
    by_id = {row["id"]: row for row in rows}
    requested = sorted({int(value) for value in unresolved_ids})
    evidence = _plan_asr_evidence(asr_report)
    recoveries: list[dict[str, Any]] = []
    non_dialogue: list[dict[str, Any]] = []
    reasons: dict[int, str] = {}
    claimed: set[int] = set()
    valid = _evidence_complete(evidence) and len(by_id) == len(rows)
    if valid:
        legacy = _build_source_recovery_plan_v1(rows, requested, evidence)
        # Legacy supplies possible groups only. Its cleaned text and intervals
        # are never adopted by v2.
        for proposal in legacy["recoveries"]:
            originals = sorted(
                (by_id[identifier] for identifier in proposal["source_ids"]),
                key=lambda row: (row["start"], row["end"], row["id"]),
            )
            ids = [row["id"] for row in originals]
            if claimed.intersection(ids):
                reasons.update((identifier, "source_group_conflict") for identifier in ids)
                continue
            if not _evidence_covers(evidence, originals):
                reasons.update((identifier, "incomplete_source_window") for identifier in ids)
                continue
            variants = _conserved_text_variants(originals)
            mass_text = _approved_mass_text(proposal, originals, rows, evidence)
            if mass_text is not None:
                variants = [(mass_text, [])]
            selected = None
            for text, overlaps in variants:
                complete, aligned, support = _complete_asr_alignment(text, originals, evidence)
                if complete:
                    selected = text, overlaps, aligned, support
                    break
            if selected is None:
                failed_groups.append(ids)
                reasons.update((identifier, "full_source_asr_agreement_unproven") for identifier in ids)
                continue
            text, overlaps, aligned, support = selected
            left, right = aligned if aligned is not None else _source_envelope(originals)
            if len(originals) == 1 and (text, left, right) == (
                    originals[0]["text"], originals[0]["start"], originals[0]["end"]):
                reasons[ids[0]] = "no_source_change_proven"
                continue
            action = {
                "action": ("replace_confusable_mass_unit_from_local_asr"
                           if mass_text is not None else "replace_or_merge_from_local_asr"),
                "anchor_id": ids[0], "source_ids": ids, "text": text,
                "start": left, "end": right, "original_segments": originals,
                "evidence": {
                    "type": "local_asr", "verified": True,
                    "contract_version": SOURCE_RECOVERY_CONTRACT_VERSION,
                    "engine": evidence["engine"], "model_path": str(evidence.get("model_path") or ""),
                    "text_authority": ("high_confidence_unit_match_with_nearby_quantity_context"
                                       if mass_text is not None else "complete_canonical_source"),
                    "asr_segments": support, "literal_boundary_overlaps": overlaps,
                    "aligned_interval": {"start": left, "end": right},
                    "interval_basis": "full_word_alignment" if aligned is not None else "canonical_envelope",
                    "verification_scope": "source_completeness_and_alignment_not_lexical_truth",
                },
            }
            errors = source_recovery_integrity_errors(
                rows, {"recoveries": [action], "non_dialogue": []}, evidence,
            )
            if errors:
                reasons.update((identifier, errors[0]) for identifier in ids)
                continue
            recoveries.append(action)
            claimed.update(ids)
        for proposal in legacy["non_dialogue"]:
            if claimed.intersection(proposal["source_ids"]):
                continue
            errors = source_recovery_integrity_errors(
                rows, {"recoveries": [], "non_dialogue": [proposal]}, evidence,
            )
            if errors:
                reasons.update((identifier, errors[0]) for identifier in proposal["source_ids"])
                continue
            action = copy.deepcopy(proposal)
            action["evidence"]["contract_version"] = SOURCE_RECOVERY_CONTRACT_VERSION
            non_dialogue.append(action)
            claimed.update(action["source_ids"])
        # User decision A: strict confirmed absence for captions not plausible
        # as speech. Anything with nearby ASR speech or partial text stays out.
        for identifier in requested:
            if identifier in claimed or identifier not in by_id:
                continue
            original = by_id[identifier]
            proof = _strict_speech_absence(original, rows, evidence)
            if proof is None:
                continue
            action = {
                "action": "exclude_non_dialogue",
                "source_ids": [identifier],
                "original_segments": [original],
                "evidence": {
                    "type": "local_asr_absence", "verified": True, "speech_absent": True,
                    "contract_version": SOURCE_RECOVERY_CONTRACT_VERSION,
                    "absence_basis": STRICT_ABSENCE_BASIS,
                    "strict_absence": proof,
                    "source_anomaly_reasons": list(proof["source_anomaly_reasons"]),
                },
            }
            errors = source_recovery_integrity_errors(
                rows, {"recoveries": [], "non_dialogue": [action]}, evidence,
            )
            if errors:
                reasons.setdefault(identifier, errors[0])
                continue
            non_dialogue.append(action)
            claimed.add(identifier)
        if rules:
            # User decisions 2026-11-25: text first, so a real line is never
            # dropped as a ghost; whatever is not proven stays blocked.
            pending = [value for value in requested if value not in claimed and value in by_id]
            for ids in caption_text_groups(pending, rows):
                if claimed.intersection(ids):
                    continue
                proof, kind = None, REPLACE_ACTION
                authority = "high_confidence_local_asr_user_decision"
                if CAPTION_RULES_VERSION in rules:
                    proof = caption_text_proof(ids, rows, evidence)
                if proof is None and CONFIRMED_AUDIO_VERSION in rules:
                    proof, kind = confirmed_text_proof(ids, rows, evidence), CONFIRMED_ACTION
                    authority = "user_heard_audio_with_local_asr_agreement"
                if proof is None:
                    continue
                action = {
                    "action": kind, "anchor_id": ids[0], "source_ids": list(ids),
                    "text": proof["text"], "start": proof["start"], "end": proof["end"],
                    "original_segments": [by_id[value] for value in ids],
                    "evidence": {
                        "type": "local_asr", "verified": True,
                        "contract_version": SOURCE_RECOVERY_CONTRACT_VERSION,
                        "engine": evidence["engine"], "model_path": str(evidence.get("model_path") or ""),
                        "text_authority": authority,
                        "caption_text": proof,
                    },
                }
                if source_recovery_integrity_errors(
                    rows, {"recoveries": [action], "non_dialogue": [], "decision_rules": rules}, evidence,
                ):
                    continue
                recoveries.append(action)
                claimed.update(ids)
            for identifier in pending:
                if identifier in claimed or CAPTION_RULES_VERSION not in rules:
                    continue
                proof = neighbour_ownership_proof(by_id[identifier], rows, evidence)
                if proof is None:
                    continue
                action = {
                    "action": "exclude_non_dialogue", "source_ids": [identifier],
                    "original_segments": [by_id[identifier]],
                    "evidence": {
                        "type": "local_asr_absence", "verified": True, "speech_absent": True,
                        "contract_version": SOURCE_RECOVERY_CONTRACT_VERSION,
                        "absence_basis": NEIGHBOUR_BASIS, "neighbour_ownership": proof,
                        "source_anomaly_reasons": source_anomaly_reasons(by_id[identifier]),
                    },
                }
                if source_recovery_integrity_errors(
                    rows, {"recoveries": [], "non_dialogue": [action], "decision_rules": rules}, evidence,
                ):
                    continue
                non_dialogue.append(action)
                claimed.add(identifier)
    for identifier in requested:
        if identifier not in claimed:
            reasons.setdefault(identifier, "no_complete_source_evidence" if valid else "asr_collection_incomplete")
    for identifier in claimed:
        reasons.pop(identifier, None)
    if OWNED_NEIGHBOUR_VERSION in rules:
        for identifier in owned_neighbour_ids(requested, claimed, failed_groups, non_dialogue):
            if reasons.get(identifier) == "full_source_asr_agreement_unproven":
                reasons.pop(identifier)
    unresolved = sorted(identifier for identifier in reasons
                        if identifier in set(requested))
    return {
        "schema_version": 2, "contract_version": SOURCE_RECOVERY_CONTRACT_VERSION,
        "status": "complete" if valid and not unresolved else "partial",
        "offline": evidence.get("offline") is True,
        "requested_ids": requested, "asr_evidence": evidence,
        "recovery_count": len(recoveries), "non_dialogue_count": len(non_dialogue),
        "recoveries": recoveries, "non_dialogue": non_dialogue,
        "unresolved_ids": unresolved,
        "unresolved_reasons": {str(identifier): reasons[identifier] for identifier in unresolved},
        **({"decision_rules": rules} if rules else {}),
    }


def apply_source_recovery_plan(
    segments: Iterable[Any], plan: dict[str, Any], *, asr_report: dict[str, Any] | None = None,
) -> dict[str, list[int]]:
    """Apply only an exact replay with conserved source snapshots and intervals."""
    empty = {"anchor_ids": [], "excluded_ids": []}
    if not isinstance(plan, dict):
        return empty
    items = list(segments)
    evidence = asr_report if asr_report is not None else plan.get("asr_evidence")
    if not isinstance(evidence, dict):
        return empty
    rebuilt = rebuild_source_recovery_plan(items, plan, evidence)
    if rebuilt is None or rebuilt != plan or source_recovery_integrity_errors(items, plan, evidence):
        return empty
    return _apply_source_recovery_plan_v1(items, plan)


def _apply_source_recovery_plan_v1(segments: Iterable[Any], plan: dict[str, Any]) -> dict[str, list[int]]:
    """Apply only already verified plan actions to mutable segment objects."""
    by_id = {int(_read(item, "id", 0) or 0): item for item in segments}
    anchors: list[int] = []
    excluded: list[int] = []
    if not isinstance(plan, dict):
        return {"anchor_ids": [], "excluded_ids": []}
    recoveries = plan.get("recoveries")
    for item in recoveries if isinstance(recoveries, list) else []:
        evidence = item.get("evidence") if isinstance(item, dict) else None
        if not isinstance(evidence, dict) or evidence.get("verified") is not True or evidence.get("type") != "local_asr":
            continue
        try:
            recovered_start, recovered_end = float(item.get("start") or 0.0), float(item.get("end") or 0.0)
        except (TypeError, ValueError):
            continue
        if (
            not str(item.get("text") or "").strip()
            or not (math.isfinite(recovered_start) and math.isfinite(recovered_end))
            or recovered_end <= recovered_start
        ):
            continue
        anchor_id = int(item.get("anchor_id") or 0)
        anchor = by_id.get(anchor_id)
        if anchor is None:
            continue
        setattr(anchor, "text", str(item.get("text") or "").strip())
        setattr(anchor, "start", float(item.get("start") or 0.0))
        setattr(anchor, "end", float(item.get("end") or 0.0))
        setattr(anchor, "translated_text", "")
        setattr(anchor, "tts_text", "")
        setattr(anchor, "quality_issues", [])
        setattr(anchor, "translation_status", "source_recovered_pending_translation")
        setattr(anchor, "source_recovery", {
            "verified": True,
            "evidence_type": "local_asr",
            "source_ids": [int(value) for value in item.get("source_ids") or []],
            "original_segments": list(item.get("original_segments") or []),
            "evidence": evidence,
        })
        anchors.append(anchor_id)
        for source_id in item.get("source_ids") or []:
            source_id = int(source_id)
            if source_id == anchor_id or source_id not in by_id:
                continue
            child = by_id[source_id]
            setattr(child, "translated_text", "")
            setattr(child, "tts_text", "")
            setattr(child, "quality_issues", [])
            setattr(child, "translation_status", "source_superseded")
            setattr(child, "source_recovery", {
                "verified": True,
                "evidence_type": "local_asr",
                "anchor_id": anchor_id,
                "source_ids": [int(value) for value in item.get("source_ids") or []],
            })
            excluded.append(source_id)
    non_dialogue = plan.get("non_dialogue")
    for item in non_dialogue if isinstance(non_dialogue, list) else []:
        evidence = item.get("evidence") if isinstance(item, dict) else None
        if not isinstance(evidence, dict) or evidence.get("verified") is not True or evidence.get("speech_absent") is not True:
            continue
        for source_id in item.get("source_ids") or []:
            source_id = int(source_id)
            segment = by_id.get(source_id)
            if segment is None:
                continue
            setattr(segment, "translated_text", "")
            setattr(segment, "tts_text", "")
            setattr(segment, "quality_issues", [])
            setattr(segment, "translation_status", "source_non_dialogue")
            setattr(segment, "source_recovery", {
                "verified": True,
                "evidence_type": "local_asr_absence",
                "speech_absent": True,
                "evidence": evidence,
            })
            excluded.append(source_id)
    return {"anchor_ids": sorted(set(anchors)), "excluded_ids": sorted(set(excluded))}


def rebuild_source_recovery_plan(
    segments: Iterable[Any], plan: dict[str, Any], report: dict[str, Any],
) -> dict[str, Any] | None:
    """Replay the declared producer; v1 replay never implies v1 integrity."""
    try:
        rows = [_segment_row(row) for row in segments]
        known = {row["id"] for row in rows}
        if type(plan.get("schema_version")) is not int:
            return None
        if plan["schema_version"] == 2:
            requested = plan.get("requested_ids")
            if (plan.get("contract_version") != SOURCE_RECOVERY_CONTRACT_VERSION
                    or plan.get("asr_evidence") != _plan_asr_evidence(report) or not isinstance(requested, list)
                    or len(set(requested)) != len(requested)
                    or any(type(value) is not int or value not in known for value in requested)):
                return None
            saved_rules = plan.get("decision_rules", [])
            if not isinstance(saved_rules, list) or any(type(value) is not str for value in saved_rules):
                return None
            return build_source_recovery_plan(rows, requested, report, decision_rules=saved_rules)
        if plan["schema_version"] == 1:
            selected = set(plan["unresolved_ids"])
            for item in [*plan["recoveries"], *plan["non_dialogue"]]:
                selected.update(item["source_ids"])
            if any(type(value) is not int or value not in known for value in selected):
                return None
            return _build_source_recovery_plan_v1(rows, sorted(selected), report)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    return None


def source_recovery_integrity_errors(
    segments: Iterable[Any], plan: dict[str, Any], report: dict[str, Any],
) -> list[str]:
    """Check conservation and coverage independently of a successful ASR run."""
    if not _evidence_complete(report):
        return ["ASR_COLLECTION_INCOMPLETE"]
    try:
        rows = [_segment_row(row) for row in segments]
        by_id = {row["id"]: row for row in rows}
        if len(by_id) != len(rows):
            return ["SOURCE_IDS_DUPLICATED"]
        errors = []
        claimed: set[int] = set()
        for kind in ("recoveries", "non_dialogue"):
            items = plan.get(kind)
            if not isinstance(items, list):
                return ["PLAN_STRUCTURE_INVALID"]
            for item in items:
                if not isinstance(item, dict):
                    return ["PLAN_STRUCTURE_INVALID"]
                ids, originals = item.get("source_ids"), item.get("original_segments")
                if (not isinstance(ids, list) or not ids or not isinstance(originals, list)
                        or len(ids) != len(set(ids)) or len(ids) != len(originals)
                        or [row.get("id") for row in originals] != ids
                        or any(type(identifier) is not int or identifier not in by_id for identifier in ids)
                        or any(original != by_id[original["id"]] for original in originals)):
                    return ["ORIGINAL_SOURCE_SNAPSHOT_MISMATCH"]
                if claimed.intersection(ids):
                    return ["SOURCE_IDS_CLAIMED_TWICE"]
                claimed.update(ids)
                label = ",".join(map(str, ids))
                if not _evidence_covers(report, originals):
                    errors.append("INCOMPLETE_SOURCE_WINDOW:" + label)
                    continue
                if kind == "non_dialogue":
                    if len(originals) != 1:
                        errors.append("SPEECH_ABSENCE_UNPROVEN:" + label)
                        continue
                    original = originals[0]
                    reasons = source_anomaly_reasons(original)
                    speech_overlap = any(
                        _overlap(original["start"], original["end"], raw["start"], raw["end"]) > 0
                        for raw in _flatten_asr(report)
                    )
                    legacy_noise = (
                        "numeric_symbol_noise_candidate" in reasons
                        and _window_for_segment(report, original) is not None
                    )
                    measured_absence = _bracketed_low_energy_source_absence(original, report)
                    evidence = item.get("evidence") or {}
                    measured_action_valid = (
                        evidence.get("absence_basis") == "bracketed_low_energy_audio"
                        and evidence.get("audio_activity") == measured_absence
                        and measured_absence is not None
                    )
                    strict_absence = (
                        _strict_speech_absence(original, rows, report)
                        if evidence.get("absence_basis") == STRICT_ABSENCE_BASIS else None
                    )
                    strict_action_valid = (
                        strict_absence is not None
                        and evidence.get("strict_absence") == strict_absence
                    )
                    if evidence.get("absence_basis") == "neighbour_speech_owns_interval":
                        from .translation_source_caption_rules import (
                            CAPTION_RULES_VERSION, neighbour_ownership_proof,
                        )
                        owned = (
                            neighbour_ownership_proof(original, rows, report)
                            if CAPTION_RULES_VERSION in (plan.get("decision_rules") or []) else None
                        )
                        if owned is None or evidence.get("neighbour_ownership") != owned:
                            errors.append("NEIGHBOUR_OWNERSHIP_UNPROVEN:" + label)
                        continue
                    if speech_overlap or not (legacy_noise or measured_action_valid or strict_action_valid):
                        errors.append("SPEECH_ABSENCE_UNPROVEN:" + label)
                    continue
                text = item.get("text")
                if type(text) is not str or not text.strip():
                    errors.append("SOURCE_TEXT_INVALID:" + label)
                    continue
                from .translation_source_caption_rules import (
                    CAPTION_RULES_VERSION, CONFIRMED_ACTION, CONFIRMED_AUDIO_VERSION,
                    REPLACE_ACTION, caption_text_proof, confirmed_text_proof,
                )
                if item.get("action") in (REPLACE_ACTION, CONFIRMED_ACTION):
                    wanted, prove = (
                        (CAPTION_RULES_VERSION, caption_text_proof)
                        if item["action"] == REPLACE_ACTION
                        else (CONFIRMED_AUDIO_VERSION, confirmed_text_proof)
                    )
                    proof = (
                        prove(ids, rows, report)
                        if wanted in (plan.get("decision_rules") or []) else None
                    )
                    if (proof is None or (item.get("evidence") or {}).get("caption_text") != proof
                            or (text, item.get("start"), item.get("end"))
                            != (proof["text"], proof["start"], proof["end"])):
                        errors.append("CAPTION_TEXT_UNPROVEN:" + label)
                    continue
                variants = _conserved_text_variants(originals)
                ordinary = any(text == value for value, _overlaps in variants)
                mass_text = _approved_mass_text(item, originals, rows, report)
                if not ordinary and mass_text is None:
                    errors.append("SOURCE_CONTENT_REMOVED_OR_CHANGED:" + label)
                    continue
                complete, aligned, _support = _complete_asr_alignment(text, originals, report)
                # Shared 有 is permitted only with complete direct ASR support.
                if text != variants[0][0] and ordinary and not complete:
                    errors.append("BOUNDARY_OVERLAP_UNPROVEN:" + label)
                    continue
                left, right = float(item["start"]), float(item["end"])
                if not (math.isfinite(left) and math.isfinite(right)) or right <= left:
                    errors.append("RECOVERY_INTERVAL_INVALID:" + label)
                    continue
                if not _evidence_covers(report, [{"start": left, "end": right}]):
                    errors.append("RECOVERY_INTERVAL_OUTSIDE_EVIDENCE:" + label)
                    continue
                source_start, source_end = _source_envelope(originals)
                contains_original = left <= source_start and right >= source_end
                contains_full_alignment = bool(
                    complete and aligned is not None
                    and left <= aligned[0] + 0.000001 and right >= aligned[1] - 0.000001
                )
                if not contains_original and not contains_full_alignment:
                    errors.append("RECOVERY_INTERVAL_DROPS_SOURCE:" + label)
        return errors
    except (KeyError, TypeError, ValueError, OverflowError):
        return ["PLAN_STRUCTURE_INVALID"]


def is_evidence_backed_exclusion(item: Any) -> bool:
    status = str(_read(item, "translation_status", "") or "")
    evidence = _read(item, "source_recovery", {}) or {}
    if not isinstance(evidence, dict) or evidence.get("verified") is not True:
        return False
    if status == "source_superseded":
        if evidence.get("evidence_type") != "local_asr":
            return False
        try:
            return int(evidence.get("anchor_id") or 0) > 0
        except (TypeError, ValueError, OverflowError):
            # Ancora corrompida ('abc', NaN...) nao e evidencia: falha fechado em vez de levantar.
            return False
    if status == "source_non_dialogue":
        if evidence.get("evidence_type") != "local_asr_absence" or evidence.get("speech_absent") is not True:
            return False
        detail = evidence.get("evidence")
        if isinstance(detail, dict) and detail.get("absence_basis") == "neighbour_speech_owns_interval":
            from .translation_source_caption_rules import ghost_proof_recorded
            return ghost_proof_recorded(detail)
        if isinstance(detail, dict) and detail.get("absence_basis") == "strict_local_asr_absence":
            # Decision A exclusions count only with their recorded strict proof.
            proof = detail.get("strict_absence")
            return bool(
                detail.get("verified") is True
                and detail.get("speech_absent") is True
                and isinstance(proof, dict)
                and proof.get("asr_lines_in_probe") == 0
                and isinstance(proof.get("longest_common_han_with_window_asr"), str)
                and len(proof["longest_common_han_with_window_asr"]) < 2
            )
        return True
    return False
