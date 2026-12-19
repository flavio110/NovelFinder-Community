from __future__ import annotations
import math
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

@dataclass
class Segment:
    id: int
    start: float
    end: float
    text: str
    translated_text: str = ""
    speaker: str | None = None
    audio_path: str | None = None
    status: str = "pending"
    # Latest time this line's dubbed audio may still sound (normally the next
    # line's start): a clip may run past `end` into the silence that follows,
    # and is faded out only if it would reach past this point.
    window_end: float | None = None
    speaker_id: str | None = None
    voice_id: str | None = None

    def __post_init__(self) -> None:
        # NaN/inf escapariam das comparacoes abaixo (todas dao False com NaN).
        if not (math.isfinite(self.start) and math.isfinite(self.end)):
            raise ValueError(f"invalid timing for segment {self.id}")
        if self.start < 0 or self.end <= self.start:
            raise ValueError(f"invalid timing for segment {self.id}")
        if self.window_end is not None and not math.isfinite(self.window_end):
            raise ValueError(f"invalid window_end for segment {self.id}")
        if self.window_end is not None and self.window_end < self.end:
            self.window_end = self.end
        self.text = self.text.strip()
        if not self.text:
            raise ValueError(f"segment {self.id} has empty text")

    @property
    def duration(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

@dataclass(frozen=True)
class PipelineConfig:
    language: str = "pt-BR"
    max_workers: int = 2
    retries: int = 2
    cache_dir: Path = Path(".dubbing_cache")
    original_audio_volume: float = 0.12
    sample_rate: int = 48000
    checkpoint_path: Path | None = None
    # False regenerates every clip instead of reusing the audio cache.
    reuse_cache: bool = True
    # Final mix: keep the original audio at full volume outside dubbed speech
    # (lowering it to original_audio_volume only under the dub), ffmpeg filter
    # chains for the dub track and for the finished mix, and a mux time limit.
    duck_original: bool = False
    # Optional vocals-removed accompaniment stem. When supplied, the original
    # mixed track is omitted from the target-language output.
    vocal_removed_background_audio: Path | None = None
    background_audio_volume: float = 0.85
    audio_separation_metadata: dict[str, Any] = field(default_factory=dict)
    voice_filter: str = ""
    master_filter: str = ""
    mux_timeout: float | None = None
    progressive_chunk_seconds: float = 0.0
    # Strict per-utterance quality gate enabled by the production entrypoint.
    acoustic_quality_gate: bool = False
    # Optional caller-defined identity for policy-bound technical evidence.
    # Empty preserves the historical identity used by generic pipeline clients.
    history_policy_identity: str = ""

    def __post_init__(self) -> None:
        if self.max_workers < 1: raise ValueError("max_workers must be positive")
        if self.retries < 0: raise ValueError("retries cannot be negative")
        if self.progressive_chunk_seconds < 0: raise ValueError("progressive chunk must be nonnegative")
        if not 0 <= self.original_audio_volume <= 1: raise ValueError("volume must be between 0 and 1")
        if not 0 <= self.background_audio_volume <= 1: raise ValueError("background volume must be between 0 and 1")

@dataclass
class PipelineResult:
    output_video: Path
    segments: list[Segment]
    output_audio: Path | None = None
    reused_audio: int = 0
    generated_audio: int = 0
    elapsed_seconds: float = 0.0
    stages: list[str] = field(default_factory=list)
    stage_timings: dict[str, float] = field(default_factory=dict)
    mix_stats: dict[str, Any] = field(default_factory=dict)
