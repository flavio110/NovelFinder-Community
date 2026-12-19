from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import json
import math
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

VERSION = "A1.8.0.4-premix-forensic-self-heal"
ROOT = derive_project_root()
DIAG = ROOT / "data" / "diagnostics"
LATEST_REPORT = DIAG / "novelfinder_premix_self_heal_a1804_latest.json"
MIN_RATIO = 0.985
_MKDIR_CACHE: set[str] = set()


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    _aj_pd = str(path.parent)
    if _aj_pd not in _MKDIR_CACHE:
        path.parent.mkdir(parents=True, exist_ok=True)
        _MKDIR_CACHE.add(_aj_pd)
    tmp = path.with_name(path.name + f".{os.getpid()}.{time.time_ns()}.tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, path)


def _append_jsonl(path: Path, data: dict[str, Any]) -> None:
    _ajl_pd = str(path.parent)
    if _ajl_pd not in _MKDIR_CACHE:
        path.parent.mkdir(parents=True, exist_ok=True)
        _MKDIR_CACHE.add(_ajl_pd)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(data, ensure_ascii=False, default=str) + "\n")
        stream.flush()


def _resolve_ffmpeg() -> Path | None:
    env = str(os.environ.get("FFMPEG_BINARY") or "").strip().strip('"')
    candidates = []
    if env:
        candidates.append(Path(env))
    found = shutil.which("ffmpeg")
    if found:
        candidates.append(Path(found))
    candidates.extend([
        ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe",
        ROOT / "ffmpeg" / "bin" / "ffmpeg.exe",
        ROOT / "bin" / "ffmpeg.exe",
        ROOT / "tools" / "ffmpeg.exe",
    ])
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            pass
    return None


def _resolve_ffprobe(ffmpeg: Path | None = None) -> Path | None:
    env = str(os.environ.get("FFPROBE_BINARY") or "").strip().strip('"')
    candidates = []
    if env:
        candidates.append(Path(env))
    found = shutil.which("ffprobe")
    if found:
        candidates.append(Path(found))
    if ffmpeg is not None:
        candidates.append(ffmpeg.with_name("ffprobe.exe" if ffmpeg.suffix.lower() == ".exe" else "ffprobe"))
    candidates.extend([
        ROOT / "tools" / "ffmpeg" / "bin" / "ffprobe.exe",
        ROOT / "ffmpeg" / "bin" / "ffprobe.exe",
        ROOT / "bin" / "ffprobe.exe",
        ROOT / "tools" / "ffprobe.exe",
    ])
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            pass
    return None


def probe_media(path: Path | str | None) -> dict[str, Any]:
    p = Path(path) if path else None
    result: dict[str, Any] = {
        "path": str(p) if p else "",
        "exists": False,
        "duration": 0.0,
        "audio_streams": 0,
        "size": 0,
    }
    if p is None:
        return result
    try:
        _pm_sz = p.stat().st_size
    except OSError:
        return result
    result["exists"] = True
    result["size"] = int(_pm_sz)
    ffprobe = _resolve_ffprobe(_resolve_ffmpeg())
    if ffprobe is None:
        result["probe_error"] = "ffprobe_not_found"
        return result
    command = [
        str(ffprobe), "-v", "error", "-show_entries",
        "format=duration:stream=codec_type,duration", "-of", "json", str(p),
    ]
    try:
        cp = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    except Exception as exc:
        result["probe_error"] = f"{type(exc).__name__}:{exc}"
        return result
    if cp.returncode != 0:
        result["probe_error"] = (cp.stderr or cp.stdout or "ffprobe_failed")[-1200:]
        return result
    try:
        data = json.loads(cp.stdout or "{}")
    except Exception as exc:
        result["probe_error"] = f"json:{type(exc).__name__}:{exc}"
        return result
    try:
        result["duration"] = max(0.0, float((data.get("format") or {}).get("duration") or 0.0))
    except Exception:
        result["duration"] = 0.0
    streams = data.get("streams") or []
    result["audio_streams"] = sum(1 for item in streams if str(item.get("codec_type") or "") == "audio")
    audio_durations = []
    for item in streams:
        if str(item.get("codec_type") or "") != "audio":
            continue
        try:
            value = float(item.get("duration") or 0.0)
        except Exception:
            value = 0.0
        if value > 0:
            audio_durations.append(value)
    if audio_durations:
        result["audio_duration_max"] = max(audio_durations)
    return result


