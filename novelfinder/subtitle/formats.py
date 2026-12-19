"""
novelfinder.subtitle.formats — subtitle format types and cue data.

``SubtitleCue`` is a language-agnostic, format-agnostic representation of one
subtitle entry.  It carries the *translated text* and timing — renderers then
produce format-specific output from it.

Key invariant (TR-01): changing the output format (SRT→VTT→ASS) reuses the
same ``SubtitleCue.text`` — no new translation is needed.  The cue is the
translation; the rendered string is just a view.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Optional


class SubtitleFormat(str, enum.Enum):
    SRT = "srt"
    VTT = "vtt"
    ASS = "ass"


@dataclass(frozen=True)
class SubtitleCue:
    """
    One subtitle cue — language-agnostic, format-agnostic.

    Parameters
    ----------
    cue_id:
        Stable identifier (survives format change — TR-01).
    start_ms:
        Start time in milliseconds from media start.
    end_ms:
        End time in milliseconds from media start.
    text:
        The displayed (translated) text.
    lang:
        BCP-47 language code (e.g. "pt-BR", "en", "zh").
    secondary_text:
        For bilingual cues — the second language's text.  None for monolingual.
    secondary_lang:
        BCP-47 code for ``secondary_text``.  None for monolingual.
    """

    cue_id: str
    start_ms: int
    end_ms: int
    text: str
    lang: str
    secondary_text: Optional[str] = None
    secondary_lang: Optional[str] = None

    def __post_init__(self) -> None:
        if self.start_ms < 0:
            raise ValueError(f"start_ms must be >= 0, got {self.start_ms}")
        if self.end_ms <= self.start_ms:
            raise ValueError(
                f"end_ms ({self.end_ms}) must be > start_ms ({self.start_ms})"
            )

    @property
    def is_bilingual(self) -> bool:
        return self.secondary_text is not None


def ms_to_srt_time(ms: int) -> str:
    """Convert milliseconds to SRT timestamp ``HH:MM:SS,mmm``."""
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, millis = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d},{millis:03d}"


def ms_to_vtt_time(ms: int) -> str:
    """Convert milliseconds to VTT timestamp ``HH:MM:SS.mmm``."""
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, millis = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d}.{millis:03d}"
