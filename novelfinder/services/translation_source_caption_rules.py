"""User decisions 2026-11-25 for defective auto-captions, proven by local ASR.

Rule 1 (ghost): a short, implausibly dense caption is dropped only when the ASR
speech in its interval belongs to the neighbouring captions and the caption has
no text in common with the audio.
Rule 2 (text): a wrong caption takes the ASR text only under high confidence and
when nothing heard in the audio is lost; numbers and negations must not change.
The result still needs translation and every deterministic gate. All proofs are
recomputed by the integrity check, never trusted from the saved plan.
Rule 3 (confirmed): a caption listed in CONFIRMED_AUDIO takes the text the user
heard in that exact interval, and only while the local ASR still agrees with it
in all but one syllable. It never applies to any other caption.
"""
from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Any

CAPTION_RULES_VERSION = "user-decision-2026-11-25-v1"
CONFIRMED_AUDIO_VERSION = "user-heard-audio-2026-11-25-v1"
# A caption that was never pending, only listed because a trial group joined it
# to a ghost, is released when the same ASR proof names it as owner of the speech.
OWNED_NEIGHBOUR_VERSION = "owned-neighbour-of-proven-ghost-2026-11-25-v1"
CONFIRMED_ACTION = "replace_caption_text_from_user_heard_audio"
# YyCyiKgR1xU 4:12:58: the user listened and confirmed 半天 on 2026-11-25.
CONFIRMED_AUDIO: tuple[dict[str, Any], ...] = (
    {"start": 15178.504, "end": 15179.969, "caption": "还要犹豫半眼的千金",
     "text": "还要犹豫半天的千金。", "before": "那些平时买个几十万包", "after": "跟明小姐能比吗"},
)
NEIGHBOUR_BASIS = "neighbour_speech_owns_interval"
REPLACE_ACTION = "replace_caption_text_from_local_asr"

TEXT_SECONDS = 10.0
GHOST_MAX_SECONDS = 0.35
GHOST_MIN_COVERAGE = 0.8
OWNER_MIN_MATCH = 0.65
NEIGHBOUR_MAX_GAP = 0.5
REPLACE_MIN_SIMILARITY = 0.7
REPLACE_MIN_DROPPED_HEARD = 0.6
_GUARDED = re.compile(r"[0-9A-Za-z零〇一二三四五六七八九十百千万亿两几半不没無无未别非勿莫]")


@lru_cache(maxsize=1)
def _converter() -> Any:
    try:
        from opencc import OpenCC
        return OpenCC("t2s")
    except Exception:
        return None  # traditional ASR text then simply matches less: fails closed


def _han(text: Any) -> str:
    from .translation_source_recovery import _han_text
    value = _han_text(str(text or ""))
    converter = _converter()
    return str(converter.convert(value)) if converter is not None and value else value


def _sounds(text: Any) -> list[str]:
    """Toneless syllables: ASR confuses homophones, so ownership compares sound."""
    from pypinyin import lazy_pinyin  # missing dependency -> no proof (see callers)
    return [str(value) for value in lazy_pinyin(_han(text))]


def _matched(needle: Any, haystack: Any, minimum: int = 1) -> int:
    blocks = SequenceMatcher(None, needle, haystack, autojunk=False).get_matching_blocks()
    return sum(block.size for block in blocks if block.size >= minimum)


def _longest(left: Any, right: Any) -> int:
    return SequenceMatcher(None, left, right, autojunk=False).find_longest_match(
        0, len(left), 0, len(right)).size


def _dense(row: dict[str, Any]) -> bool:
    from .translation_source_recovery import source_anomaly_reasons
    return "implausible_han_density" in source_anomaly_reasons(row)