def _duration_ok(info: dict[str, Any], expected: float, ratio: float = MIN_RATIO) -> bool:
    return bool(
        info.get("exists")
        and int(info.get("audio_streams") or 0) > 0
        and float(info.get("duration") or 0.0) >= max(0.01, float(expected)) * float(ratio)
    )


def _unique_temp(output_path: Path, tag: str) -> Path:
    safe = re_sub_nonword(tag)
    return output_path.with_name(
        f"{output_path.stem}.{safe}.{os.getpid()}.{time.time_ns()}{output_path.suffix}"
    )


def re_sub_nonword(value: str) -> str:
    return "".join(ch if (ch.isalnum() or ch in "_-") else "_" for ch in str(value))[:32] or "tmp"


def _run(command: list[str], timeout: float) -> tuple[int, str]:
    try:
        cp = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
        tail = ((cp.stderr or "") + "\n" + (cp.stdout or ""))[-5000:]
        return int(cp.returncode), tail
    except subprocess.TimeoutExpired as exc:
        return 124, f"TimeoutExpired:{exc}"
    except Exception as exc:
        return 125, f"{type(exc).__name__}:{exc}"


def _build_exact_filter(
    *,
    expected: float,
    original_volume: float,
    mix_mode: str,
    preserve_expression: str,
    has_source: bool,
) -> tuple[str, str]:
    dur = max(0.01, float(expected))
    vol = min(1.0, max(0.0, float(original_volume)))
    quality = str(mix_mode or "fast").casefold() == "quality"
    norm = "loudnorm=I=-16:TP=-1.5:LRA=11" if quality else "alimiter=limit=0.95"

    if not has_source:
        filt = (
            f"[0:a]aresample=48000,apad,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS,"
            f"{norm},apad,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS[aout]"
        )
        return filt, "dub_only_exact"

    if preserve_expression:
        keep_gain = max(0.0, 1.0 - vol)
        filt = (
            f"[0:a]aresample=48000,apad,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS[origraw];"
            f"[1:a]aresample=48000,apad,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS[dubraw0];"
            f"[dubraw0]volume='if(gt({preserve_expression},0),0,1)':eval=frame,{norm}[dub];"
            f"[origraw]asplit=2[origbase][origkeep];"
            f"[origbase]volume={vol:.6f}[orig];"
            f"[origkeep]volume='if(gt({preserve_expression},0),{keep_gain:.6f},0)':eval=frame[keep];"
            f"[orig][keep][dub]amix=inputs=3:duration=longest:dropout_transition=0:normalize=0,alimiter=limit=0.95:level=0:latency=1[mixed];"
            f"[mixed]apad,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS[aout]"
        )
        return filt, "source_plus_dub_preserve_exact"

    filt = (
        f"[0:a]aresample=48000,apad,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS,volume={vol:.6f}[orig];"
        f"[1:a]aresample=48000,apad,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS,{norm}[dub];"
        f"[orig][dub]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0,alimiter=limit=0.95:level=0:latency=1[mixed];"
        f"[mixed]apad,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS[aout]"
    )
    return filt, "source_plus_dub_exact"


