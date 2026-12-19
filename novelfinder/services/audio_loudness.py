from __future__ import annotations

import hashlib
import math
import wave
from pathlib import Path
from typing import Any

import numpy as np

VERSION = "1.0.0-hierarchical-loudness"

# Internal production targets. Speech is intentionally above ambience/music.
TARGETS_DBFS = {
    "speech": -20.0,
    "music": -28.0,
    "sfx": -22.0,
}
PEAK_CEILING_DBFS = -1.5

# Work in bounded slices so a long WAV never becomes one giant float64 copy.
_PCM_BLOCK_SAMPLES = 1 << 16
# Above this many squared sample units the integer energy stops being exactly
# representable in a float64; the legacy one-shot reduction is then required to
# preserve bit-identical gate decisions.
_EXACT_ENERGY_LIMIT = 1 << 53


def _legacy_rms_dbfs(samples: np.ndarray) -> float:
    if samples.size == 0:
        return -120.0
    x = samples.astype(np.float64) / 32768.0
    rms = math.sqrt(float(np.mean(x * x)))
    return 20.0 * math.log10(max(rms, 1e-9))


def _legacy_peak_dbfs(samples: np.ndarray) -> float:
    if samples.size == 0:
        return -120.0
    peak = float(np.max(np.abs(samples.astype(np.float64)))) / 32768.0
    return 20.0 * math.log10(max(peak, 1e-9))


def _pcm16_blocks(samples: np.ndarray):
    block = max(1, int(_PCM_BLOCK_SAMPLES))
    for start in range(0, samples.size, block):
        yield samples[start:start + block]


def _pcm16_energy_peak(blocks):
    """Exact energy/peak for an iterable of int16 blocks.

    Energy is kept as a Python int so summing many blocks cannot overflow or
    introduce rounding; peak is the largest absolute sample (``32768`` for
    -32768). Returns ``(energy, peak, sample_count)``.
    """
    energy = 0
    peak = 0
    count = 0
    for block in blocks:
        values = np.asarray(block).reshape(-1)
        if not values.size:
            continue
        wide = values.astype(np.int64)
        energy += int(np.sum(wide * wide, dtype=np.int64))
        high = int(wide.max())
        low = int(wide.min())
        block_peak = max(high, -low)
        if block_peak > peak:
            peak = block_peak
        count += int(wide.size)
    return energy, peak, count


def _pcm16_peak(blocks) -> int:
    peak = 0
    for block in blocks:
        values = np.asarray(block).reshape(-1)
        if not values.size:
            continue
        high = int(values.max())
        low = int(values.min())
        if high > peak:
            peak = high
        if -low > peak:
            peak = -low
    return peak


def _energy_dbfs(energy: int, count: int) -> float:
    if count <= 0:
        return -120.0
    mean_square = (float(energy) / float(count)) / (32768.0 * 32768.0)
    return 20.0 * math.log10(max(math.sqrt(mean_square), 1e-9))


def _peak_dbfs(peak: int) -> float:
    return 20.0 * math.log10(max(float(peak) / 32768.0, 1e-9))


def _is_pcm16_mono(samples: np.ndarray) -> bool:
    return samples.ndim == 1 and samples.dtype.kind == "i" and samples.dtype.itemsize == 2


def rms_dbfs(samples: np.ndarray) -> float:
    values = np.asarray(samples)
    if not _is_pcm16_mono(values):
        return _legacy_rms_dbfs(values)
    energy, _peak, count = _pcm16_energy_peak(_pcm16_blocks(values))
    if energy > _EXACT_ENERGY_LIMIT:
        return _legacy_rms_dbfs(values)
    return _energy_dbfs(energy, count)


def peak_dbfs(samples: np.ndarray) -> float:
    values = np.asarray(samples)
    if not values.size:
        return -120.0
    if not _is_pcm16_mono(values):
        return _legacy_peak_dbfs(values)
    return _peak_dbfs(_pcm16_peak(_pcm16_blocks(values)))


def gain_for_target(
    *,
    current_rms_dbfs: float,
    current_peak_dbfs: float,
    target_dbfs: float,
    peak_ceiling_dbfs: float = PEAK_CEILING_DBFS,
    max_boost_db: float = 8.0,
    max_cut_db: float = 24.0,
) -> float:
    desired = float(target_dbfs) - float(current_rms_dbfs)
    desired = max(-abs(float(max_cut_db)), min(abs(float(max_boost_db)), desired))
    peak_limited = float(peak_ceiling_dbfs) - float(current_peak_dbfs)
    return min(desired, peak_limited)


def _level_int16(source: np.ndarray, gain: float) -> np.ndarray:
    """Apply one gain with the legacy float32 clip/cast, in bounded blocks."""
    if source.ndim != 1:
        return np.clip(source.astype(np.float32) * gain, -32768, 32767).astype(np.int16)
    leveled = np.empty(source.shape, dtype=np.int16)
    block = max(1, int(_PCM_BLOCK_SAMPLES))
    for start in range(0, source.size, block):
        chunk = source[start:start + block].astype(np.float32) * gain
        leveled[start:start + block] = np.clip(chunk, -32768, 32767).astype(np.int16)
    return leveled


