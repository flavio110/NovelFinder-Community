"""Conservative caption integrity signals; never delete or rewrite source speech.

The caption platform's confidence prior (e.g. 0.86) is not a per-cue
transcription reliability measurement. These independent warnings keep
potential on-screen numerical overlays out of unattended dubbing approvals.
"""
from __future__ import annotations

import math
import re

CAPTION_INTEGRITY_VERSION = "caption-integrity-v1"
_HAN = re.compile(r"[\u3400-\u9fff]")
_DIGITS = re.compile(r"\d")


def caption_integrity_flags(text: str, *, duration_seconds: float) -> list[str]:
    """Return evidence-needed flags, not judgments about spoken content."""
    value = str(text or "").strip()
    duration = float(duration_seconds)
    if not math.isfinite(duration) or duration <= 0:
        return ["invalid_caption_duration"]
    if not value:
        return ["empty_caption"]
    digits = len(_DIGITS.findall(value))
    han = len(_HAN.findall(value))
    significant = sum(ch.isalnum() for ch in value)
    flags: list[str] = []
    if digits >= 10 and han == 0 and digits / max(1, significant) >= .70:
        flags.append("numeric_dominant_possible_asr_or_onscreen_text")
    if digits >= 9 and han >= 1 and digits >= 2 * han:
        flags.append("mixed_numeric_han_possible_asr_corruption")
    if sum(value.count(mark) for mark in (".", "/", ":")) >= 5 and duration < 1:
        flags.append("dense_symbols_short_duration")
    if significant >= 12 and duration <= .25 and digits >= 6:
        flags.append("extreme_numeric_density")
    return flags
