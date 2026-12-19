from __future__ import annotations

import hashlib
import json
import math
import os
import re
import queue
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable
from contextlib import contextmanager


MODEL_FILENAME = "UVR-MDX-NET-Inst_HQ_5.onnx"
SEPARATOR_VERSION = "0.47.0"
CHUNK_SECONDS = 180
CUDA_READINESS_MARKER = Path("runtime-cuda") / "readiness.json"
CUDA_RUNTIME_RELATIVE = Path("runtime-cuda") / "env312" / "Scripts" / "python.exe"


def _env_timeout(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, "") or default)
    except ValueError:
        value = default
    return value if value > 0 else default


class AudioSeparationError(RuntimeError):
    pass


def installation_root() -> Path:
    configured = os.environ.get("NOVELFINDER_AUDIO_SEPARATOR_HOME", "").strip()
    if configured:
        return Path(configured).expanduser()
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return Path(local_app_data) / "NovelFinder" / "audio-separator"
    return Path.home() / "AppData" / "Local" / "NovelFinder" / "audio-separator"


def _valid_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdefABCDEF" for character in value)
    )


def _positive_finite_number(value: object) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return value > 0 and math.isfinite(value)
    except (OverflowError, TypeError):
        return False


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validated_cuda_runtime_python(root: Path | None = None) -> Path | None:
    """Return the CUDA runtime only when its isolated inference evidence is valid."""
    base = (root or installation_root()).resolve()
    marker_path = (base / CUDA_READINESS_MARKER).resolve()
    expected_relative = CUDA_RUNTIME_RELATIVE.as_posix()
    try:
        marker_path.relative_to(base)
        manifest = json.loads(marker_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            return None
        if manifest.get("schema_version") != 1 or manifest.get("status") != "validated":
            return None
        if manifest.get("python_relative_path") != expected_relative:
            return None
        stack = manifest.get("stack")
        validation = manifest.get("validation")
        model = manifest.get("model")
        if not all(isinstance(value, dict) for value in (stack, validation, model)):
            return None
        providers = stack.get("providers")
        outputs = validation.get("output_sha256")
        if (
            stack.get("cuda_available") is not True
            or not isinstance(providers, list)
            or "CUDAExecutionProvider" not in providers
            or validation.get("status") != "passed"
            or validation.get("worker_exit_code") != 0
            or validation.get("cuda_execution_provider_available") is not True
            or not isinstance(validation.get("verified_outputs"), int)
            or validation.get("verified_outputs", 0) < 2
            or not _positive_finite_number(validation.get("source_duration_seconds"))
            or not _positive_finite_number(validation.get("wall_seconds"))
            or model.get("filename") != MODEL_FILENAME
            or not _valid_sha256(model.get("sha256"))
            or not _valid_sha256(manifest.get("runtime_python_sha256"))
            or not _valid_sha256(validation.get("source_sha256"))
            or not isinstance(outputs, dict)
            or len(outputs) < 2
            or any(not _valid_sha256(value) for value in outputs.values())
        ):
            return None
        candidate = (base / CUDA_RUNTIME_RELATIVE).resolve()
        candidate.relative_to(base)
        current_model = (base / "models" / MODEL_FILENAME).resolve()
        current_model.relative_to(base)
        if not candidate.is_file() or not current_model.is_file():
            return None
        if _sha256_file(candidate) != manifest["runtime_python_sha256"].casefold():
            return None
        if _sha256_file(current_model) != model["sha256"].casefold():
            return None
        return candidate
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def runtime_python() -> Path:
    configured = os.environ.get("NOVELFINDER_AUDIO_SEPARATOR_PYTHON", "").strip()
    if configured:
        return Path(configured).expanduser()
    root = installation_root()
    accelerator = os.environ.get(
        "NOVELFINDER_AUDIO_SEPARATOR_ACCELERATOR", "auto"
    ).strip().casefold()
    if accelerator in {"cpu", "off", "false", "0"}:
        return root / "runtime" / "Scripts" / "python.exe"
    return _validated_cuda_runtime_python(root) or root / "runtime" / "Scripts" / "python.exe"


def model_path(model_filename: str = MODEL_FILENAME) -> Path:
    return installation_root() / "models" / model_filename


def installation_ready(*, require_model: bool = True) -> bool:
    if not runtime_python().is_file():
        return False
    return not require_model or model_path().is_file()


def _valid_audio(path: Path, expected_duration: float) -> bool:
    try:
        if not path.is_file() or path.stat().st_size < 4096:
            return False
        from novelfinder.services.dubbing_core.ffmpeg import probe

        info = probe(path)
        duration = float(info.get("duration") or 0.0)
        return bool(
            info.get("has_audio")
            and expected_duration > 0
            and duration > 0
            and duration >= expected_duration - 0.5
        )
    except Exception:
        return False


def _run_logged(
    args: list[str],
    *,
    env: dict[str, str],
    progress: Callable[[float], None] | None = None,
    cwd: Path | None = None,
    timeout: float | None = None,
) -> tuple[str, ...]:
    if timeout is None:
        timeout = _env_timeout("NOVELFINDER_AUDIO_SEPARATOR_TIMEOUT_SECONDS", 4 * 3600.0)
    creationflags = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    process = subprocess.Popen(
        args,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=creationflags,
    )
    tail: list[str] = []
    current_chunk = 1
    total_chunks = 1
    last_ratio = 0.0
    deadline = time.monotonic() + timeout
    lines: queue.Queue[str | None] = queue.Queue()

    def _reader() -> None:
        assert process.stdout is not None
        try:
            for raw_line in process.stdout:
                lines.put(raw_line)
        finally:
            lines.put(None)

    threading.Thread(target=_reader, daemon=True).start()
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AudioSeparationError(
                    f"O separador local excedeu o limite de {int(timeout)} s e foi encerrado."
                )
            try:
                raw = lines.get(timeout=remaining)
            except queue.Empty:
                raise AudioSeparationError(
                    f"O separador local excedeu o limite de {int(timeout)} s e foi encerrado."
                ) from None
            if raw is None:
                break
            line = raw
            line = line.rstrip()
            if not line:
                continue
            tail.append(line)
            del tail[:-30]
            if progress:
                chunk = re.search(r"NOVELFINDER_AUDIO_SEPARATOR_CHUNK=(\d+)/(\d+)", line)
                if chunk:
                    current_chunk, total_chunks = int(chunk.group(1)), max(1, int(chunk.group(2)))
                    continue
                if "NOVELFINDER_AUDIO_SEPARATOR_CHUNK_DONE=" in line:
                    last_ratio = max(last_ratio, current_chunk / total_chunks)
                    progress(last_ratio)
                    continue
                match = re.search(r"(?<!\d)(\d{1,3}(?:\.\d+)?)\s*%", line)
                if match:
                    inner_ratio = max(0.0, min(1.0, float(match.group(1)) / 100.0))
                    ratio = ((current_chunk - 1) + inner_ratio) / total_chunks
                    last_ratio = max(last_ratio, ratio)
                    progress(last_ratio)
        try:
            code = process.wait(timeout=max(1.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise AudioSeparationError(
                f"O separador local excedeu o limite de {int(timeout)} s e foi encerrado."
            ) from None
    except BaseException:
        process.kill()
        try:
            process.wait(timeout=10)  # 19/12: never block forever on a stuck kill
        except subprocess.TimeoutExpired:
            pass
        raise
    if code:
        detail = "\n".join(tail[-8:])
        raise AudioSeparationError(f"O separador local encerrou com código {code}. {detail}"[:1800])
    return tuple(tail)


@contextmanager
def _separation_cache_lock(lock_path: Path):
    """Keep concurrent jobs from writing the same resumable stem cache.

    Non-blocking per-video lock shared with dubbing_prewarm (same
    ``.{cache_key}.lock`` path); a second writer fails fast with
    AudioSeparationError and the partial cache is preserved.
    """
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        locked = False
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError as exc:
            raise AudioSeparationError(
                "A separa\u00e7\u00e3o do mesmo v\u00eddeo j\u00e1 est\u00e1 ativa em outro processo; "
                "o cache parcial foi preservado."
            ) from exc
        try:
            yield
        finally:
            if locked:
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def prepare_instrumental_stem(
    source_video: Path,
    cache_dir: Path,
    *,
    progress: Callable[[str, float], None] | None = None,
    model_filename: str = MODEL_FILENAME,
    include_vocals: bool = False,
) -> tuple[Path, dict[str, Any]]:
    source_video = Path(source_video).resolve()
    if not source_video.is_file():
        raise AudioSeparationError("O vídeo de origem da separação não foi encontrado.")

    from novelfinder.services.dubbing_core.ffmpeg import probe

    source_info = probe(source_video)
    if not source_info.get("has_audio"):
        raise AudioSeparationError("O vídeo original não tem uma faixa de áudio para separar.")
    duration = float(source_info.get("duration") or 0.0)
    if duration <= 0:
        raise AudioSeparationError("Não foi possível confirmar a duração do áudio original.")

    stat = source_video.stat()
    cache_key = hashlib.sha256(
        f"{source_video}|{stat.st_size}|{stat.st_mtime_ns}|{model_filename}|{SEPARATOR_VERSION}".encode("utf-8")
    ).hexdigest()[:24]
    cache_dir = Path(cache_dir).resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f"{cache_key}.instrumental.flac"
    cached_vocals = cache_dir / f"{cache_key}.vocals.flac"
    instrumental_valid = _valid_audio(cached, duration)
    vocals_valid = include_vocals and _valid_audio(cached_vocals, duration)
    if instrumental_valid and (not include_vocals or vocals_valid):
        return cached, {
            "model": model_filename,
            "cache_hit": True,
            "duration_seconds": duration,
            "vocal_stem_path": str(cached_vocals) if include_vocals else "",
            "vocal_cache_hit": bool(vocals_valid),
        }

    with _separation_cache_lock(cache_dir / f".{cache_key}.lock"):
        # Recheck after locking: another process may have completed the final
        # cache between the first check and lock acquisition.
        instrumental_valid = _valid_audio(cached, duration)
        vocals_valid = include_vocals and _valid_audio(cached_vocals, duration)
        if instrumental_valid and (not include_vocals or vocals_valid):
            return cached, {
                "model": model_filename,
                "cache_hit": True,
                "duration_seconds": duration,
                "vocal_stem_path": str(cached_vocals) if include_vocals else "",
                "vocal_cache_hit": bool(vocals_valid),
            }

        python = runtime_python()
        if not python.is_file():
            raise AudioSeparationError(
                "O ambiente isolado de separação não está instalado. Instale o Audio Separator local antes de iniciar a dublagem."
            )
        expected_model = model_path(model_filename)
        if not expected_model.is_file():
            raise AudioSeparationError(f"O modelo local de separação não está instalado: {model_filename}")

        project_root = Path(__file__).resolve().parents[2]
        ffmpeg_dir = project_root / "tools" / "ffmpeg" / "bin"
        ffmpeg = ffmpeg_dir / "ffmpeg.exe"
        if not ffmpeg.is_file():
            raise AudioSeparationError("O FFmpeg local do NovelFinder não foi encontrado.")

        with tempfile.TemporaryDirectory(prefix="novelfinder-audio-separation-", dir=cache_dir) as temp_name:
            work_dir = Path(temp_name)
            source_chunks = work_dir / "source-chunks"
            source_chunks.mkdir()
            pattern = source_chunks / "source-%04d.wav"
            if progress:
                progress("Preparando o áudio original para separação local", 0.04)
            extract_args = [
                str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source_video), "-map", "0:a:0", "-vn", "-f", "segment",
                "-segment_time", str(CHUNK_SECONDS), "-reset_timestamps", "1", "-c:a", "pcm_s16le", str(pattern),
            ]
            try:
                extract = subprocess.run(
                    extract_args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=_env_timeout("NOVELFINDER_AUDIO_SEPARATOR_FFMPEG_TIMEOUT_SECONDS", 3600.0),
                )
            except subprocess.TimeoutExpired:
                raise AudioSeparationError("A extra??o do ?udio original excedeu o limite de tempo.") from None
            if extract.returncode:
                raise AudioSeparationError(f"Não foi possível extrair o áudio original: {extract.stderr[-900:]}")
            chunks = sorted(source_chunks.glob("source-*.wav"))
            if not chunks:
                raise AudioSeparationError("A extração não produziu trechos de áudio para separar.")

            separated_dir = work_dir / "separated"
            separated_dir.mkdir()
            environment = dict(os.environ)
            environment["PATH"] = str(ffmpeg_dir) + os.pathsep + environment.get("PATH", "")
            environment["AUDIO_SEPARATOR_MODEL_DIR"] = str(installation_root() / "models")
            environment["PYTHONUNBUFFERED"] = "1"
            environment["OMP_NUM_THREADS"] = "2"
            environment["MKL_NUM_THREADS"] = "2"
            environment["OPENBLAS_NUM_THREADS"] = "2"
            environment["NUMEXPR_NUM_THREADS"] = "2"
            worker = Path(__file__).with_name("audio_source_separation_worker.py")
            missing_instrumental = not instrumental_valid
            missing_vocals = include_vocals and not vocals_valid
            if missing_instrumental and missing_vocals:
                stem_mode = "both"
            elif missing_vocals:
                stem_mode = "vocals"
            else:
                stem_mode = "instrumental"
            args = [str(python), "-u", str(worker), str(separated_dir), stem_mode, model_filename, *map(str, chunks)]
            if progress:
                progress(f"Separando voz do fundo em {len(chunks)} trecho(s) pela IA local", 0.05)
            _run_logged(
                args,
                env=environment,
                cwd=work_dir,
                progress=(lambda ratio: progress("Separando voz do fundo com a IA local", 0.05 + ratio * 0.75)) if progress else None,
            )

            def assemble_stem(role: str, destination: Path) -> None:
                stem_paths = sorted(separated_dir.glob(f"chunk-*-{role}.flac"))
                if len(stem_paths) != len(chunks):
                    raise AudioSeparationError(
                        f"A separação gerou {len(stem_paths)} faixa(s) {role} para {len(chunks)} trecho(s)."
                    )
                for stem in stem_paths:
                    if not stem.is_file() or stem.stat().st_size < 4096:
                        raise AudioSeparationError(f"O modelo gerou uma faixa {role} vazia ou incompleta.")
                concat_file = separated_dir / f"{role}-list.txt"
                concat_file.write_text("".join(f"file '{item.name}'\n" for item in stem_paths), encoding="utf-8")
                assembled = work_dir / f"{role}.flac"
                concat_args = [
                    str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "concat", "-safe", "0", "-i", concat_file.name, "-c:a", "flac", str(assembled),
                ]
                try:
                    concat = subprocess.run(
                        concat_args,
                        cwd=separated_dir,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=_env_timeout("NOVELFINDER_AUDIO_SEPARATOR_FFMPEG_TIMEOUT_SECONDS", 3600.0),
                    )
                except subprocess.TimeoutExpired:
                    raise AudioSeparationError(f"A uni?o das faixas {role} excedeu o limite de tempo.") from None
                if concat.returncode:
                    raise AudioSeparationError(f"Não foi possível unir as faixas {role}: {concat.stderr[-900:]}")
                if not _valid_audio(assembled, duration):
                    final_info = probe(assembled)
                    raise AudioSeparationError(
                        f"A faixa {role} final não passou na validação de duração e áudio "
                        f"(detectado={final_info.get('duration')}, esperado={duration:.3f}s, "
                        f"audio={final_info.get('has_audio')})."
                    )
                os.replace(assembled, destination)

            if not instrumental_valid:
                assemble_stem("instrumental", cached)
            if include_vocals and not vocals_valid:
                assemble_stem("vocals", cached_vocals)
        if progress:
            progress("Faixa instrumental validada e pronta para a mixagem", 0.82)
        return cached, {
            "model": model_filename,
            "cache_hit": instrumental_valid,
            "vocal_cache_hit": bool(vocals_valid),
            "vocal_stem_path": str(cached_vocals) if include_vocals else "",
            "duration_seconds": duration,
            "chunks": len(chunks),
            "chunk_seconds": CHUNK_SECONDS,
        }
