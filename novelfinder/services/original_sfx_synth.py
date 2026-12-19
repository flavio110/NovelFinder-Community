from __future__ import annotations

import json
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

ORIGINAL_SFX_SYNTH_VERSION = "1.0.0"
_KINDS = {"impact", "whoosh", "footstep", "wind", "rain", "room_tone"}


@dataclass(frozen=True)
class OriginalSfxRequest:
    kind: str
    duration_seconds: float = 1.0
    intensity: float = 0.55
    seed: int = 0
    sample_rate: int = 48_000


def build_original_sfx_plan(request: OriginalSfxRequest) -> dict[str, Any]:
    kind = request.kind.casefold().strip()
    if kind not in _KINDS:
        raise ValueError(f"Efeito não suportado: {request.kind}")
    duration = max(0.15, min(30.0, float(request.duration_seconds)))
    return {
        "version": ORIGINAL_SFX_SYNTH_VERSION,
        "request": asdict(request),
        "kind": kind,
        "duration_seconds": duration,
        "backend": "novelfinder_original_sfx_cpu",
        "reference_audio_used": False,
    }


def _smooth(signal: np.ndarray, width: int) -> np.ndarray:
    if width <= 1:
        return signal
    return np.convolve(signal, np.ones(width, dtype=np.float32) / width, mode="same")


def synthesize_original_sfx(*, output_path: Path | str, request: OriginalSfxRequest) -> dict[str, Any]:
    plan = build_original_sfx_plan(request)
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rate = max(8_000, min(48_000, int(request.sample_rate)))
    count = max(1, int(plan["duration_seconds"] * rate))
    t = np.arange(count, dtype=np.float32) / rate
    rng = np.random.default_rng(int(request.seed))
    noise = rng.standard_normal(count).astype(np.float32)
    kind = plan["kind"]
    if kind == "impact":
        signal = (0.75 * noise + np.sin(2 * np.pi * 72 * t)) * np.exp(-t * 12)
    elif kind == "whoosh":
        signal = _smooth(noise, max(2, rate // 700)) * np.sin(np.pi * np.minimum(1, t / max(t[-1], .01)))
    elif kind == "footstep":
        signal = (noise * .45 + np.sin(2 * np.pi * 95 * t)) * np.exp(-t * 18)
    elif kind == "rain":
        signal = _smooth(noise, max(2, rate // 5000)) * .55 + noise * .12
    elif kind == "wind":
        signal = _smooth(noise, max(2, rate // 90)) * (0.7 + .3 * np.sin(2 * np.pi * .18 * t))
    else:
        signal = _smooth(noise, max(2, rate // 220)) * .35
    fade = np.minimum(1.0, t / .02) * np.minimum(1.0, np.maximum(0, (t[-1] - t) / .04))
    peak = max(1e-6, float(np.max(np.abs(signal))))
    mono = np.clip(signal / peak * max(.05, min(.95, request.intensity)) * fade, -1, 1)
    stereo = np.column_stack((mono, np.roll(mono, min(19, count - 1))))
    pcm = (stereo * 32767).astype("<i2")
    with wave.open(str(target), "wb") as writer:
        writer.setnchannels(2); writer.setsampwidth(2); writer.setframerate(rate); writer.writeframes(pcm.tobytes())
    report = {**plan, "output_path": str(target.resolve()), "sample_rate": rate, "channels": 2}
    target.with_suffix(target.suffix + ".json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
