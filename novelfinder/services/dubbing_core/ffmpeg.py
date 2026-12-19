from __future__ import annotations
import contextvars
import json
from contextlib import contextmanager
import os
import re, shutil, subprocess, tempfile
from pathlib import Path
from typing import Callable, Any

class FFmpegError(RuntimeError): pass

def _default_timeout() -> float:
    # Generous, configurable ceiling so a hung ffmpeg cannot block forever.
    try:
        value = float(os.getenv("NOVELFINDER_FFMPEG_TIMEOUT_SECONDS", "3600"))
    except ValueError:
        value = 3600.0
    return value if value > 0 else 3600.0

def resolve_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if path: return path
    try:
        from novelfinder.services.dubbing import resolve_ffmpeg_executable
        path = resolve_ffmpeg_executable()
    except Exception:
        path = None
    if not path: raise FFmpegError("FFmpeg não encontrado")
    return str(path)

def resolve_ffprobe() -> str | None:
    path = shutil.which("ffprobe")
    if path:
        return path
    try:
        ffmpeg_path = Path(resolve_ffmpeg())
    except FFmpegError:
        return None
    candidate = ffmpeg_path.with_name("ffprobe.exe" if ffmpeg_path.suffix.casefold() == ".exe" else "ffprobe")
    return str(candidate) if candidate.is_file() else None

def run(args: list[str], *, timeout: float | None = None, cwd: Path | None = None,
        on_process_started: Callable[[Any], None] | None = None) -> subprocess.CompletedProcess[str]:
    if timeout is None:
        timeout = _default_timeout()
    command = [resolve_ffmpeg() if a.casefold() == "ffmpeg" and i == 0 else a for i, a in enumerate(args)]
    try:
        if on_process_started is None:
            result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=str(cwd) if cwd else None)
        else:
            process = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
                cwd=str(cwd) if cwd else None,
            )
            try:
                on_process_started(process)
                stdout, stderr = process.communicate(timeout=timeout)
            except BaseException:
                if process.poll() is None:
                    process.kill()
                try:
                    process.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
                raise
            result = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    except subprocess.TimeoutExpired as exc:
        raise FFmpegError(f"FFmpeg excedeu o limite de {int(timeout or 0)} s") from exc
    if result.returncode:
        raise FFmpegError(result.stderr[-2000:] or f"ffmpeg exit {result.returncode}")
    return result

def extract_audio(video: Path, output: Path, sample_rate: int = 48000, *, timeout: float | None = None) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-y", "-i", str(video), "-vn", "-ar", str(sample_rate), "-ac", "1", str(output)], timeout=timeout)
    return output

