from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import math
from typing import Any

import numpy as np


def audio_event_status() -> dict[str, Any]:
    """Report the optional local VAD without making it a hard dependency."""
    try:
        import webrtcvad  # noqa: F401

        return {
            "available": True,
            "engine": "WebRTC VAD + NovelFinder acoustic classifier",
            "local": True,
        }
    except Exception:
        return {
            "available": False,
            "engine": "NovelFinder acoustic classifier",
            "local": True,
            "detail": "webrtcvad-wheels não instalado; heurística conservadora ativa",
        }


def _frames(signal: np.ndarray, sample_rate: int, milliseconds: int = 30) -> list[np.ndarray]:
    size = max(1, int(sample_rate * milliseconds / 1000))
    return [signal[index : index + size] for index in range(0, signal.size - size + 1, size)]


def _vad_probability(signal: np.ndarray, sample_rate: int) -> tuple[float, str]:
    frames = policy_dynamic_value('dyn_84b80ae234418f31c9a263e1', _frames(signal, sample_rate, 30))
    if not frames:
        return 0.0, "none"
    try:
        import webrtcvad

        vad = webrtcvad.Vad(2)
        voiced = 0
        tested = 0
        for frame in frames:
            if frame.size != policy_dynamic_value('dyn_18616b901432053708e914b0', int(sample_rate * 0.03)):
                continue
            pcm = np.clip(frame * 32767.0, -32768, 32767).astype("<i2").tobytes()
            voiced += int(vad.is_speech(pcm, sample_rate))
            tested += 1
        if tested:
            return voiced / tested, "webrtcvad"
    except Exception:
        pass

    # Conservative fallback. Speech tends to combine energy, a moderate
    # zero-crossing rate and varying frame energy. It intentionally prefers
    # false negatives here; preservation is enabled only at high confidence.
    energies = np.asarray(
        [float(np.sqrt(np.mean(frame * frame) + 1e-12)) for frame in frames],
        dtype=np.float32,
    )
    active = energies > max(0.006, float(np.percentile(energies, 25)) * 1.8)
    return float(np.mean(active)), "energy_fallback"


def classify_dialogue_activity(signal: np.ndarray, sample_rate: int) -> dict[str, Any]:
    """Fast activity measurement for an interval already known to contain dialogue.

    Temporal alignment needs voice activity and silence, not a full FFT based
    music/effect classification for every subtitle.  The expensive classifier
    remains authoritative for transcript gaps, where preserving music/effects
    is actually relevant.  A transcript interval is never discarded here.
    """
    value = np.nan_to_num(np.asarray(signal, dtype=np.float32).reshape(-1))
    if value.size < max(80, int(sample_rate * 0.12)):
        return {
            "audio_event": "unknown",
            "confidence": 0.0,
            "speech_probability": 0.0,
            "music_probability": 0.0,
            "chewing_probability": 0.0,
            "effect_probability": 0.0,
            "preserve_original": False,
            "reason": "amostra curta",
            "vad_engine": "none",
        }
    rms = float(np.sqrt(np.mean(value * value) + 1e-12))
    if rms < 0.0035:
        return {
            "audio_event": "silence",
            "confidence": 0.94,
            "speech_probability": 0.0,
            "music_probability": 0.0,
            "chewing_probability": 0.0,
            "effect_probability": 0.0,
            "preserve_original": False,
            "reason": "silêncio/energia muito baixa",
            "vad_engine": "none",
            "rms": round(rms, 6),
        }
    speech, vad_engine = _vad_probability(value, sample_rate)
    speech = max(0.0, min(1.0, float(speech)))
    return {
        "audio_event": "speech" if speech >= 0.28 else "uncertain_dialogue",
        "confidence": round(max(speech, 1.0 - speech) * (0.85 if speech >= 0.28 else 0.55), 3),
        "speech_probability": round(speech, 3),
        "music_probability": 0.0,
        "chewing_probability": 0.0,
        "effect_probability": 0.0,
        "preserve_original": False,
        "reason": "atividade vocal medida para sincronização temporal",
        "vad_engine": vad_engine,
        "rms": round(rms, 6),
    }