def level_pcm16(
    samples: np.ndarray,
    *,
    role: str = "speech",
    target_dbfs: float | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    source = np.asarray(samples, dtype=np.int16)
    before_rms = rms_dbfs(source)
    before_peak = peak_dbfs(source)
    target = float(target_dbfs if target_dbfs is not None else TARGETS_DBFS.get(role, -20.0))
    if before_rms <= -90.0:
        return source, {
            "version": VERSION, "role": role, "target_dbfs": target,
            "before_rms_dbfs": before_rms, "after_rms_dbfs": before_rms,
            "before_peak_dbfs": before_peak, "after_peak_dbfs": before_peak,
            "gain_db": 0.0, "silent": True,
        }
    gain_db = gain_for_target(
        current_rms_dbfs=before_rms,
        current_peak_dbfs=before_peak,
        target_dbfs=target,
    )
    gain = 10.0 ** (gain_db / 20.0)
    leveled = _level_int16(source, gain)
    return leveled, {
        "version": VERSION, "role": role, "target_dbfs": target,
        "before_rms_dbfs": round(before_rms, 3),
        "after_rms_dbfs": round(rms_dbfs(leveled), 3),
        "before_peak_dbfs": round(before_peak, 3),
        "after_peak_dbfs": round(peak_dbfs(leveled), 3),
        "gain_db": round(gain_db, 3), "silent": False,
    }


def _wav_blocks(reader: wave.Wave_read, digest: Any = None):
    """Yield bounded int16 sample blocks from an open WAV reader."""
    channels = max(1, int(reader.getnchannels()))
    block_samples = max(1, int(_PCM_BLOCK_SAMPLES))
    frames_per_block = max(1, block_samples // channels)
    remaining = int(reader.getnframes())
    while remaining > 0:
        raw = reader.readframes(min(frames_per_block, remaining))
        if not raw:
            break
        if digest is not None:
            digest.update(raw)
        frames = len(raw) // (2 * channels)
        if frames <= 0:
            yield np.frombuffer(raw, dtype="<i2")
            break
        remaining -= frames
        yield np.frombuffer(raw, dtype="<i2")


def _wav_signature(path: Path) -> tuple[int, int, int]:
    stat = Path(path).stat()
    return (int(stat.st_size), int(stat.st_mtime_ns), int(stat.st_ctime_ns))


def _level_wav_buffered(path: Path, role: str, target_dbfs: float | None = None) -> dict[str, Any]:
    """Legacy one-shot path, used only when exact energy exceeds the limit."""
    source_path = Path(path)
    with wave.open(str(source_path), "rb") as reader:
        channels = reader.getnchannels()
        width = reader.getsampwidth()
        rate = reader.getframerate()
        raw = reader.readframes(reader.getnframes())
    if width != 2:
        return {"version": VERSION, "role": role, "changed": False, "reason": "unsupported_sample_width"}
    pcm = np.frombuffer(raw, dtype="<i2")
    leveled, report = level_pcm16(pcm, role=role, target_dbfs=target_dbfs)
    if report["gain_db"] == 0.0:
        return {**report, "changed": False}
    temporary = source_path.with_suffix(source_path.suffix + ".level.tmp.wav")
    try:
        with wave.open(str(temporary), "wb") as writer:
            writer.setnchannels(channels)
            writer.setsampwidth(2)
            writer.setframerate(rate)
            writer.writeframes(leveled.astype("<i2").tobytes())
        temporary.replace(source_path)
    finally:
        temporary.unlink(missing_ok=True)
    return {**report, "changed": True}


def level_wav_pcm16(path: Path | str, *, role: str = "speech", target_dbfs: float | None = None) -> dict[str, Any]:
    source_path = Path(path)
    signature_before = _wav_signature(source_path)
    digest_before = hashlib.sha256()
    with wave.open(str(source_path), "rb") as reader:
        channels = reader.getnchannels()
        width = reader.getsampwidth()
        rate = reader.getframerate()
        if width != 2:
            return {"version": VERSION, "role": role, "changed": False, "reason": "unsupported_sample_width"}
        energy, peak, count = _pcm16_energy_peak(_wav_blocks(reader, digest_before))
    if _wav_signature(source_path) != signature_before:
        raise RuntimeError("AUDIO_SOURCE_CHANGED_DURING_ANALYSIS")
    if energy > _EXACT_ENERGY_LIMIT:
        return _level_wav_buffered(source_path, role, target_dbfs)

    before_rms = _energy_dbfs(energy, count)
    before_peak = -120.0 if count <= 0 else _peak_dbfs(peak)
    target = float(target_dbfs if target_dbfs is not None else TARGETS_DBFS.get(role, -20.0))
    if before_rms <= -90.0:
        return {
            "version": VERSION, "role": role, "target_dbfs": target,
            "before_rms_dbfs": before_rms, "after_rms_dbfs": before_rms,
            "before_peak_dbfs": before_peak, "after_peak_dbfs": before_peak,
            "gain_db": 0.0, "silent": True, "changed": False,
        }
    gain_db = gain_for_target(
        current_rms_dbfs=before_rms,
        current_peak_dbfs=before_peak,
        target_dbfs=target,
    )
    gain = 10.0 ** (gain_db / 20.0)
    rounded_gain = round(gain_db, 3)
    report = {
        "version": VERSION, "role": role, "target_dbfs": target,
        "before_rms_dbfs": round(before_rms, 3),
        "before_peak_dbfs": round(before_peak, 3),
        "gain_db": rounded_gain, "silent": False,
    }
    if rounded_gain == 0.0:
        # The legacy wrapper decides "changed" from the rounded gain; compute
        # the would-be after metrics the same way without rewriting the file.
        after_energy = 0; after_peak = 0; after_count = 0
        with wave.open(str(source_path), "rb") as reader:
            for values in _wav_blocks(reader):
                leveled = np.clip(values.astype(np.float32) * gain, -32768, 32767).astype(np.int16)
                e, p, c = _pcm16_energy_peak((leveled,))
                after_energy += e
                after_peak = max(after_peak, p)
                after_count += c
        if after_energy > _EXACT_ENERGY_LIMIT:
            return _level_wav_buffered(source_path, role, target_dbfs)
        return {
            **report,
            "after_rms_dbfs": round(_energy_dbfs(after_energy, after_count), 3),
            "after_peak_dbfs": round(_peak_dbfs(after_peak), 3),
            "changed": False,
        }

    temporary = source_path.with_suffix(source_path.suffix + ".level.tmp.wav")
    digest_after = hashlib.sha256()
    after_energy = 0; after_peak = 0; after_count = 0
    try:
        with wave.open(str(source_path), "rb") as reader, wave.open(str(temporary), "wb") as writer:
            writer.setnchannels(channels)
            writer.setsampwidth(2)
            writer.setframerate(rate)
            for values in _wav_blocks(reader, digest_after):
                leveled = np.clip(values.astype(np.float32) * gain, -32768, 32767).astype("<i2")
                writer.writeframesraw(leveled.tobytes())
                e, p, c = _pcm16_energy_peak((leveled,))
                after_energy += e
                after_peak = max(after_peak, p)
                after_count += c
        if after_energy > _EXACT_ENERGY_LIMIT:
            return _level_wav_buffered(source_path, role, target_dbfs)
        if digest_after.digest() != digest_before.digest():
            raise RuntimeError("AUDIO_SOURCE_CHANGED_DURING_LEVELING")
        if _wav_signature(source_path) != signature_before:
            raise RuntimeError("AUDIO_SOURCE_CHANGED_BEFORE_REPLACE")
        temporary.replace(source_path)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        **report,
        "after_rms_dbfs": round(_energy_dbfs(after_energy, after_count), 3),
        "after_peak_dbfs": round(_peak_dbfs(after_peak), 3),
        "changed": True,
    }


def validate_pcm16_wav(
    path: Path | str,
    *,
    role: str = "speech",
    tolerance_db: float = 2.5,
    peak_ceiling_dbfs: float = PEAK_CEILING_DBFS,
) -> dict[str, Any]:
    source_path = Path(path)
    with wave.open(str(source_path), "rb") as reader:
        width = reader.getsampwidth()
        if width != 2:
            return {"version": VERSION, "ok": False, "reason": "unsupported_sample_width", "path": str(source_path)}
        energy, peak, count = _pcm16_energy_peak(_wav_blocks(reader))
    if energy > _EXACT_ENERGY_LIMIT:
        with wave.open(str(source_path), "rb") as reader:
            pcm = np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")
        measured_rms = _legacy_rms_dbfs(pcm)
        measured_peak = _legacy_peak_dbfs(pcm)
    else:
        measured_rms = _energy_dbfs(energy, count)
        measured_peak = -120.0 if count <= 0 else _peak_dbfs(peak)
    target = float(TARGETS_DBFS.get(role, -20.0))
    deviation = abs(measured_rms - target)
    return {
        "version": VERSION,
        "ok": bool(deviation <= float(tolerance_db) and measured_peak <= float(peak_ceiling_dbfs) + 0.15),
        "role": role,
        "target_dbfs": target,
        "rms_dbfs": round(measured_rms, 3),
        "peak_dbfs": round(measured_peak, 3),
        "deviation_db": round(deviation, 3),
        "tolerance_db": float(tolerance_db),
        "peak_ceiling_dbfs": float(peak_ceiling_dbfs),
        "path": str(source_path),
    }