def _render_exact(
    *,
    source: Path | None,
    dub_chunk: Path,
    output_path: Path,
    chunk_start: float,
    chunk_duration: float,
    original_volume: float,
    mix_mode: str,
    preserve_expression: str,
) -> dict[str, Any]:
    ffmpeg = _resolve_ffmpeg()
    if ffmpeg is None:
        return {"ok": False, "reason": "ffmpeg_not_found"}
    expected = max(0.01, float(chunk_duration))
    temporary = _unique_temp(output_path, "a1804")
    _rp = str(temporary.parent)
    if _rp not in _MKDIR_CACHE:
        temporary.parent.mkdir(parents=True, exist_ok=True)
        _MKDIR_CACHE.add(_rp)
    try:
        has_source = bool(source and source.is_file())
        filt, strategy = _build_exact_filter(
            expected=expected,
            original_volume=original_volume,
            mix_mode=mix_mode,
            preserve_expression=preserve_expression,
            has_source=has_source,
        )
        command = [str(ffmpeg), "-hide_banner", "-nostdin", "-y"]
        if has_source:
            # Seek only the source input. The dub chunk is already local to the block.
            command += ["-ss", f"{max(0.0, float(chunk_start)):.6f}", "-i", str(source)]
            command += ["-i", str(dub_chunk)]
        else:
            command += ["-i", str(dub_chunk)]
        command += [
            "-filter_complex", filt,
            "-map", "[aout]",
            "-vn", "-ar", "48000", "-ac", "2", "-c:a", "flac",
            "-threads", "0", str(temporary),
        ]
        timeout = policy_dynamic_value('dyn_28e6cf1f018a358179f1b352', max(120.0, min(1800.0, expected * 1.2 + 90.0)))
        rc, tail = _run(command, timeout)
        info = probe_media(temporary)
        ok = rc == 0 and _duration_ok(info, expected)
        result = {
            "ok": ok,
            "strategy": strategy,
            "returncode": rc,
            "output": info,
            "stderr_tail": tail,
            "source": str(source) if source else "",
        }
        if not ok:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            return result
        # Atomic publication. The old invalid file was already quarantined by A1.5.2.4.
        os.replace(temporary, output_path)
        result["output"] = probe_media(output_path)
        result["published"] = True
        return result
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def repair_premix_exact(
    *,
    video_path: Path | str,
    background_audio_path: Path | str | None,
    dub_chunk: Path | str,
    output_path: Path | str,
    chunk_start: float,
    chunk_duration: float,
    original_volume: float,
    mix_mode: str,
    preserve_expression: str = "",
    block_index: int = -1,
    previous_measured: float = 0.0,
) -> tuple[Path | None, dict[str, Any]]:
    started = time.time()
    video = Path(video_path)
    bg = Path(background_audio_path) if background_audio_path else None
    dub = Path(dub_chunk)
    output = Path(output_path)
    expected = max(0.01, float(chunk_duration))
    required_end = max(0.0, float(chunk_start)) + expected

    video_info = probe_media(video)
    bg_info = probe_media(bg)
    dub_info = probe_media(dub)
    pre_output_info = probe_media(output)

    report: dict[str, Any] = {
        "version": VERSION,
        "timestamp": time.time(),
        "block_index": int(block_index),
        "chunk_start": float(chunk_start),
        "expected_duration": expected,
        "required_end": required_end,
        "previous_measured": float(previous_measured or 0.0),
        "video": video_info,
        "background": bg_info,
        "dub_chunk": dub_info,
        "pre_output": pre_output_info,
        "attempts": [],
        "status": "running",
    }

    # Never make a missing/short dubbed chunk look successful by padding it.
    # A valid full-duration dub bed is the authority that all speech exists.
    if not _duration_ok(dub_info, expected):
        report["status"] = "blocked_dub_chunk_short"
        report["reason"] = "PREMIX_SELF_HEAL_BLOCKED_DUB_CHUNK_SHORT"
        report["elapsed_seconds"] = time.time() - started
        _record_report(output, report)
        return None, report

    candidates: list[tuple[str, Path | None]] = []
    if (
        bg is not None
        and bg_info.get("exists")
        and int(bg_info.get("audio_streams") or 0) > 0
        and float(bg_info.get("duration") or 0.0) >= required_end * MIN_RATIO
    ):
        candidates.append(("background_exact", bg))
    if video_info.get("exists") and int(video_info.get("audio_streams") or 0) > 0:
        candidates.append(("video_exact", video))
    # Last safe fallback still preserves every dubbed sample. It only loses original
    # background if both source-mix attempts fail.
    candidates.append(("dub_only_exact", None))

    seen: set[str] = set()
    for label, source in candidates:
        key = str(source.resolve()).casefold() if source else "__dub_only__"
        if key in seen:
            continue
        seen.add(key)
        attempt = _render_exact(
            source=source,
            dub_chunk=dub,
            output_path=output,
            chunk_start=chunk_start,
            chunk_duration=expected,
            original_volume=original_volume,
            mix_mode=mix_mode,
            preserve_expression=preserve_expression,
        )
        attempt["label"] = label
        report["attempts"].append(attempt)
        if attempt.get("ok"):
            final = probe_media(output)
            if _duration_ok(final, expected):
                report["status"] = "healed"
                report["selected_strategy"] = label
                report["final_output"] = final
                report["elapsed_seconds"] = time.time() - started
                _record_report(output, report)
                return output, report

    report["status"] = "failed"
    report["reason"] = "PREMIX_SELF_HEAL_ALL_EXACT_ATTEMPTS_FAILED"
    report["elapsed_seconds"] = time.time() - started
    _record_report(output, report)
    return None, report


def _record_report(output: Path, report: dict[str, Any]) -> None:
    local = output.parent / "premix_self_heal_a1804.jsonl"
    try:
        _append_jsonl(local, report)
    except Exception:
        pass
    try:
        _atomic_json(LATEST_REPORT, report)
    except Exception:
        pass