def _spectral_features(signal: np.ndarray, sample_rate: int) -> dict[str, float]:
    frame_size = policy_dynamic_value('dyn_fae854aedc7b7ac3f03440c7', max(128, int(sample_rate * 0.064)))
    hop = max(64, frame_size // 2)
    flatness: list[float] = []
    tonal: list[float] = []
    centroid: list[float] = []
    flux: list[float] = []
    rms: list[float] = []
    previous: np.ndarray | None = None
    for start in range(0, max(0, signal.size - frame_size + 1), hop):
        frame = policy_dynamic_value('dyn_c52870e49a5574f6b6956508', signal[start : start + frame_size])
        frame = policy_dynamic_value('dyn_bd57a66a54ef0ce84e536d1c', frame - float(np.mean(frame)))
        frame_rms = policy_dynamic_value('dyn_50a4defe0608c8a0d6cd442d', float(np.sqrt(np.mean(frame * frame) + 1e-12)))
        rms.append(frame_rms)
        if frame_rms < 0.0035:
            continue
        spectrum = np.abs(np.fft.rfft(frame * np.hanning(frame.size))) + 1e-9
        power = spectrum * spectrum
        frequencies = np.fft.rfftfreq(frame.size, 1.0 / sample_rate)
        total = float(np.sum(power)) + 1e-12
        flatness.append(float(np.exp(np.mean(np.log(spectrum))) / np.mean(spectrum)))
        centroid.append(float(np.sum(frequencies * power) / total) / max(1.0, sample_rate / 2))
        peak_share = float(np.sum(np.sort(power)[-8:]) / total)
        tonal.append(max(0.0, min(1.0, peak_share * 2.2)))
        normalized = power / total
        if previous is not None:
            flux.append(float(np.sqrt(np.mean(np.square(normalized - previous)))))
        previous = normalized
    if not rms:
        return {
            "rms": 0.0,
            "flatness": 1.0,
            "tonality": 0.0,
            "centroid": 0.0,
            "flux": 0.0,
            "transient_ratio": 0.0,
        }
    energy = np.asarray(rms, dtype=np.float32)
    median = float(np.median(energy)) + 1e-8
    transients = float(np.mean(energy > max(0.012, median * 2.6)))
    return {
        "rms": round(float(np.sqrt(np.mean(signal * signal) + 1e-12)), 6),
        "flatness": round(float(np.median(flatness)) if flatness else 1.0, 5),
        "tonality": round(float(np.median(tonal)) if tonal else 0.0, 5),
        "centroid": round(float(np.median(centroid)) if centroid else 0.0, 5),
        "flux": round(float(np.median(flux)) if flux else 0.0, 7),
        "transient_ratio": round(transients, 5),
        "energy_variation": round(min(10.0, float(np.std(energy) / median)), 5),
    }


def classify_audio_event(signal: np.ndarray, sample_rate: int) -> dict[str, Any]:
    """Classify speech versus events that should keep the original soundtrack.

    This does not inspect transcript words. The thresholds are deliberately
    conservative: uncertain regions remain speech so a real line is not removed.
    """
    value = np.nan_to_num(np.asarray(signal, dtype=np.float32).reshape(-1))
    if value.size < max(80, int(sample_rate * 0.12)):
        return {
            "audio_event": "unknown",
            "confidence": 0.0,
            "speech_probability": 0.0,
            "music_probability": 0.0,
            "chewing_probability": 0.0,
            "effect_probability": 0.0,
            "preserve_original": False,
            "reason": "amostra curta",
        }

    features = _spectral_features(value, sample_rate)
    rms = float(features["rms"])
    if rms < 0.0035:
        return {
            **features,
            "audio_event": "silence",
            "confidence": 0.94,
            "speech_probability": 0.0,
            "music_probability": 0.0,
            "chewing_probability": 0.0,
            "effect_probability": 0.0,
            "preserve_original": False,
            "reason": "silêncio/energia muito baixa",
            "vad_engine": "none",
        }

    speech, vad_engine = _vad_probability(value, sample_rate)
    flatness = float(features["flatness"])
    tonality = float(features["tonality"])
    transient = float(features["transient_ratio"])
    variation = float(features["energy_variation"])
    centroid = float(features["centroid"])
    duration = value.size / max(1, sample_rate)

    # Music is sustained and tonal. VAD can react to singing/instruments, so
    # this score is allowed to grow only when acoustic evidence is strong.
    music = (
        0.42 * tonality
        + 0.22 * max(0.0, 1.0 - flatness)
        + 0.18 * min(1.0, duration / 2.0)
        + 0.18 * max(0.0, 1.0 - min(1.0, variation / 1.8))
    )
    # Chewing/mouth sounds are short, irregular broadband pulses without a
    # continuous voiced region. This is intentionally a high-threshold hint,
    # not a medical or semantic classifier.
    chewing = (
        0.42 * min(1.0, transient * 7.0)
        + 0.23 * min(1.0, variation / 1.8)
        + 0.18 * min(1.0, flatness * 1.8)
        + 0.17 * (1.0 if 0.18 <= centroid <= 0.72 else 0.25)
    ) * max(0.0, 1.0 - speech)
    effect = (
        0.48 * min(1.0, transient * 8.0)
        + 0.30 * min(1.0, variation / 2.0)
        + 0.22 * flatness
    ) * max(0.0, 1.0 - speech * 0.85)

    speech = max(0.0, min(1.0, speech))
    music = max(0.0, min(1.0, music))
    chewing = max(0.0, min(1.0, chewing))
    effect = max(0.0, min(1.0, effect))
    event = "speech"
    confidence = speech
    preserve = False
    reason = "atividade de voz detectada"

    if music >= 0.88 and tonality >= 0.72 and variation <= 0.35:
        event, confidence, preserve = "music", max(0.90, music), True
        reason = "música sustentada detectada; manter trilha original"
    elif speech <= 0.18 and music >= 0.78 and music >= chewing + 0.10:
        event, confidence, preserve = "music", music, True
        reason = "música sem fala detectada; manter trilha original"
    elif speech <= 0.20 and chewing >= 0.62 and duration <= 8.0:
        event, confidence, preserve = "chewing_or_mouth_sound", chewing, True
        reason = "mastigação/ruído de boca sem fala; manter som original"
    elif speech <= 0.10 and effect >= 0.82:
        event, confidence, preserve = "sound_effect", effect, True
        reason = "efeito sonoro sem fala; manter som original"
    elif speech < 0.28:
        event = "uncertain_non_speech"
        confidence = max(music, chewing, effect, 1.0 - speech) * 0.65
        reason = "áudio incerto; não remover fala automaticamente"

    return {
        **features,
        "audio_event": event,
        "confidence": round(float(confidence), 3),
        "speech_probability": round(speech, 3),
        "music_probability": round(music, 3),
        "chewing_probability": round(chewing, 3),
        "effect_probability": round(effect, 3),
        "preserve_original": preserve,
        "reason": reason,
        "vad_engine": vad_engine,
    }


def merge_preserve_windows(
    windows: list[dict[str, Any]],
    *,
    gap_seconds: float = 0.08,
) -> list[dict[str, Any]]:
    selected = sorted(
        (
            {
                "start": max(0.0, float(item.get("start") or 0.0)),
                "end": max(0.0, float(item.get("end") or 0.0)),
                "audio_event": str(item.get("audio_event") or "non_speech"),
                "confidence": float(item.get("event_confidence") or item.get("confidence") or 0.0),
                "reason": str(item.get("event_reason") or item.get("reason") or ""),
                "preserve_original": True,
            }
            for item in windows
            if item.get("preserve_original") and float(item.get("end") or 0.0) > float(item.get("start") or 0.0)
        ),
        key=lambda item: (item["start"], item["end"]),
    )
    merged: list[dict[str, Any]] = []
    for item in selected:
        if merged and item["start"] <= merged[-1]["end"] + max(0.0, gap_seconds):
            merged[-1]["end"] = max(merged[-1]["end"], item["end"])
            merged[-1]["confidence"] = max(merged[-1]["confidence"], item["confidence"])
            if item["audio_event"] not in merged[-1]["audio_event"].split("+"):
                merged[-1]["audio_event"] += "+" + item["audio_event"]
        else:
            merged.append(dict(item))
    for item in merged:
        item["start"] = round(item["start"], 4)
        item["end"] = round(item["end"], 4)
        item["confidence"] = round(item["confidence"], 3)
    return merged
