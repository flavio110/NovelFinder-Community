from __future__ import annotations

import json
import math
import wave
from pathlib import Path
from typing import Any

import numpy as np

from novelfinder.services.audio_loudness import level_wav_pcm16
from novelfinder.services.original_music_synth import OriginalMusicRequest, synthesize_original_music
from novelfinder.services.original_sfx_synth import OriginalSfxRequest, synthesize_original_sfx
from novelfinder.services.safe_io import atomic_replace_file, atomic_write_json

VERSION = "1.1.0-verified-gap-fill"
_GAP_RMS_DBFS = -56.0
_MAX_SPEECH_RATIO = 0.05
_FILL_TYPES = {"action", "crowd", "establishing", "transition", "other"}
_MUSIC_TYPES = {"action", "crowd", "establishing", "transition"}
_SCENE_POLICY = {
    "dialogue": ("calm", 0.10, []),
    "narration": ("neutral", 0.12, []),
    "action": ("dramatic", 0.34, ["impact", "whoosh"]),
    "crowd": ("tense", 0.20, ["room_tone"]),
    "establishing": ("hopeful", 0.18, ["wind"]),
    "transition": ("neutral", 0.14, ["whoosh"]),
    "other": ("neutral", 0.10, []),
}


def scene_score(scene: dict[str, Any]) -> float:
    confidence = max(0.0, min(1.0, float(scene.get("confidence") or 0.5)))
    duration = max(0.0, float(scene.get("duration") or (float(scene.get("end") or 0) - float(scene.get("start") or 0))))
    duration_term = 1.0 - math.exp(-duration / 8.0)
    return round(0.65 * confidence + 0.35 * duration_term, 4)


def _ensure_probe_audio(*, source_audio_path: Path | str | None, source_media_path: Path | str | None, output_dir: Path) -> tuple[Path | None, str]:
    supplied = Path(source_audio_path) if source_audio_path else None
    if supplied and supplied.is_file() and supplied.stat().st_size > 44:
        return supplied, "existing_pcm_probe"
    if not source_media_path:
        return None, "source_audio_unknown"
    media = Path(source_media_path)
    if not media.is_file():
        return None, "source_media_missing"
    from novelfinder.services.dubbing_core.ffmpeg import probe, resolve_ffmpeg, run
    info = probe(media)
    if not info.get("has_audio"):
        return None, "source_has_no_audio_stream"
    target = output_dir / ".source_audio_gap_probe_8k_mono.wav"
    if target.is_file() and target.stat().st_size > 44:
        return target, "cached_ffmpeg_probe"
    temporary = target.with_suffix(".tmp.wav")
    temporary.unlink(missing_ok=True)
    run([resolve_ffmpeg(), "-y", "-v", "error", "-i", str(media), "-vn", "-ar", "8000", "-ac", "1", "-c:a", "pcm_s16le", str(temporary)], timeout=1800)
    atomic_replace_file(temporary, target, attempts=8, delay_seconds=0.12)
    return target, "ffmpeg_probe"


def _speech_overlap_seconds(scene_start: float, scene_end: float, speech_windows: list[dict[str, float]]) -> float:
    total = 0.0
    for item in speech_windows:
        start = float(item.get("start") or 0.0)
        end = float(item.get("end") or start)
        total += max(0.0, min(scene_end, end) - max(scene_start, start))
    return total


