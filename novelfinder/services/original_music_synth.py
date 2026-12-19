from __future__ import annotations

import math
import wave

import numpy as np
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ORIGINAL_MUSIC_SYNTH_VERSION = "0.9.11.4-r7.3"
_SAMPLE_RATE = 24_000
_ALLOWED_MOODS = {"neutral", "calm", "tense", "hopeful", "dramatic"}
_MOOD_ALIASES = {"cinematic": "dramatic", "epic": "dramatic", "suspense": "tense", "peaceful": "calm"}


@dataclass(frozen=True)
class OriginalMusicRequest:
    duration_seconds: float
    mood: str = "neutral"
    intensity: float = 0.25
    sample_rate: int = _SAMPLE_RATE


def build_original_music_plan(request: OriginalMusicRequest) -> dict[str, Any]:
    duration = max(1.0, min(120.0, float(request.duration_seconds)))
    requested_mood = str(request.mood or "neutral").strip().casefold()
    mood = _MOOD_ALIASES.get(requested_mood, requested_mood)
    if mood not in _ALLOWED_MOODS:
        mood = "neutral"
    return {
        "version": ORIGINAL_MUSIC_SYNTH_VERSION,
        "request": asdict(request),
        "duration_seconds": duration,
        "mode": "local_procedural_original_ambience",
        "composition": {"mood": mood, "tempo_bpm": {"calm": 68, "tense": 92, "hopeful": 86, "dramatic": 76, "neutral": 80}[mood], "source": "novelfinder_generated"},
        "boundaries": [
            "Não usar áudio, melodia, letra, artista, obra ou referência sonora reivindicada.",
            "Usar somente como trilha original de transição ou fundo.",
        ],
    }


def synthesize_original_music(*, output_path: Path | str, request: OriginalMusicRequest) -> dict[str, Any]:
    """Create a fresh procedural ambient WAV with vectorized DSP."""
    plan = build_original_music_plan(request)
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    duration = float(plan["duration_seconds"])
    rate = max(8_000, min(48_000, int(request.sample_rate)))
    frames = int(duration * rate)
    intensity = max(0.04, min(0.45, float(request.intensity)))
    mood = str(plan["composition"]["mood"])
    tones = {
        "calm": (220.0, 277.18, 329.63), "tense": (146.83, 174.61, 207.65),
        "hopeful": (261.63, 329.63, 392.0), "dramatic": (110.0, 164.81, 220.0),
        "neutral": (196.0, 246.94, 293.66),
    }[mood]
    t = np.arange(frames, dtype=np.float32) / float(rate)
    signal = (
        0.55 * np.sin(2.0 * np.pi * tones[0] * t)
        + 0.28 * np.sin(2.0 * np.pi * tones[1] * t)
        + 0.17 * np.sin(2.0 * np.pi * tones[2] * t)
    )
    wobble = 0.85 + 0.15 * np.sin(2.0 * np.pi * 0.12 * t)
    fade_in = np.minimum(1.0, t / 0.35)
    fade_out = np.minimum(1.0, np.maximum(0.0, (duration - t) / 0.5))
    mono = np.clip(signal * intensity * wobble * np.minimum(fade_in, fade_out), -1.0, 1.0)
    pcm = (mono * 32767.0).astype("<i2")
    stereo = np.column_stack((pcm, pcm))
    with wave.open(str(target), "wb") as writer:
        writer.setnchannels(2)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(stereo.tobytes())
    return {
        "version": ORIGINAL_MUSIC_SYNTH_VERSION,
        "output_path": str(target.resolve()),
        "duration_seconds": duration,
        "source": "novelfinder_generated",
        "reference_audio_used": False,
        "plan": plan,
        "dsp": "numpy_vectorized",
    }

