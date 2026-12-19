"""Read-only timeline for independently verified source/ASR/VAD evidence.

All intervals are absolute seconds from the source media. This is an
inspection aid, never an approved transcript or a timing-correction engine.
"""
from __future__ import annotations

from html import escape
import math


def _interval(value, *, label):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"TIMELINE_INVALID_{label}")
    if any(isinstance(x, bool) for x in value):
        raise ValueError(f"TIMELINE_INVALID_{label}")
    try:
        start, end = map(float, value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"TIMELINE_INVALID_{label}") from exc
    if not all(math.isfinite(x) for x in (start, end)) or not 0 <= start < end <= 100_000:
        raise ValueError(f"TIMELINE_INVALID_{label}")
    return start, end


def _overlap(a, b):
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def _union_overlap(target, spans):
    """Count each covered instant once even when model spans overlap."""
    clipped = sorted((max(target[0], a), min(target[1], b))
                     for a, b in spans if min(target[1], b) > max(target[0], a))
    total = 0.0
    right = target[0]
    for start, end in clipped:
        total += max(0.0, end - max(start, right))
        right = max(right, end)
    return total


def _signed_delta(value):
    return f"{value:+.3f} s"


def prepare_caption_evidence_timeline(row: dict, source_item: dict) -> dict:
    """Build an SVG and grounded notes from already verified review evidence."""
    if int(row["segment_id"]) != int(source_item["id"]):
        raise ValueError("TIMELINE_ID_MISMATCH")
    excerpt = _interval(source_item["audio_excerpt_span"], label="AUDIO_WINDOW")
    cue = _interval(row["cue"], label="SOURCE_CUE")
    if (cue[0] < excerpt[0] or cue[1] > excerpt[1]
            or cue != (float(source_item["start"]), float(source_item["end"]))):
        raise ValueError("TIMELINE_SOURCE_OUTSIDE_AUDIO")
    # Keep the source order of each hypothesis: original Whisper intervals
    # are independent, even if they share most or all of their timestamps.
    whisper_spans = []
    for item in row["whisper_overlap"]:
        span = _interval([item["start"], item["end"]], label="WHISPER")
        if (span[0] < excerpt[0] or span[1] > excerpt[1]):
            raise ValueError("TIMELINE_WHISPER_OUTSIDE_AUDIO")
        whisper_spans.append(span)
    if len(whisper_spans) > 15:
        raise ValueError("TIMELINE_TOO_MANY_WHISPER_HYPOTHESES")
    vad_spans = []
    for item in row["vad_intervals_absolute"]:
        span = _interval([item["start"], item["end"]], label="VAD")
        if (span[0] < excerpt[0] or span[1] > excerpt[1]):
            raise ValueError("TIMELINE_VAD_OUTSIDE_AUDIO")
        vad_spans.append(span)
    if len(vad_spans) > 300:
        raise ValueError("TIMELINE_TOO_MANY_VAD_INTERVALS")

    notes = [
        f"Legenda: {cue[0]:.3f}–{cue[1]:.3f} s "
        f"(duracao {cue[1] - cue[0]:.3f} s)."
    ]
    for i, span in enumerate(whisper_spans, start=1):
        notes.append(
            f"Whisper W{i} {span[0]:.3f}–{span[1]:.3f} s: "
            f"inicio em {_signed_delta(span[0] - cue[0])} e "
            f"fim em {_signed_delta(span[1] - cue[1])} "
            "em relacao aos limites da legenda."
        )
    for i, first in enumerate(whisper_spans):
        for j in range(i + 1, len(whisper_spans)):
            shared = _overlap(first, whisper_spans[j])
            if shared > 0:
                notes.append(
                    f"Whisper W{i+1} e W{j+1} compartilham {shared:.3f} s. "
                    "Sao hipoteses separadas, nao falas confirmadas."
                )
    detected = _union_overlap(cue, vad_spans)
    notes.append(
        f"VAD: {detected:.3f} s de atividade semelhante a voz "
        "sobreposta a legenda; isto nao comprova as palavras faladas."
    )
    nearby = []
    for neighbor in source_item.get("original_neighbors", []):
        neighbor_id = int(neighbor["id"])
        span = _interval([neighbor["start"], neighbor["end"]], label="NEIGHBOR")
        cross = _union_overlap(span, whisper_spans)
        if cross >= .02:
            nearby.append({"id": neighbor_id, "overlap_seconds": round(cross, 3)})
            notes.append(
                f"Whisper tambem cruza o segmento {neighbor_id} "
                f"por {cross:.3f} s: nao duplique essa fala."
            )

    # A separate lane per Whisper hypothesis makes simultaneous and
    # identical intervals distinguishable instead of painting over each other.
    lanes = [("Legenda original", cue, "#2563eb")]
    lanes += [(f"Whisper W{i}", span, "#d97706")
              for i, span in enumerate(whisper_spans, 1)]
    lanes += [(f"VAD V{i}", span, "#0f766e")
              for i, span in enumerate(vad_spans, 1)]
    left, width = 155, 683
    top, pitch = 43, 36
    plot_bottom = top + pitch * len(lanes) + 12
    height = plot_bottom + 47
    def x(t):
        return left + (t - excerpt[0]) * width / (excerpt[1] - excerpt[0])
    cue_left, cue_right = x(cue[0]), x(cue[1])
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="860" height="{height}" viewBox="0 0 860 {height}" role="img" aria-labelledby="nf-evidence-title nf-evidence-description">',
        '<title id="nf-evidence-title">Linha do tempo da legenda, Whisper e Silero VAD</title>',
        '<desc id="nf-evidence-description">'
        + escape(" ".join(notes)) + '</desc>',
        f'<rect width="860" height="{height}" fill="#ffffff" rx="10"/>',
        f'<rect x="{left}" y="{top}" width="{width}" height="{plot_bottom-top}" fill="#f8fafc" rx="5"/>',
        f'<rect x="{cue_left:.3f}" y="{top}" width="{cue_right-cue_left:.3f}" height="{plot_bottom-top}" fill="#dbeafe" opacity=".65"/>',
    ]
    ticks = math.floor(excerpt[0])
    while ticks <= math.ceil(excerpt[1]):
        if excerpt[0] <= ticks <= excerpt[1]:
            tx = x(ticks)
            parts.extend([
                f'<line x1="{tx:.3f}" x2="{tx:.3f}" y1="{top}" y2="{plot_bottom}" stroke="#cbd5e1" stroke-dasharray="3 4"/>',
                f'<text x="{tx:.3f}" y="{plot_bottom+16}" fill="#475569" font-size="12" text-anchor="middle">{ticks:.0f}s</text>',
            ])
        ticks += 1
    for i, (label, span, color) in enumerate(lanes):
        y = top + 7 + i * pitch
        a, b = x(span[0]), x(span[1])
        parts.extend([
            f'<text x="10" y="{y+16}" fill="#0f172a" font-size="13">{escape(label)}</text>',
            f'<rect x="{a:.3f}" y="{y}" width="{b-a:.3f}" height="23" rx="3" fill="{color}"/>',
            f'<line x1="{a:.3f}" x2="{a:.3f}" y1="{y-3}" y2="{y+26}" stroke="#0f172a" stroke-width="1.5"/>',
            f'<line x1="{b:.3f}" x2="{b:.3f}" y1="{y-3}" y2="{y+26}" stroke="#0f172a" stroke-width="1.5"/>',
            f'<title>{escape(label)}: {span[0]:.3f}–{span[1]:.3f} s</title>',
        ])
    parts.extend([
        f'<text x="{left}" y="{height-12}" fill="#475569" font-size="12">'
        f'Janela de audio {excerpt[0]:.3f}–{excerpt[1]:.3f} s</text>',
        f'<text x="838" y="{height-12}" text-anchor="end" fill="#64748b" font-size="11">Sem aprovacao automatica</text>',
        '</svg>',
    ])
    return {
        "svg": "".join(parts).encode("utf-8"),
        "notes": notes,
        "neighbor_overlap": nearby,
        "cue_seconds": cue,
        "whisper_intervals": whisper_spans,
        "vad_intervals": vad_spans,
    }