def audit_scene_audio_gaps(
    scenes: list[dict[str, Any]],
    *,
    source_audio_path: Path | str | None = None,
    source_audio_missing: bool = False,
    speech_windows: list[dict[str, float]] | None = None,
    rms_threshold_dbfs: float = _GAP_RMS_DBFS,
    max_speech_ratio: float = _MAX_SPEECH_RATIO,
) -> list[dict[str, Any]]:
    speech_windows = list(speech_windows or [])
    measured: dict[int, float] = {}
    audio_path = Path(source_audio_path) if source_audio_path else None
    if audio_path and audio_path.is_file():
        try:
            with wave.open(str(audio_path), "rb") as reader:
                width = reader.getsampwidth()
                rate = reader.getframerate()
                channels = reader.getnchannels()
                frames = reader.getnframes()
                if width != 2:
                    audio_path = None
                else:
                    for index, scene in enumerate(scenes):
                        start = max(0.0, float(scene.get("start") or 0.0))
                        end = max(start, float(scene.get("end") or start))
                        begin = min(frames, int(start * rate))
                        count = max(0, min(frames - begin, int((end - start) * rate)))
                        reader.setpos(begin)
                        raw = reader.readframes(count)
                        pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
                        if channels > 1 and pcm.size:
                            pcm = pcm.reshape(-1, channels).mean(axis=1)
                        rms = float(np.sqrt(np.mean(pcm * pcm) + 1e-12)) if pcm.size else 0.0
                        measured[index] = 20.0 * math.log10(max(rms, 1e-9))
        except Exception:
            measured = {}
            audio_path = None

    audit: list[dict[str, Any]] = []
    for index, scene in enumerate(scenes):
        kind = str(scene.get("scene_type") or "other").casefold()
        start = max(0.0, float(scene.get("start") or 0.0))
        end = max(start, float(scene.get("end") or (start + float(scene.get("duration") or 0.0))))
        duration = end - start
        raw_speech = scene.get("speech_ratio")
        speech_known = raw_speech is not None
        speech_ratio = max(0.0, min(1.0, float(raw_speech or 0.0)))
        overlap = _speech_overlap_seconds(start, end, speech_windows)
        rms_dbfs = measured.get(index)
        allowed = True
        reason = "verified_missing_original_audio"
        if kind not in _FILL_TYPES:
            allowed, reason = False, "scene_type_preserves_dialogue"
        elif not speech_known:
            allowed, reason = False, "speech_ratio_unknown"
        elif speech_ratio > max_speech_ratio:
            allowed, reason = False, "scene_contains_speech"
        elif overlap > 0.10:
            allowed, reason = False, "dubbed_speech_overlaps_scene"
        elif duration < 0.5:
            allowed, reason = False, "scene_too_short"
        elif source_audio_missing:
            allowed, reason = True, "source_has_no_audio_stream"
        elif rms_dbfs is None:
            allowed, reason = False, "source_audio_not_verified"
        elif rms_dbfs > float(rms_threshold_dbfs):
            allowed, reason = False, "original_audio_present"
        audit.append({
            "scene_index": index,
            "scene_id": scene.get("scene_id", index + 1),
            "start": round(start, 3), "end": round(end, 3), "duration": round(duration, 3),
            "scene_type": kind, "speech_ratio": round(speech_ratio, 4),
            "speech_overlap_seconds": round(overlap, 3),
            "source_rms_dbfs": round(rms_dbfs, 3) if rms_dbfs is not None else None,
            "fill_allowed": bool(allowed), "fill_reason": reason,
        })
    return audit


