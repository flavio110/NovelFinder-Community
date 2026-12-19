"""
novelfinder.transcript.asr_result — ASR output envelope with silence and fake guards.

Rules:
  - Silence produces an empty segment list — no speech is invented.
  - Unknown speaker is represented as ``speaker=None`` — never invented.
  - ``is_fake=True`` marks results from stub/test engines; real engines set
    ``is_fake=False``. Consumers that only accept real results check this flag.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from novelfinder.transcript.segment import TranscriptSegment


@dataclass(frozen=True)
class ASRResult:
    """
    Output of one ASR run over a media segment or full file.

    Parameters
    ----------
    engine:
        Name of the ASR engine (e.g., ``"whisper-large-v3"``, ``"fake-stub"``).
    segments:
        Transcribed segments. Empty list when no speech was detected.
    is_fake:
        True when produced by a stub/test engine (not from a real model run).
    duration_ms:
        Duration of the audio that was processed, in milliseconds.
    """

    engine: str
    segments: tuple[TranscriptSegment, ...]
    is_fake: bool
    duration_ms: int

    def has_speech(self) -> bool:
        """Return True if any speech segments were detected."""
        return len(self.segments) > 0

    def is_silent(self) -> bool:
        return not self.has_speech()

    @staticmethod
    def silence(
        engine: str,
        duration_ms: int,
        *,
        is_fake: bool = False,
    ) -> "ASRResult":
        """Convenience constructor for a no-speech result."""
        return ASRResult(
            engine=engine,
            segments=(),
            is_fake=is_fake,
            duration_ms=duration_ms,
        )


def require_real(result: ASRResult) -> ASRResult:
    """
    Raise ``ValueError`` if the result is from a fake engine.

    Use at ingestion boundaries that must not accept test output.
    """
    if result.is_fake:
        raise ValueError(
            f"ASR result from {result.engine!r} is marked as fake — "
            "only real engine output is accepted here"
        )
    return result