def _owners(line: dict[str, Any], rows: list[dict[str, Any]], skip: set[int]) -> list[int]:
    """Plausible captions that carry this ASR line; empty when not proven."""
    from .translation_source_recovery import _overlap
    near = sorted(
        (row for row in rows if row["id"] not in skip and not _dense(row)
         and _overlap(line["start"], line["end"], row["start"], row["end"]) > 0.04),
        key=lambda row: (row["start"], row["end"], row["id"]),
    )
    try:
        heard = _sounds(line["text"])
        # Both ways: garbage ASR over several captions does not own them.
        strong = float(line["avg_logprob"]) >= -0.5 and float(line["no_speech_prob"]) <= 0.6
        # Captions only grazing the line are neighbours of it, not part of it.
        inside = [row for row in near if _overlap(line["start"], line["end"], row["start"], row["end"])
                  >= 0.5 * (row["end"] - row["start"])]
        written = [value for row in inside for value in _sounds(row["text"])]
    except (ImportError, KeyError, TypeError, ValueError):
        return []
    if len(heard) < 2 or not written or not strong:
        return []
    matched = _matched(heard, written)
    if matched / len(heard) < OWNER_MIN_MATCH or matched / len(written) < OWNER_MIN_MATCH:
        return []
    return [row["id"] for row in inside]