def build_scene_soundtrack_plan(scenes: list[dict[str, Any]], *, gap_audit: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    audit_by_index = {int(item.get("scene_index") or 0): item for item in (gap_audit or [])}
    rows = []
    for index, scene in enumerate(scenes):
        kind = str(scene.get("scene_type") or "other").casefold()
        mood, base_intensity, effects = _SCENE_POLICY.get(kind, _SCENE_POLICY["other"])
        start = max(0.0, float(scene.get("start") or 0.0))
        end = max(start, float(scene.get("end") or (start + float(scene.get("duration") or 0.0))))
        duration = max(0.0, end - start)
        score = scene_score(scene)
        intensity = round(max(0.05, min(0.45, base_intensity * (0.75 + 0.5 * score))), 3)
        audit = dict(audit_by_index.get(index) or {})
        fill_allowed = bool(audit.get("fill_allowed"))
        rows.append({
            "scene_index": index, "scene_id": scene.get("scene_id", index + 1),
            "scene_type": kind, "start": round(start, 3), "end": round(end, 3), "duration": round(duration, 3),
            "score": score, "fill_allowed": fill_allowed,
            "fill_reason": str(audit.get("fill_reason") or "not_audio_audited"),
            "source_rms_dbfs": audit.get("source_rms_dbfs"),
            "speech_ratio": audit.get("speech_ratio", scene.get("speech_ratio")),
            "music": {"mood": mood, "intensity": intensity, "generate": bool(fill_allowed and duration >= 2.0 and kind in _MUSIC_TYPES)},
            "effects": list(effects) if fill_allowed else [],
        })
    return {"version": VERSION, "scenes": rows}


def render_scene_soundtrack(
    *, scenes: list[dict[str, Any]], output_dir: Path | str,
    source_audio_path: Path | str | None = None, source_media_path: Path | str | None = None,
    speech_windows: list[dict[str, float]] | None = None,
) -> dict[str, Any]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    probe_path, probe_status = _ensure_probe_audio(source_audio_path=source_audio_path, source_media_path=source_media_path, output_dir=root)
    audit = audit_scene_audio_gaps(
        scenes, source_audio_path=probe_path,
        source_audio_missing=(probe_status == "source_has_no_audio_stream"),
        speech_windows=speech_windows,
    )
    plan = build_scene_soundtrack_plan(scenes, gap_audit=audit)
    assets: list[dict[str, Any]] = []
    for row in plan["scenes"]:
        if not row.get("fill_allowed"):
            continue
        idx = int(row["scene_index"])
        duration = float(row["duration"])
        if row["music"]["generate"]:
            music_path = root / f"scene_{idx:04d}_music.wav"
            music = synthesize_original_music(
                output_path=music_path,
                request=OriginalMusicRequest(duration_seconds=min(120.0, duration), mood=str(row["music"]["mood"]), intensity=float(row["music"]["intensity"]), sample_rate=48_000),
            )
            level = level_wav_pcm16(music_path, role="music")
            assets.append({"scene_index": idx, "kind": "music", "path": music["output_path"], "start": row["start"], "end": row["end"], "duration_seconds": music.get("duration_seconds"), "level": level})
        for effect_index, effect in enumerate(row["effects"]):
            sfx_path = root / f"scene_{idx:04d}_sfx_{effect_index:02d}_{effect}.wav"
            sfx = synthesize_original_sfx(
                output_path=sfx_path,
                request=OriginalSfxRequest(kind=str(effect), duration_seconds=min(max(0.25, duration * 0.12), 3.0), intensity=min(0.9, 0.35 + float(row["score"]) * 0.45), seed=idx * 101 + effect_index),
            )
            level = level_wav_pcm16(sfx_path, role="sfx")
            assets.append({"scene_index": idx, "kind": "sfx", "effect": effect, "path": sfx["output_path"], "start": row["start"], "end": row["end"], "duration_seconds": sfx.get("duration_seconds"), "level": level})
    manifest = {
        "version": VERSION, "plan": plan, "gap_audit": audit, "assets": assets,
        "source_audio_probe_path": str(probe_path or ""), "source_audio_probe_status": probe_status,
        "verified_gap_scene_count": sum(bool(x.get("fill_allowed")) for x in audit),
        "asset_count": len(assets),
    }
    manifest_path = root / "scene_soundtrack_manifest.json"
    atomic_write_json(manifest_path, manifest, attempts=8, delay_seconds=0.12)
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def apply_scene_soundtrack_fill(*, video_path: Path | str, soundtrack: dict[str, Any], max_assets: int = 48, progress=None) -> dict[str, Any]:
    video = Path(video_path).resolve()
    assets = [dict(x) for x in (soundtrack.get("assets") or []) if Path(str(x.get("path") or "")).is_file()]
    selected = assets[:max(0, int(max_assets))]
    if not selected:
        return {"version": VERSION, "status": "no_verified_gap_assets", "changed": False, "video_path": str(video), "asset_count": 0}
    from novelfinder.services.dubbing_core.ffmpeg import probe, resolve_ffmpeg, run
    source = probe(video)
    if not source.get("has_audio"):
        return {"version": VERSION, "status": "dubbed_video_has_no_audio", "changed": False, "video_path": str(video), "asset_count": len(selected)}
    args = [resolve_ffmpeg(), "-y", "-i", str(video)]
    filters: list[str] = []
    labels: list[str] = []
    for n, asset in enumerate(selected, start=1):
        path = Path(str(asset.get("path"))).resolve()
        args += ["-i", str(path)]
        start = max(0.0, float(asset.get("start") or 0.0))
        duration = max(0.05, float(asset.get("duration_seconds") or 1.0))
        fade_in = min(0.15, duration / 4.0)
        fade_out = min(0.25, duration / 4.0)
        fade_out_start = max(0.0, duration - fade_out)
        label = f"fill{n}"
        filters.append(
            f"[{n}:a]aresample=48000,atrim=0:{duration:.3f},afade=t=in:st=0:d={fade_in:.3f},"
            f"afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f},adelay={int(round(start*1000))}:all=1[{label}]"
        )
        labels.append(f"[{label}]")
    from novelfinder.services.dubbing_core.ffmpeg import SCENE_FILL_MASTER_FILTER
    master = SCENE_FILL_MASTER_FILTER
    filters.append(f"[0:a]{''.join(labels)}amix=inputs={len(labels)+1}:duration=first:dropout_transition=0:normalize=0,{master}[mix]")
    graph = ";".join(filters)
    temporary = video.with_name(video.stem + ".scene_fill.tmp.mp4")
    temporary.unlink(missing_ok=True)
    args += ["-filter_complex", graph, "-map", "0:v:0", "-map", "[mix]", "-map_metadata", "0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", str(temporary)]
    try:
        run(args, timeout=None)
        if progress is not None:
            progress("Dublagem: FFmpeg terminou; verificando a duração e o áudio", .995)
        made = probe(temporary)
        if source.get("duration") and made.get("duration") and float(made["duration"]) < float(source["duration"]) * 0.99:
            raise RuntimeError("scene gap-fill output is shorter than the source")
        atomic_replace_file(temporary, video, attempts=8, delay_seconds=0.2)
        if progress is not None:
            progress("Dublagem: complemento de cena validado e aplicado", .998)
        return {"version": VERSION, "status": "applied", "changed": True, "video_path": str(video), "asset_count": len(selected), "deferred_asset_count": max(0, len(assets)-len(selected)), "applied_in": "post_mux_remux", "full_video_remux": True}
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        return {"version": VERSION, "status": "failed_safe_original_preserved", "changed": False, "video_path": str(video), "asset_count": len(selected), "error": f"{type(exc).__name__}: {exc}"[:1000]}
