"""Automatic decision for flagged source captions, authorized by the user on 2026-11-26.

The user asked that this check stop waiting for a person ("quanto a revisao
voce mesmo faz e da decisao final tudo automatico"). A flagged caption is
accepted only when two different cached local Whisper models independently
hear exactly the caption's words and numbers, at the caption's time. Anything
else stays blocked. The receipt is marked "automatic" and never claims that a
person listened.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unicodedata
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

AUTO_POLICY_VERSION = "caption-source-auto-two-asr-agreement-2026-11-26-v3"
MAX_CAPTIONS = 20
AUTHORIZATION = (
    "Usuario no chat do Claude Code, 2026-11-26: "
    "'quanto a revisao voce mesmo faz e da decisao final tudo automatico'"
)
MODEL_FAMILIES = ("faster-whisper-medium", "faster-whisper-small")
CLIP_BEFORE = 2.0          # audio context given to the models
CLIP_AFTER = 2.5
CORE_BEFORE = 0.25         # a word starting in [start-0.25, end+0.3] belongs to the caption
CORE_AFTER = 0.3
MAX_START_OFFSET = 0.75    # first heard word may start this far from the caption start
MAX_END_OVERRUN = 1.5      # last heard word may end this long after the caption end
MIN_CAPTION_COVERAGE = 0.6
MAX_VALUE = 10 ** 12

_SMALL_UNITS = {"十": 10, "百": 100, "千": 1000}
_BIG_UNITS = {"万": 10_000, "亿": 100_000_000}
_DIGIT_HAN = "零一二三四五六七八九"
_TRADITIONAL = str.maketrans({"兩": "两", "萬": "万", "億": "亿", "〇": "零"})
_ARABIC = re.compile(
    r"[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?[十百千万亿]*%?"
    r"|[0-9]+(?:\.[0-9]+)?[十百千万亿]*%?"
)
_NEGATIVE = re.compile(r"[-−]\s*[0-9零一二两三四五六七八九十]")
_SPOKEN_SYMBOLS = set("%‰٪°′″$€¥£+-−=/:×.#@&*")


class UnsupportedText(ValueError):
    """Text whose spoken form this policy cannot state with certainty."""


def _section_han(value: int) -> str:
    out, zero = "", False
    for unit, size in (("千", 1000), ("百", 100), ("十", 10), ("", 1)):
        digit = value // size % 10
        if digit:
            out += ("零" if zero and out else "") + _DIGIT_HAN[digit] + unit
            zero = False
        else:
            zero = True
    return out


def int_to_han(value: int) -> str:
    """Canonical Chinese reading of a whole number below 10**12 (2 written as 二)."""
    if not 0 <= value < MAX_VALUE:
        raise UnsupportedText("NUMBER_OUT_OF_RANGE")
    if value == 0:
        return "零"
    out = ""
    for number, unit in ((value // 100_000_000, "亿"), (value // 10_000 % 10_000, "万"),
                         (value % 10_000, "")):
        if number:
            if out and number < 1000:
                out += "零"
            out += _section_han(number) + unit
        elif out and not out.endswith("零"):
            out += "零"
    out = out.rstrip("零")
    return out[1:] if out.startswith("一十") else out


def _arabic_to_han(token: str) -> str:
    percent = token.endswith("%")
    token = token.rstrip("%")
    digits = re.match(r"[0-9,.]+", token).group(0)  # type: ignore[union-attr]
    units = token[len(digits):]
    plain = digits.replace(",", "")
    if "." not in plain and len(plain) > 1 and plain.startswith("0"):
        if units:
            raise UnsupportedText("LEADING_ZERO_WITH_UNIT")
        spoken = "".join(_DIGIT_HAN[int(d)] for d in plain)  # read digit by digit
    else:
        try:
            value = Decimal(plain)
        except InvalidOperation as exc:
            raise UnsupportedText("BAD_NUMBER") from exc
        for char in units:
            value *= {**_SMALL_UNITS, **_BIG_UNITS}[char]
        if value == value.to_integral_value():
            spoken = int_to_han(int(value))
        elif not units:
            whole, fraction = plain.split(".")
            spoken = int_to_han(int(whole)) + "点" + "".join(_DIGIT_HAN[int(d)] for d in fraction)
        else:
            raise UnsupportedText("FRACTION_WITH_UNIT")
    return ("百分之" if percent else "") + spoken


def spoken_content(text: str) -> str:
    """What is said, written one canonical way: numbers in Chinese, no punctuation.

    Raises UnsupportedText when a symbol with a spoken meaning is left over
    (sign, unit symbol, decimal point), so such captions are never accepted.
    """
    # A full-width comma separates clauses, never thousands: keep it apart
    # before NFKC turns it into ",".
    text = unicodedata.normalize("NFKC", (text or "").replace("，", "、")).translate(_TRADITIONAL)
    if _NEGATIVE.search(text):
        raise UnsupportedText("SIGNED_NUMBER")
    canonical = _ARABIC.sub(lambda match: _arabic_to_han(match.group(0)), text)
    canonical = canonical.replace("两", "二")
    if any(char in _SPOKEN_SYMBOLS or char.isdigit() for char in canonical):
        raise UnsupportedText("SPOKEN_SYMBOL_LEFT")
    return "".join(
        char for char in canonical
        if not unicodedata.category(char).startswith(("P", "Z", "C"))
    )


def judge_model(caption: dict[str, Any], words: list[dict[str, Any]]) -> dict[str, Any]:
    """One model's verdict from its timed words.

    Every word that starts during the caption must be part of the heard text,
    words around it may be added only within the timing tolerances, and the
    heard text must say exactly the caption.
    """
    start, end = float(caption["start"]), float(caption["end"])
    words = sorted(
        (w for w in words if str(w.get("text") or "").strip()), key=lambda w: float(w["start"])
    )
    if not end > start:
        return {"accepted": False, "reasons": ["invalid_caption_timing"], "heard_text": "", "heard_words": []}
    try:
        expected = spoken_content(str(caption.get("text") or ""))
    except UnsupportedText as exc:
        return {"accepted": False, "reasons": [str(exc)], "heard_text": "", "heard_words": []}
    core = [i for i, w in enumerate(words) if start - CORE_BEFORE <= float(w["start"]) <= end + CORE_AFTER]
    allowed = [i for i, w in enumerate(words)
               if start - MAX_START_OFFSET <= float(w["start"]) <= end + CORE_AFTER
               and float(w["end"]) <= end + MAX_END_OVERRUN]
    best: dict[str, Any] = {"accepted": False, "reasons": ["no_speech_heard"] if not core else
                            ["speech_differs_from_caption"], "heard_text": "", "heard_words": []}
    if not expected or not core or not allowed:
        return best
    for first in allowed:
        for last in allowed:
            chosen = words[first:last + 1]
            if last < first or not (first <= core[0] and core[-1] <= last):
                continue
            if abs(float(words[first]["start"]) - start) > MAX_START_OFFSET:
                continue
            if any(i not in allowed for i in range(first, last + 1)):
                continue
            text = "".join(str(w["text"]) for w in chosen)
            try:
                said = spoken_content(text)
            except UnsupportedText:
                continue
            covered = sum(max(0.0, min(end, float(w["end"])) - max(start, float(w["start"]))) for w in chosen)
            if said == expected and covered >= MIN_CAPTION_COVERAGE * (end - start):
                return {"accepted": True, "reasons": [], "heard_text": text,
                        "heard_canonical": said, "caption_canonical": expected,
                        "heard_words": [{"start": round(float(w["start"]), 3), "end": round(float(w["end"]), 3),
                                         "text": str(w["text"])} for w in chosen]}
    best["heard_text"] = "".join(str(words[i]["text"]) for i in core)
    best["caption_canonical"] = expected
    return best


def cached_model_paths(hub: Path | None = None) -> list[Path]:
    """The cached snapshot of each model family, never downloading anything."""
    home = Path(os.environ.get("HF_HOME") or (Path.home() / ".cache" / "huggingface"))
    hub = hub or home / "hub"
    found = []
    for family in MODEL_FAMILIES:
        snapshots = hub / f"models--Systran--{family}" / "snapshots"
        ready = sorted(p for p in snapshots.glob("*") if (p / "model.bin").is_file()) if snapshots.is_dir() else []
        if ready:
            found.append(ready[-1])
    return found


def _transcribe(model_path: Path, clips: list[tuple[Path, float]]) -> list[list[dict[str, Any]]]:
    """Timed words of every clip, loading the model once."""
    from faster_whisper import WhisperModel

    model = WhisperModel(str(model_path), device="cpu", compute_type="int8",
                         cpu_threads=max(2, min(6, os.cpu_count() or 4)), local_files_only=True)
    heard = []
    for wav, offset in clips:
        segments, _ = model.transcribe(str(wav), language="zh", beam_size=5, vad_filter=False,
                                       word_timestamps=True)
        heard.append([
            {"start": offset + word.start, "end": offset + word.end, "text": word.word}
            for segment in segments for word in (segment.words or [])
        ])
    return heard


def _cut(media: Path, wav: Path, start: float, end: float) -> None:
    from novelfinder.services.dubbing_core.ffmpeg import resolve_ffmpeg

    subprocess.run([
        resolve_ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error",
        "-ss", str(start), "-i", str(media), "-t", str(round(end - start, 3)),
        "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-y", str(wav),
    ], capture_output=True, check=True, timeout=120)


def decide_captions(
    *, media: Path, anomalies: list[tuple[dict[str, Any], list[str]]],
    models: list[Path] | None = None,
    transcribe: Callable[[Path, list[tuple[Path, float]]], list[list[dict[str, Any]]]] | None = None,
    cut: Callable[[Path, Path, float, float], None] | None = None,
) -> dict[str, Any]:
    """Run both models on every flagged caption. Never writes anything.

    "reason" is set when no decision could be made (missing media, models,
    audio or ASR); such outcomes must not be recorded as rejections.
    """
    transcribe = transcribe or _transcribe
    cut = cut or _cut
    models = cached_model_paths() if models is None else models
    if len({model.parent.parent.name for model in models}) < 2:
        return {"accepted": False, "reason": "two_cached_models_required", "segments": []}
    if not Path(media).is_file():
        return {"accepted": False, "reason": "source_media_missing", "segments": []}
    if not anomalies or len(anomalies) > MAX_CAPTIONS:
        return {"accepted": False, "reason": "caption_count_out_of_range", "segments": []}
    with tempfile.TemporaryDirectory(prefix="nf_caption_auto_") as folder:
        try:
            clips = []
            for row, _ in anomalies:
                clip_start = max(0.0, float(row["start"]) - CLIP_BEFORE)
                wav = Path(folder) / f"{int(row['id'])}.wav"
                cut(Path(media), wav, clip_start, float(row["end"]) + CLIP_AFTER)
                clips.append((wav, clip_start))
            heard = {model: transcribe(model, clips) for model in models}
        except Exception as exc:  # no audio or ASR: no decision, nothing recorded
            return {"accepted": False, "reason": f"asr_unavailable:{type(exc).__name__}", "segments": []}
    results = []
    for index, (row, flags) in enumerate(anomalies):
        verdicts = [
            {"model": model.parent.parent.name, **judge_model(row, heard[model][index])}
            for model in models
        ]
        results.append({
            "segment_id": int(row["id"]), "flags": list(flags),
            "accepted": all(item["accepted"] for item in verdicts), "models": verdicts,
        })
    return {"accepted": all(r["accepted"] for r in results), "reason": "", "segments": results}


def automatic_evidence_valid(row: dict[str, Any], evidence: Any) -> bool:
    """Recheck a stored automatic decision against the caption it covers."""
    try:
        expected = spoken_content(str(row.get("text") or ""))
        # Each model's stored words must pass the same judgement again.
        models = [m for m in evidence["models"] if isinstance(m, dict) and m.get("accepted") is True
                  and m.get("heard_canonical") == expected and m.get("caption_canonical") == expected
                  and isinstance(m.get("heard_words"), list) and m["heard_words"]
                  and judge_model(row, m["heard_words"]).get("accepted") is True]
        return (
            evidence.get("accepted") is True and int(evidence["segment_id"]) == int(row["id"])
            and bool(expected) and len({str(m.get("model")) for m in models}) >= 2
            and {str(m.get("model")) for m in models} >= {f"models--Systran--{f}" for f in MODEL_FAMILIES}
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def automatic_receipt(
    *, decision: dict[str, Any], anomalies: list[tuple[dict[str, Any], list[str]]],
    source_fingerprint: str, video_fingerprint: str, decided_at: str,
) -> dict[str, Any]:
    from novelfinder.services.caption_integrity_review import (
        REVIEW_SCHEMA_VERSION, SPEECH_DECISION, anomaly_evidence_sha256,
    )

    if not decision.get("accepted"):
        raise ValueError("AUTOMATIC_DECISION_NOT_ACCEPTED")
    by_id = {item["segment_id"]: item for item in decision["segments"]}
    return {
        "schema_version": REVIEW_SCHEMA_VERSION,
        "status": "approved",
        "decision_mode": "automatic",
        "automatic_policy_version": AUTO_POLICY_VERSION,
        "authorized_by": AUTHORIZATION,
        "human_review_acknowledged": False,
        "reviewer_confirmation": "",
        "decided_at_utc": decided_at,
        "source_transcript_fingerprint": source_fingerprint,
        "source_video_fingerprint": video_fingerprint,
        "reviewed_segments": [
            {
                "segment_id": int(row["id"]),
                "segment_evidence_sha256": anomaly_evidence_sha256(row, flags),
                "decision": SPEECH_DECISION,
                "reviewed_original_text": str(row.get("text") or ""),
                "human_audio_checked": False, "human_text_verified": False,
                "human_timing_verified": False,
                "automatic_evidence": by_id[int(row["id"])],
            }
            for row, flags in anomalies
        ],
    }