def _neighbours(
    ids: set[int], rows: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    ordered = sorted(rows, key=lambda row: (row["start"], row["end"], row["id"]))
    places = [index for index, row in enumerate(ordered) if row["id"] in ids]
    if not places or places[-1] - places[0] + 1 != len(places):
        return None
    if places[0] == 0 or places[-1] + 1 >= len(ordered):
        return None
    return ordered[places[0] - 1], ordered[places[-1] + 1]


def _near_text(lines: list[dict[str, Any]], start: float, end: float) -> str:
    return "".join(
        _han(line["text"]) for line in lines
        if line["end"] > start - TEXT_SECONDS and line["start"] < end + TEXT_SECONDS
    )


def neighbour_ownership_proof(
    source: dict[str, Any], rows: list[dict[str, Any]], report: Any,
) -> dict[str, Any] | None:
    from .translation_source_recovery import (
        _asr_is_usable, _evidence_complete, _evidence_covers, _flatten_asr, _overlap,
    )
    try:
        start, end = float(source["start"]), float(source["end"])
        text = _han(source["text"])
        if (not _evidence_complete(report) or not 0 < end - start <= GHOST_MAX_SECONDS
                or len(text) < 2 or not _dense(source)
                or not _evidence_covers(report, [{"start": start, "end": end}])):
            return None
        sides = _neighbours({source["id"]}, rows)
        if (sides is None or start - sides[0]["end"] > NEIGHBOUR_MAX_GAP
                or sides[1]["start"] - end > NEIGHBOUR_MAX_GAP):
            return None
        lines = _flatten_asr(report)
        touching = sorted(
            (line for line in lines if _overlap(start, end, line["start"], line["end"]) > 0),
            key=lambda line: (line["start"], line["end"]),
        )
        if not touching or not all(_asr_is_usable(line) for line in touching):
            return None
        owners = [_owners(line, rows, {source["id"]}) for line in touching]
        if not all(owners):
            return None
        covered, cursor = 0.0, start
        for line in touching:
            left, right = max(cursor, line["start"]), min(end, line["end"])
            if right > left:
                covered += right - left
                cursor = right
        if covered / (end - start) < GHOST_MIN_COVERAGE:
            return None
        common = _longest(_sounds(text), _sounds(_near_text(lines, start, end)))
        if common >= 2:
            return None
        return {
            "rule": CAPTION_RULES_VERSION,
            "asr_lines": [
                {"start": line["start"], "end": line["end"], "text": line["text"], "owner_ids": ids}
                for line, ids in zip(touching, owners)
            ],
            "covered_ratio": round(covered / (end - start), 6),
            "longest_common_syllables": common,
        }
    except (ImportError, KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return None


def ghost_proof_recorded(detail: Any) -> bool:
    if not isinstance(detail, dict):
        return False
    proof = detail.get("neighbour_ownership")
    if not isinstance(proof, dict):
        return False
    lines, common = proof.get("asr_lines"), proof.get("longest_common_syllables")
    return bool(
        detail.get("verified") is True and detail.get("speech_absent") is True
        and proof.get("rule") == CAPTION_RULES_VERSION
        and isinstance(lines, list) and lines
        and all(isinstance(line, dict) and line.get("owner_ids") for line in lines)
        and type(common) is int and common < 2
    )


def owned_neighbour_ids(
    requested: list[int], claimed: set[int], failed_groups: list[list[int]],
    non_dialogue: list[dict[str, Any]],
) -> set[int]:
    owners: dict[int, set[int]] = {}
    for item in non_dialogue:
        proof = item["evidence"].get("neighbour_ownership")
        if item["evidence"].get("absence_basis") == NEIGHBOUR_BASIS and isinstance(proof, dict):
            owners[item["source_ids"][0]] = {
                identifier for line in proof["asr_lines"] for identifier in line["owner_ids"]
            }
    wanted = set(requested)
    released: set[int] = set()
    for identifier in {value for group in failed_groups for value in group} - wanted - claimed:
        groups = [group for group in failed_groups if identifier in group]
        if all(
            (members := wanted.intersection(group)) and members <= claimed
            and any(identifier in owners.get(member, set()) for member in members)
            and all(member in owners for member in members)
            for group in groups
        ):
            released.add(identifier)
    return released


def _high_confidence(line: dict[str, Any], *, contained: bool) -> bool:
    words = line.get("words")
    if not isinstance(words, list) or not words:
        return False
    values = [float(word["probability"]) for word in words]
    return bool(
        _han("".join(str(word["text"]) for word in words)) == _han(line["text"])
        and min(values) >= 0.85 and sum(values) / len(values) >= 0.9
        and float(line["avg_logprob"]) >= -0.4
        # The no-speech score is per decoded window. Text the caption also
        # spells out verbatim is a second, independent confirmation.
        and float(line["no_speech_prob"]) <= (0.6 if contained else 0.2)
    )


def _confirmed_entry(
    group: list[dict[str, Any]], sides: tuple[dict[str, Any], dict[str, Any]],
) -> dict[str, Any] | None:
    for entry in CONFIRMED_AUDIO:
        if (len(group) == 1 and abs(group[0]["start"] - float(entry["start"])) < 0.002
                and abs(group[0]["end"] - float(entry["end"])) < 0.002
                and [_han(row["text"]) for row in (sides[0], group[0], sides[1])]
                == [entry["before"], entry["caption"], entry["after"]]):
            return entry
    return None


def confirmed_text_proof(
    ids: list[int], rows: list[dict[str, Any]], report: Any,
) -> dict[str, Any] | None:
    return caption_text_proof(ids, rows, report, confirmed=True)


def caption_text_proof(
    ids: list[int], rows: list[dict[str, Any]], report: Any, *, confirmed: bool = False,
) -> dict[str, Any] | None:
    from .translation_source_recovery import (
        _evidence_complete, _evidence_covers, _flatten_asr, _overlap,
    )
    try:
        members = set(ids)
        group = sorted((row for row in rows if row["id"] in members),
                       key=lambda row: (row["start"], row["end"], row["id"]))
        if (not group or len(group) != len(ids) or not _evidence_complete(report)
                or not _evidence_covers(report, group)):
            return None
        start, end = group[0]["start"], max(row["end"] for row in group)
        sides = _neighbours(members, rows)
        if sides is None:
            return None
        lines = sorted(_flatten_asr(report), key=lambda line: (line["start"], line["end"]))

        def mostly(line: dict[str, Any], row: dict[str, Any]) -> bool:
            return (_overlap(line["start"], line["end"], row["start"], row["end"])
                    >= 0.5 * max(0.001, row["end"] - row["start"]))

        chosen = [line for line in lines if all(mostly(line, row) for row in group)]
        if len(chosen) != 1:
            return None
        line = chosen[0]
        if any(mostly(line, row) for row in rows if row["id"] not in members):
            return None
        # Any other speech inside the captions must belong to a neighbour.
        if not all(
            _owners(item, rows, members) for item in lines
            if item is not line and _overlap(start, end, item["start"], item["end"]) > 0.1
        ):
            return None
        # The surrounding speech must line up with the surrounding captions.
        position = lines.index(line)
        if position == 0 or position + 1 >= len(lines):
            return None
        if (not _owners(lines[position - 1], rows, members)
                or not _owners(lines[position + 1], rows, members)):
            return None
        heard = _han(line["text"])
        caption = "".join(_han(row["text"]) for row in group)
        left, right = max(line["start"], sides[0]["end"]), min(line["end"], sides[1]["start"])
        if (len(heard) < 4 or heard == caption or right <= left
                or not 1.0 <= len(heard) / (right - left) <= 12.0):
            return None
        if confirmed:
            entry = _confirmed_entry(group, sides)
            if entry is None:
                return None
            text = str(entry["text"])
            said, sounds = _sounds(text), _sounds(line["text"])
            agree = _matched(said, sounds)
            if (len(said) != len(sounds) or agree < len(said) - 1
                    or Counter(_GUARDED.findall(text)) != Counter(_GUARDED.findall(group[0]["text"]))
                    or not _high_confidence(line, contained=False)):
                return None
            return {
                "rule": CONFIRMED_AUDIO_VERSION, "mode": "user_heard", "text": text,
                "start": group[0]["start"], "end": group[0]["end"],
                "asr_line": {"start": line["start"], "end": line["end"], "text": line["text"]},
                "matching_syllables": agree,
            }
        contained = heard in caption and all(_dense(row) for row in group)
        ratio: float | None = None
        if contained:
            # What the caption loses must be heard elsewhere nearby.
            place = caption.index(heard)
            dropped = [caption[:place], caption[place + len(heard):]]
            near = _near_text([item for item in lines if item is not line], start, end)
            total = sum(len(piece) for piece in dropped)
            ratio = sum(_matched(piece, near, 2) for piece in dropped if piece) / total
            if ratio < REPLACE_MIN_DROPPED_HEARD:
                return None
        elif (
            len(group) != 1 or abs(len(heard) - len(caption)) > 1
            or SequenceMatcher(None, heard, caption, autojunk=False).ratio() < REPLACE_MIN_SIMILARITY
            or Counter(_GUARDED.findall(str(line["text"]))) != Counter(_GUARDED.findall(group[0]["text"]))
        ):
            return None
        if not _high_confidence(line, contained=contained):
            return None
        return {
            "rule": CAPTION_RULES_VERSION, "mode": "contained" if contained else "similar",
            "text": str(line["text"]).strip(), "start": round(left, 6), "end": round(right, 6),
            "asr_line": {"start": line["start"], "end": line["end"], "text": line["text"]},
            "dropped_text_heard_ratio": None if ratio is None else round(ratio, 6),
        }
    except (ImportError, KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return None


def caption_text_groups(ids: list[int], rows: list[dict[str, Any]]) -> list[list[int]]:
    """Runs of adjacent unresolved captions, longest first, then single ones."""
    wanted = set(ids)
    ordered = sorted(rows, key=lambda row: (row["start"], row["end"], row["id"]))
    runs: list[list[int]] = []
    previous = False
    for row in ordered:
        if row["id"] in wanted:
            if previous:
                runs[-1].append(row["id"])
            else:
                runs.append([row["id"]])
        previous = row["id"] in wanted
    groups = [run for run in runs if 2 <= len(run) <= 3]
    return groups + [[identifier] for run in runs for identifier in run]
