"""
novelfinder.subtitle.renderers — format-specific subtitle renderers.

Each renderer takes a sequence of ``SubtitleCue`` entries and returns the
complete file content as a string.

Rules (TR-01):
  - SRT: sequence numbers, ``HH:MM:SS,mmm --> HH:MM:SS,mmm`` timing, no HTML tags
    required, but ``<``, ``>``, and ``&`` are HTML-escaped for safety.
  - VTT: ``WEBVTT`` header, ``HH:MM:SS.mmm --> HH:MM:SS.mmm`` timing, HTML-escaped.
  - ASS: minimal valid ASS with ``[Script Info]``, ``[V4+ Styles]`` and ``[Events]``
    sections; ``{...}`` override codes stripped from text to avoid corruption.
  - Bilingual: SRT variant with primary text on first line, secondary on second.

Format change never alters the source ``SubtitleCue.text`` — the cue holds the
translation, the renderer is just serialization.
"""
from __future__ import annotations

import re
from typing import Sequence

from novelfinder.subtitle.formats import SubtitleCue, ms_to_srt_time, ms_to_vtt_time


def _html_escape(text: str) -> str:
    """Minimal HTML escaping for SRT/VTT text."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _ass_escape(text: str) -> str:
    """Remove ASS override codes (anything inside ``{...}``) and normalize newlines."""
    text = re.sub(r"\{[^}]*\}", "", text)  # strip {override} tags
    return text.replace("\n", "\\N")  # ASS hard-newline marker


_ASS_HEADER = """\
[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,36,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,1,2,10,10,18,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _ms_to_ass_time(ms: int) -> str:
    """ASS timestamp: ``H:MM:SS.cc`` (centiseconds)."""
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, millis = divmod(rem, 1_000)
    cs = millis // 10
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def render_srt(cues: Sequence[SubtitleCue]) -> str:
    """Render cues as SRT format."""
    lines = []
    for i, cue in enumerate(cues, start=1):
        start = ms_to_srt_time(cue.start_ms)
        end = ms_to_srt_time(cue.end_ms)
        text = _html_escape(cue.text)
        lines.append(f"{i}\n{start} --> {end}\n{text}\n")
    return "\n".join(lines)


def render_vtt(cues: Sequence[SubtitleCue]) -> str:
    """Render cues as WebVTT format."""
    parts = ["WEBVTT\n"]
    for cue in cues:
        start = ms_to_vtt_time(cue.start_ms)
        end = ms_to_vtt_time(cue.end_ms)
        text = _html_escape(cue.text)
        parts.append(f"\n{cue.cue_id}\n{start} --> {end}\n{text}\n")
    return "".join(parts)


def render_ass(cues: Sequence[SubtitleCue]) -> str:
    """Render cues as ASS (Advanced SubStation Alpha) format."""
    dialogue_lines = []
    for cue in cues:
        start = _ms_to_ass_time(cue.start_ms)
        end = _ms_to_ass_time(cue.end_ms)
        text = _ass_escape(cue.text)
        dialogue_lines.append(
            f"Dialogue: 0,{start},{end},Default,,0,0,0,,{text}"
        )
    return _ASS_HEADER + "\n".join(dialogue_lines) + "\n"


def render_bilingual_srt(cues: Sequence[SubtitleCue]) -> str:
    """
    Render bilingual SRT — primary text on first line, secondary text on second.
    Only cues with ``secondary_text`` produce a bilingual line; monolingual cues
    render as standard SRT.
    """
    lines = []
    for i, cue in enumerate(cues, start=1):
        start = ms_to_srt_time(cue.start_ms)
        end = ms_to_srt_time(cue.end_ms)
        primary = _html_escape(cue.text)
        if cue.is_bilingual:
            secondary = _html_escape(cue.secondary_text)  # type: ignore[arg-type]
            text_block = f"{primary}\n{secondary}"
        else:
            text_block = primary
        lines.append(f"{i}\n{start} --> {end}\n{text_block}\n")
    return "\n".join(lines)
