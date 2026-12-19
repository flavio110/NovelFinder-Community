"""Streaming PCM16 quality gate for the *mixed speech timeline*, not final LUFS.

Never equate overall-film RMS (including long dialogue gaps) with speech level.
This module reads the finished WAV without loading the entire movie into RAM.
"""
from __future__ import annotations

import math
import wave
from pathlib import Path
from typing import Any, Iterable

import numpy as np

PROTOCOL = "novelfinder_mix_pcm16_quality_v1"


def _dbfs(amplitude: float) -> float:
    return round(20.0 * math.log10(max(1e-9, float(amplitude) / 32768.0)), 3)


def _intervals(regions: Iterable[tuple[float, float]], rate: int) -> list[tuple[int, int]]:
    intervals: list[tuple[int, int]] = []
    for begin, end in regions:
        a, b = float(begin), float(end)
        if not (math.isfinite(a) and math.isfinite(b) and 0 <= a < b):
            raise ValueError("INVALID_SPEECH_REGION")
        intervals.append((max(0, round(a * rate)), round(b * rate)))
    intervals.sort()
    merged: list[list[int]] = []
    for a, b in intervals:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(b, merged[-1][1])
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def assess_mix_wav(
    path: str | Path, *,
    speech_regions: Iterable[tuple[float, float]],
    sample_rate: int,
    minimum_active_dbfs: float = -33.0,
    maximum_active_dbfs: float = -9.0,
    maximum_peak_dbfs: float = -0.5,
) -> dict[str, Any]:
    """Validate structure, end-of-speech coverage, active RMS and true PCM peak.

    RMS is a signal-level diagnostic, NOT BS.1770 LUFS. No approvals or file
    modifications occur here. A downstream caller must independently recheck
    any corrected audio before producing an MP4.
    """
    p = Path(path)
    result: dict[str, Any] = {
        "protocol": PROTOCOL, "path": str(p), "ok": False,
        "decision": "REJEITADO", "reason_codes": [],
        "duration_seconds": 0.0, "required_seconds": 0.0,
        "speech_active_seconds": 0.0, "active_rms_dbfs": -180.0,
        "peak_dbfs": -180.0,
    }
    reasons: list[str] = result["reason_codes"]
    try:
        if not p.is_file() or p.is_symlink() or p.stat().st_size <= 44:
            reasons.append("missing_or_empty_mix")
            return result
        with wave.open(str(p), "rb") as reader:
            rate = reader.getframerate()
            if (
                rate != int(sample_rate)
                or reader.getnchannels() != 1
                or reader.getsampwidth() != 2
                or reader.getcomptype() != "NONE"
            ):
                reasons.append("invalid_mix_pcm_format")
                return result
            intervals = _intervals(speech_regions, rate)
            if not intervals:
                reasons.append("missing_speech_regions")
                return result
            required_frames = max(b for _, b in intervals)
            result["required_seconds"] = round(required_frames / rate, 3)
            read_frames = 0
            peak = 0
            clipped = 0
            active_squares = 0.0
            active_frames = 0
            interval_index = 0
            while True:
                raw = reader.readframes(rate)
                if not raw:
                    break
                samples = np.frombuffer(raw, dtype="<i2").astype(np.int32)
                if not samples.size:
                    break
                absolute = np.abs(samples)
                peak = max(peak, int(absolute.max()))
                clipped += int(np.count_nonzero(absolute >= 32760))
                block_end = read_frames + int(samples.size)
                j = interval_index
                while j < len(intervals) and intervals[j][0] < block_end:
                    a, b = intervals[j]
                    start = max(read_frames, a)
                    stop = min(block_end, b)
                    if stop > start:
                        part = samples[start - read_frames:stop - read_frames].astype(np.float64)
                        active_squares += float(np.dot(part, part))
                        active_frames += int(part.size)
                    if b <= block_end:
                        j += 1
                    else:
                        break
                interval_index = j
                read_frames = block_end
            result["duration_seconds"] = round(read_frames / rate, 3)
            result["speech_active_seconds"] = round(active_frames / rate, 3)
            result["peak_dbfs"] = _dbfs(peak)
            if active_frames:
                result["active_rms_dbfs"] = _dbfs(math.sqrt(active_squares / active_frames))
            result["clipped_fraction"] = round(clipped / max(1, read_frames), 8)
            if read_frames < required_frames - round(.05 * rate):
                reasons.append("mix_duration_shorter_than_speech")
            if read_frames > required_frames + round(.5 * rate):
                reasons.append("unexpected_trailing_mix_audio")
            if active_frames < min(required_frames, round(.03 * rate)):
                reasons.append("speech_regions_without_samples")
            if result["active_rms_dbfs"] < minimum_active_dbfs:
                reasons.append("speech_mix_too_quiet")
            if result["active_rms_dbfs"] > maximum_active_dbfs:
                reasons.append("speech_mix_too_loud")
            if result["peak_dbfs"] > maximum_peak_dbfs:
                reasons.append("mix_peak_above_ceiling")
            if result["clipped_fraction"] > .0001:
                reasons.append("mix_pcm_clipping")
    except (OSError, EOFError, ValueError, ZeroDivisionError, wave.Error) as exc:
        reasons.append("unreadable_mix:" + type(exc).__name__)
    result["ok"] = not reasons
    result["decision"] = "ACEITO" if result["ok"] else "REJEITADO"
    return result


def bounded_mix_gain_db(report: dict[str, Any]) -> float | None:
    """Return a safe volume-only correction; never mask bad duration/format."""
    codes = set(report.get("reason_codes") or [])
    allowed = {"speech_mix_too_quiet", "speech_mix_too_loud", "mix_peak_above_ceiling"}
    if not codes or not codes <= allowed:
        return None
    active = float(report.get("active_rms_dbfs", -180))
    peak = float(report.get("peak_dbfs", -180))
    if not (math.isfinite(active) and math.isfinite(peak)):
        return None
    if "speech_mix_too_quiet" in codes:
        requested = min(8.0, -22.0 - active)
    elif "speech_mix_too_loud" in codes:
        requested = max(-12.0, -20.0 - active)
    else:
        requested = 0.0
    gain = min(requested, -1.2 - peak) if requested >= 0 else min(requested, -1.2 - peak)
    return round(gain, 3) if abs(gain) >= .1 else None


def write_gain_corrected_wav(source: str | Path, destination: str | Path, gain_db: float) -> None:
    """Write a new PCM WAV; never mutate the previous or approved output."""
    src, dest = Path(source), Path(destination)
    gain = float(gain_db)
    if src.resolve() == dest.resolve() or not math.isfinite(gain) or not -12 <= gain <= 8:
        raise ValueError("UNSAFE_MIX_GAIN")
    factor = 10.0 ** (gain / 20)
    with wave.open(str(src), "rb") as inp:
        if inp.getnchannels() != 1 or inp.getsampwidth() != 2 or inp.getcomptype() != "NONE":
            raise ValueError("INVALID_MIX_FORMAT")
        with wave.open(str(dest), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(inp.getframerate())
            while True:
                raw = inp.readframes(max(1, inp.getframerate()))
                if not raw:
                    break
                signal = np.frombuffer(raw, dtype="<i2").astype(np.float32)
                adjusted = np.clip(signal * factor, -32768, 32767).astype("<i2")
                out.writeframes(adjusted.tobytes())