def probe(media: Path) -> dict:
    """Return container and first-class audio-stream duration when available."""
    ffprobe = resolve_ffprobe()
    if ffprobe:
        try:
            result = subprocess.run(
                [
                    ffprobe, "-v", "error", "-show_entries",
                    "format=duration:stream=codec_type,duration", "-of", "json", str(media),
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
            )
            payload = json.loads(result.stdout or "{}") if result.returncode == 0 else {}
            streams = payload.get("streams") or []
            audio_streams = [item for item in streams if str(item.get("codec_type") or "") == "audio"]
            audio_durations = []
            for item in audio_streams:
                try:
                    value = float(item.get("duration") or 0.0)
                except (TypeError, ValueError):
                    value = 0.0
                if value > 0:
                    audio_durations.append(value)
            try:
                duration = float((payload.get("format") or {}).get("duration") or 0.0) or None
            except (TypeError, ValueError):
                duration = None
            if result.returncode == 0 and (duration is not None or streams):
                return {
                    "duration": duration,
                    "has_audio": bool(audio_streams),
                    "audio_duration": max(audio_durations) if audio_durations else None,
                    "probe_source": "ffprobe",
                }
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            pass

    # Keep a fallback for minimal installations that only provide ffmpeg.
    try:
        listing = subprocess.run([resolve_ffmpeg(), "-hide_banner", "-i", str(media)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stderr or ""
    except Exception:
        return {"duration": None, "has_audio": True, "audio_duration": None, "probe_source": "fallback"}
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", listing)
    duration = int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3)) if match else None
    return {
        "duration": duration,
        "has_audio": bool(re.search(r"Stream #\d+:\d+.*Audio:", listing)),
        "audio_duration": None,
        "probe_source": "ffmpeg",
    }

# Ducking ramps: the original fades down just before dubbed speech and back up
# after it, in small steps so the gain change never clicks; regions closer
# than _DUCK_JOIN_GAP are treated as one so the music does not pump between
# lines.
_DUCK_DOWN_SECONDS, _DUCK_UP_SECONDS, _DUCK_STEPS, _DUCK_JOIN_GAP = 0.15, 0.30, 6, 0.45

def duck_regions_merged(regions: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for start, end in sorted((float(a), float(b)) for a, b in regions if float(b) > float(a)):
        if merged and start - merged[-1][1] < _DUCK_JOIN_GAP:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged

def duck_commands(
    regions: list[tuple[float, float]],
    low: float,
    target: str = "volume@duck",
    *,
    high: float = 1.0,
) -> str:
    """asendcmd script lowering `target` to `low` and restoring it to `high`."""
    low = max(0.0, min(1.0, float(low)))
    high = max(low, min(1.0, float(high)))
    lines: list[str] = []
    for start, end in duck_regions_merged(regions):
        down_start = max(0.0, start - _DUCK_DOWN_SECONDS)
        for step in range(_DUCK_STEPS):
            level = high - (high - low) * (step + 1) / _DUCK_STEPS
            lines.append(f"{down_start + (start - down_start) * step / _DUCK_STEPS:.3f} {target} volume {level:.4f};")
        for step in range(_DUCK_STEPS):
            level = low + (high - low) * (step + 1) / _DUCK_STEPS
            lines.append(f"{end + _DUCK_UP_SECONDS * step / _DUCK_STEPS:.3f} {target} volume {level:.4f};")
    return "\n".join(lines) + ("\n" if lines else "")


SCENE_FILL_MASTER_FILTER = (
    "acompressor=threshold=-18dB:ratio=1.6:attack=20:release=250,"
    "loudnorm=I=-16:TP=-1.5:LRA=9,aresample=48000,alimiter=limit=0.95"
)
_SCENE_FILL_CONTEXT: contextvars.ContextVar = contextvars.ContextVar(
    "novelfinder_scene_fill", default=None
)


def _normalized_scene_assets(assets) -> list[dict]:
    normalized = []
    for asset in list(assets or [])[:48]:
        if not isinstance(asset, dict):
            continue
        path = Path(str(asset.get("path") or ""))
        if not path.is_file():
            continue
        try:
            start = max(0.0, float(asset.get("start") or 0.0))
            duration = max(0.05, float(asset.get("duration_seconds") or 1.0))
        except (TypeError, ValueError):
            continue
        normalized.append({
            "path": str(path.resolve()), "start": start,
            "duration_seconds": duration, "kind": str(asset.get("kind") or ""),
        })
    return normalized


@contextmanager
def scene_fill_for_mux(video, assets):
    """Register verified scene assets for the single final mux of ``video``.

    Yields None when no asset exists on disk; otherwise a mutable state dict
    that mux()/recovery update (pending -> applied / mux_fill_failed).
    """
    normalized = _normalized_scene_assets(assets)
    if not normalized:
        yield None
        return
    state = {
        "status": "pending", "applied": False, "applied_via": None,
        "asset_count": len(normalized), "assets": normalized,
        "video_path": str(Path(video).resolve()), "error": "",
    }
    previous = _SCENE_FILL_CONTEXT.get()
    registry = dict(previous or {})
    registry[state["video_path"]] = state
    token = _SCENE_FILL_CONTEXT.set(registry)
    try:
        yield state
    finally:
        _SCENE_FILL_CONTEXT.reset(token)


def scene_fill_state_for(video):
    registry = _SCENE_FILL_CONTEXT.get() or {}
    return registry.get(str(Path(video).resolve()))


def _scene_fill_graph(plain_graph: str, state: dict, first_input: int) -> str:
    if not plain_graph.endswith("[mix]"):
        raise FFmpegError("scene fill requires a mux graph ending in [mix]")
    parts = [plain_graph[: -len("[mix]")] + "[scenepre]"]
    labels = []
    for offset, asset in enumerate(state["assets"]):
        number = offset + 1
        duration = float(asset["duration_seconds"])
        fade_in = min(0.15, duration / 4.0)
        fade_out = min(0.25, duration / 4.0)
        fade_out_start = max(0.0, duration - fade_out)
        label = f"scenefill{number}"
        parts.append(
            f"[{first_input + offset}:a]aresample=48000,atrim=0:{duration:.3f},"
            f"afade=t=in:st=0:d={fade_in:.3f},"
            f"afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f},"
            f"adelay={int(round(float(asset['start']) * 1000))}:all=1[{label}]"
        )
        labels.append(f"[{label}]")
    parts.append(
        f"[scenepre]{''.join(labels)}amix=inputs={len(labels) + 1}:duration=first:"
        f"dropout_transition=0:normalize=0,{SCENE_FILL_MASTER_FILTER}[mix]"
    )
    return ";".join(parts)


def mux(video: Path, audio: Path, output: Path, original_volume: float = 0.12, *,
        duck_regions: list[tuple[float, float]] | None = None, voice_filter: str = "", master_filter: str = "",
        vocal_removed_background_audio: Path | None = None, background_audio_volume: float = 0.85,
        timeout: float | None = None, on_process_started: Callable[[Any], None] | None = None) -> Path:
    """Mix the dub over source audio or a supplied vocals-removed stem.

    Without a separated stem, duck_regions keep the original mix at full level
    outside dubbed speech and reduce the whole mix during speech; without them
    the whole original mix sits at original_volume. A supplied background stem replaces
    the original mixed track entirely, so original speech is not reintroduced.
    The result must keep practically the whole duration of the source, or it is rejected."""
    # ffmpeg runs from a temporary directory (for the ducking script), so
    # every path it is given must be absolute.
    video, audio, output = Path(video).resolve(), Path(audio).resolve(), Path(output).resolve()
    background = Path(vocal_removed_background_audio).resolve() if vocal_removed_background_audio else None
    if not 0 <= float(background_audio_volume) <= 1:
        raise ValueError("background_audio_volume must be between 0 and 1")
    output.parent.mkdir(parents=True, exist_ok=True)
    source = probe(video)
    source_duration = float(source.get("duration") or 0.0)
    duration_fill = (
        f",asetpts=PTS-STARTPTS,apad,atrim=duration={source_duration:.3f}"
        if source_duration > 0 else ""
    )
    background_info = probe(background) if background else None
    if background:
        if not background_info or not background_info.get("has_audio"):
            raise FFmpegError("A faixa de fundo separada não contém áudio.")
        background_duration = float(background_info.get("duration") or 0.0)
        if source_duration <= 0 or background_duration <= 0:
            raise FFmpegError("Não foi possível confirmar a duração da faixa de fundo separada.")
        if background_duration < source_duration - 0.5:
            raise FFmpegError("A faixa de fundo separada é mais curta que o vídeo original.")
    dub_chain = voice_filter or "anull"
    master_chain = master_filter or "alimiter=limit=0.7943:level=false"
    with tempfile.TemporaryDirectory(prefix="novelfinder-mux-") as work:
        if background:
            background_level = float(background_audio_volume)
            if duck_regions:
                # Preserve music/effects, but lower the accompaniment modestly
                # under speech. The mixed-track floor is too quiet after separation.
                under_speech_level = min(background_level, max(float(original_volume), 0.40))
                (Path(work) / "duck.cmd").write_text(
                    duck_commands(duck_regions, under_speech_level, high=background_level),
                    encoding="utf-8",
                )
                background_chain = f"asendcmd=f=duck.cmd,volume@duck=volume={background_level:.4f}"
            else:
                background_chain = f"volume={background_level:.4f}"
            graph = (f"[2:a]{background_chain}{duration_fill}[bed];[1:a]{dub_chain}[dub];"
                     f"[bed][dub]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mixed];[mixed]{master_chain}[mix]")
        elif source["has_audio"]:
            if duck_regions:
                # Relative name, run from the temp dir: no drive-letter
                # escaping inside the filter graph on Windows.
                (Path(work) / "duck.cmd").write_text(duck_commands(duck_regions, original_volume), encoding="utf-8")
                original_chain = "asendcmd=f=duck.cmd,volume@duck=volume=1.0"
            else:
                original_chain = f"volume={original_volume}"
            graph = (f"[0:a]{original_chain}{duration_fill}[orig];[1:a]{dub_chain}[dub];"
                     f"[orig][dub]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mixed];[mixed]{master_chain}[mix]")
        else:
            graph = f"[1:a]{dub_chain}{duration_fill},{master_chain}[mix]"
        args = ["ffmpeg", "-y", "-i", str(video), "-i", str(audio)]
        if background:
            args += ["-i", str(background)]
        scene_state = scene_fill_state_for(video)
        plain_graph = graph
        plain_args = None
        if scene_state is not None:
            first_scene_input = 3 if background else 2
            graph = _scene_fill_graph(plain_graph, scene_state, first_scene_input)
            for asset in scene_state["assets"]:
                args += ["-i", asset["path"]]
        args += ["-filter_complex", graph, "-map", "0:v:0", "-map", "[mix]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]
        try:
            source_size = int(video.stat().st_size)
        except OSError:
            source_size = 0
        duration = float(source.get("duration") or 0.0)
        # Faststart is useful for direct progressive web playback, but for very
        # long/large production masters (especially YouTube-bound output) it
        # forces an additional MP4 atom relocation pass and extra disk I/O.
        use_faststart = bool(
            os.getenv("NOVELFINDER_FORCE_FASTSTART") == "1"
            or ((duration <= 3600.0 or duration <= 0.0) and (source_size <= 1_073_741_824 or source_size <= 0))
        )
        if use_faststart:
            args += ["-movflags", "+faststart"]
        args.append(str(output))
        if scene_state is not None:
            plain_args = ["ffmpeg", "-y", "-i", str(video), "-i", str(audio)]
            if background:
                plain_args += ["-i", str(background)]
            plain_args += ["-filter_complex", plain_graph, "-map", "0:v:0", "-map", "[mix]",
                           "-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]
            if use_faststart:
                plain_args += ["-movflags", "+faststart"]
            plain_args.append(str(output))

        def _run_mux(command: list[str], command_graph: str) -> None:
            try:
                run(command, timeout=timeout, cwd=Path(work), on_process_started=on_process_started)
            except FFmpegError as exc:
                if "normalize" not in str(exc):
                    raise
                # FFmpeg older than 4.4 has no amix normalize option: it always
                # divides by the input count, so restore the level afterwards.
                fallback = command_graph.replace(
                    ":normalize=0[mixed];[mixed]", "[mixed];[mixed]volume=2,"
                )
                if fallback == command_graph:
                    raise
                run([fallback if a == command_graph else a for a in command],
                    timeout=timeout, cwd=Path(work), on_process_started=on_process_started)

        try:
            _run_mux(args, graph)
        except FFmpegError as exc:
            if scene_state is None or plain_args is None:
                raise
            # The verified dub must not be lost to an optional scene effect:
            # retry once as the exact plain mux and record the failure.
            scene_state.update({
                "status": "mux_fill_failed", "applied": False,
                "applied_via": None, "error": str(exc)[:1000],
            })
            _run_mux(plain_args, plain_graph)
    produced = probe(output)
    produced_duration = float(produced.get("duration") or 0.0)
    if not produced.get("has_audio"):
        raise FFmpegError("O MP4 dublado foi gerado sem faixa de áudio.")
    if source_duration > 0 and (produced_duration <= 0 or produced_duration < source_duration - 0.5):
        raise FFmpegError(
            f"O MP4 dublado ficou com {produced_duration:.1f} s, mais curto que o vídeo original ({source_duration:.1f} s)."
        )
    output_audio_duration = produced.get("audio_duration")
    if produced.get("probe_source") == "ffprobe" and output_audio_duration is None:
        raise FFmpegError("Não foi possível confirmar a duração da faixa de áudio do MP4 dublado.")
    if source_duration > 0 and output_audio_duration is not None and float(output_audio_duration) < source_duration - 0.5:
        raise FFmpegError(
            "A faixa de áudio do MP4 dublado terminou antes do vídeo "
            f"({float(output_audio_duration):.1f} s de áudio para {source_duration:.1f} s de vídeo)."
        )
    if scene_state is not None and scene_state.get("status") != "mux_fill_failed":
        scene_state.update({
            "status": "applied", "applied": True,
            "applied_via": "final_mux", "error": "",
        })
    return output
