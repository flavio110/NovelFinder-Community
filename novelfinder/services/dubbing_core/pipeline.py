from __future__ import annotations
import copy, hashlib, json, math, os, shutil, tempfile, time, wave, uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from threading import Event, Lock, get_ident
from typing import Any, Callable, Iterable

# Upper bound for transient PCM cached by the mixer. The mixer only keeps the
# clip being placed plus the pending window, so this also documents the budget
# for callers that pre-render clips.
_MIX_CLIP_CACHE_MAX_BYTES = 64 * 1024 * 1024
from .models import Segment, PipelineConfig, PipelineResult
from . import ffmpeg
from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services import safe_io

_MKDIR_CACHE: set[str] = set()

Progress = Callable[[str, float], None]
Transcriber = Callable[[Path], Iterable[Segment]]
Translator = Callable[[list[Segment], str], list[Segment]]
Synthesizer = Callable[[Segment, Path], Path]

def _assess_speech_with_volume_recovery(path: Path) -> dict[str, Any]:
    """Compress only a volume-spread rejection and rerun the same acoustic gate."""
    from novelfinder.services.tts_acoustic_quality import assess_speech_wav

    report = assess_speech_wav(path)
    if report.get("ok") or report.get("reason_codes") != ["speech_volume_irregular"]:
        return report

    compressed = path.with_name(path.name + f".{uuid.uuid4().hex}.compress.wav")
    try:
        ffmpeg.run(
            [
                "ffmpeg", "-y", "-i", str(path), "-filter:a",
                "acompressor=threshold=-18dB:ratio=2:attack=10:release=150,"
                "alimiter=limit=0.95:level=false",
                "-f", "wav", str(compressed),
            ],
            timeout=30.0,
        )
        if not compressed.is_file() or compressed.stat().st_size <= 44:
            return report
        recovered = assess_speech_wav(compressed)
        if not recovered.get("ok"):
            return recovered
        os.replace(compressed, path)
        return recovered
    except Exception:
        return report
    finally:
        compressed.unlink(missing_ok=True)


class CancellationToken:
    def __init__(self) -> None: self._event = Event()
    def cancel(self) -> None: self._event.set()
    def raise_if_cancelled(self) -> None:
        if self._event.is_set(): raise RuntimeError("dubbing cancelled")

def load_checkpoint(path: Path) -> dict:
    """Read persisted state defensively; malformed state is never complete."""
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {"status": "invalid", "segments": []}
    if not isinstance(value, dict) or not isinstance(value.get("segments"), list):
        return {"status": "invalid", "segments": []}
    return value

def resumable_segments(path: Path) -> list[Segment]:
    """Return only checkpoint units whose persisted WAV is still valid."""
    state = load_checkpoint(path); output: list[Segment] = []
    for row in state.get("segments", []):
        if not isinstance(row, dict) or str(row.get("status")) not in {"translated", "pending", "complete"}:
            continue
        try:
            segment = Segment(
                int(row["id"]), float(row["start"]), float(row["end"]), str(row["text"]),
                str(row.get("translated_text") or ""), row.get("speaker"), row.get("audio_path"),
                str(row.get("status") or "pending"), row.get("window_end"), row.get("speaker_id"),
                row.get("voice_id"),
            )
        except (KeyError, TypeError, ValueError):
            continue
        if segment.audio_path and DubbingPipeline._cache_fits_segment(Path(segment.audio_path), segment):
            output.append(segment)
    return output

def _limit_pcm16_chunk(
    source_chunk,
    initial_gain: float,
    master_ceiling: float,
    limiter_block_samples: int,
    limiter_release_step: float,
):
    """Apply the sequential 10 ms limiter while vectorizing sample operations.

    Gain attacks instantly to the block peak and releases by
    ``limiter_release_step`` per block, exactly as the mixer's inline
    limiter did. Returns ``(limited int16 samples, final gain, minimum
    gain in this chunk, limited block count)`` so the caller can carry
    the gain across chunks (including silence gaps) and aggregate stats.
    """
    import numpy as np

    sample_count = int(source_chunk.size)
    if sample_count <= 0:
        return np.empty(0, dtype=np.int16), float(initial_gain), 1.0, 0

    block_size = max(1, int(limiter_block_samples))
    block_starts = np.arange(0, sample_count, block_size, dtype=np.intp)
    block_peaks = np.maximum.reduceat(np.abs(source_chunk), block_starts)
    block_gains = np.empty(block_peaks.size, dtype=np.float32)

    limiter_gain = float(initial_gain)
    limiter_gain_min = 1.0
    limiter_blocks = 0
    for index, peak_value in enumerate(block_peaks):
        peak = float(peak_value)
        required_gain = min(1.0, master_ceiling / max(peak, 1.0))
        if required_gain < limiter_gain:
            limiter_gain = required_gain
        else:
            limiter_gain = min(required_gain, limiter_gain + limiter_release_step)
        limiter_gain_min = min(limiter_gain_min, limiter_gain)
        limiter_blocks += int(limiter_gain < 0.9999)
        block_gains[index] = limiter_gain

    sample_gains = np.repeat(block_gains, block_size)[:sample_count]
    limited = np.clip(source_chunk * sample_gains, -32768, 32767).astype(np.int16)
    return limited, limiter_gain, limiter_gain_min, limiter_blocks


class DubbingPipeline:
    def __init__(self, *, transcribe: Transcriber, translate: Translator, synthesize: Synthesizer, config: PipelineConfig | None = None, progress: Progress | None = None, cancel: CancellationToken | None = None, cache_key: Callable[[Segment], str] | None = None, pre_mix_gate: Callable[[list[Segment]], dict[str, Any] | None] | None = None, pause_requested: Callable[[], str | None] | None = None, pause_check: Callable[[], Any] | None = None, timing_repair_report: Callable[[list[Segment]], dict[str, Any]] | None = None, timing_repair_attempted: Callable[[Segment], bool] | None = None, cache_audio_fitter: Callable[[Path, Path, Segment, float | None, bool], dict[str, Any] | None] | None = None, repair_synthesize: Callable[[Segment, Path, float, bool], Path] | None = None, invalidate_partial_synthesis: Callable[[Segment, str], None] | None = None):
        self.transcribe, self.translate, self.synthesize = transcribe, translate, synthesize
        self.config, self.progress, self.cancel = config or PipelineConfig(), progress, cancel or CancellationToken()
        # The default key only covers the line itself; a caller whose audio
        # also depends on voice, rate or timing fit passes a key that does.
        self.cache_key = cache_key
        self.pre_mix_gate = pre_mix_gate
        self.pause_requested = pause_requested
        if self.pause_requested is None and pause_check is not None:
            def _pause_from_check() -> str | None:
                value = pause_check()
                if isinstance(value, str):
                    return value or None
                return "pause_requested" if value else None
            self.pause_requested = _pause_from_check
        self.timing_repair_report = timing_repair_report
        self.timing_repair_attempted = timing_repair_attempted
        self.cache_audio_fitter = cache_audio_fitter
        self.repair_synthesize = repair_synthesize
        self.invalidate_partial_synthesis = invalidate_partial_synthesis
        self._checkpoint_video: Path | None = None
        self._tts_failures: list[dict[str, Any]] = []
        self._alternates_lock = Lock()
        self._alternates_index: dict[str, list[str]] | None = None
        self._cache_repair_lock = Lock()
        self._progressive_rebuild_required = False
        self._progress_lock = Lock()
        self._technical_decisions: list[dict[str, Any]] = []
        self._acoustic_attempts: list[dict[str, Any]] = []
        self._acoustic_lock = Lock()
        self._checkpoint_identity = ""

    def _acoustic_alternates(self, cache_path: Path) -> list[Path]:
        """Alternativas acusticas validas de uma linha, da mais nova para a mais antiga (ate 32)."""
        suffix = cache_path.suffix
        with self._alternates_lock:
            if self._alternates_index is None:
                index: dict[str, list[str]] = {}
                try:
                    with os.scandir(cache_path.parent) as entries:
                        for entry in entries:
                            stem, marker, _rest = entry.name.partition(".acoustic-")
                            if marker and entry.name.endswith(suffix):
                                index.setdefault(stem, []).append(entry.name)
                except OSError:
                    index = {}
                self._alternates_index = index
            names = list(self._alternates_index.get(cache_path.stem, ()))
        alternates = [
            p for p in (cache_path.parent / name for name in names)
            if p.is_file() and not p.is_symlink()
        ]
        alternates.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
        return alternates[:32]

    def _note_alternate(self, published: Path) -> None:
        """Registra no indice uma alternativa recem-publicada por este pipeline."""
        stem, marker, _rest = published.name.partition(".acoustic-")
        if not marker:
            return
        with self._alternates_lock:
            if self._alternates_index is not None:
                names = self._alternates_index.setdefault(stem, [])
                if published.name not in names:
                    names.append(published.name)

    def _fit_overrun_cache(
        self, source: Path, segment: Segment, *, window_seconds: float | None = None,
        require_within_window: bool = False,
    ) -> Path | None:
        """Keep the original cache and publish a bounded timing-fit alternate."""
        if self.cache_audio_fitter is None or not self.config.acoustic_quality_gate:
            return None
        cache_path = self._cache_path(segment)
        if source.is_symlink():
            return None
        allowed_sources = {cache_path, self._window_repair_cache_path(cache_path)}
        try:
            allowed_sources.update(self._acoustic_alternates(cache_path))
        except OSError:
            pass
        if source not in allowed_sources:
            return None
        try:
            for alternate in self._acoustic_alternates(cache_path):
                if alternate.is_symlink() or not self._cache_fits_segment(
                    alternate,
                    segment,
                    window_seconds=window_seconds,
                    require_within_window=require_within_window,
                ):
                    continue
                from novelfinder.services.tts_acoustic_quality import assess_speech_wav

                if assess_speech_wav(alternate).get("ok"):
                    return alternate
        except OSError:
            pass
        repair_path = self._window_repair_cache_path(cache_path)
        with self._cache_repair_lock:
            # Fitted outputs use unique names; keep any older repair artifact intact.
            published = cache_path.with_name(
                f"{cache_path.stem}.acoustic-timing-fit-{uuid.uuid4().hex}{cache_path.suffix}"
            )
            temporary = published.with_name(published.name + f".{os.getpid()}.{get_ident()}.tmp")
            try:
                report = self.cache_audio_fitter(
                    source, temporary, segment, window_seconds, require_within_window,
                )
                if not isinstance(report, dict) or report.get("status") != "accepted":
                    return None
                if not temporary.is_file() or not self._cache_fits_segment(
                    temporary,
                    segment,
                    window_seconds=window_seconds,
                    require_within_window=require_within_window,
                ):
                    return None
                from novelfinder.services.tts_acoustic_quality import assess_speech_wav

                if not assess_speech_wav(temporary).get("ok"):
                    return None
                os.replace(temporary, published)
                self._note_alternate(published)
                return published
            except Exception:
                return None
            finally:
                temporary.unlink(missing_ok=True)

    @staticmethod
    def _history_identity(
        video: Path, segments: list[Segment], language: str, policy_identity: str = "",
    ) -> str:
        """Bind audit history to source, immutable utterances and optional policy."""
        source = Path(video).resolve()
        try:
            stat = source.stat()
            source_info = [str(source), stat.st_size, stat.st_mtime_ns]
        except OSError:
            source_info = [str(source), None, None]
        units = [
            [s.id, s.start, s.end, s.window_end, s.text, s.translated_text,
             s.speaker, s.speaker_id, s.voice_id]
            for s in segments
        ]
        material = json.dumps([source_info, str(language), str(policy_identity), units],
                              ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _prepare_checkpoint_history(self, video: Path, segments: list[Segment]) -> None:
        """Restore same-input decisions; archive unmatched prior evidence."""
        self._checkpoint_video = Path(video)
        identity = self._history_identity(
            video, segments, self.config.language, self.config.history_policy_identity,
        )
        self._checkpoint_identity = identity
        self._technical_decisions = []
        with self._acoustic_lock:
            self._acoustic_attempts = []
        if not self.config.checkpoint_path:
            return
        path = Path(self.config.checkpoint_path)
        if not path.is_file():
            return
        old = load_checkpoint(path)
        prior_acoustic = old.get("acoustic_attempts") or []
        prior_technical = old.get("technical_decisions") or []
        if old.get("history_identity") != identity:
            # An old review/translation must never become evidence for new text.
            # The old checkpoint is snapshotted before replacing its active path.
            if prior_acoustic or prior_technical:
                prior_id = str(old.get("history_identity") or "")
                if len(prior_id) != 64:
                    prior_id = safe_io.file_sha256(path)
                archived = path.with_name(path.name + ".history-" + prior_id[:16] + ".json")
                if not archived.exists():
                    atomic_write_json(archived, old, indent=2, attempts=8, delay_seconds=0.12)
            return
        if isinstance(prior_acoustic, list):
            seen = set()
            retained = []
            for i, event in enumerate(prior_acoustic):
                if not isinstance(event, dict):
                    continue
                value = dict(event)
                value.setdefault("event_id", "legacy-" + hashlib.sha256(
                    (str(i) + json.dumps(value, sort_keys=True, default=str)).encode("utf-8")
                ).hexdigest()[:24])
                event_id = str(value["event_id"])
                if event_id in seen:
                    continue
                seen.add(event_id)
                retained.append(value)
            with self._acoustic_lock:
                self._acoustic_attempts = retained
        if isinstance(prior_technical, list):
            self._technical_decisions = [
                dict(row) for row in prior_technical if isinstance(row, dict)
            ]

    def _emit(self, stage: str, value: float) -> None:
        if self.progress:
            with self._progress_lock: self.progress(stage, max(0.0, min(1.0, value)))

    def emit_detail(self, stage: str) -> None:
        """Update the visible activity while preserving the measured progress."""
        if self.progress:
            with self._progress_lock:
                self.progress(stage, self._last_progress_value)

    def _requested_pause(self) -> str:
        if self.pause_requested is None:
            return ""
        try:
            return str(self.pause_requested() or "").strip()
        except Exception as exc:
            return f"pause_control_unavailable:{type(exc).__name__}"

    def _raise_paused(self, segments: list[Segment], reason: str) -> None:
        self._write_checkpoint(segments, "paused")
        from novelfinder.services.dubbing_pause_control import DubbingPaused
        raise DubbingPaused(str(reason or "pause_requested"))

    def _cache_path(self, segment: Segment) -> Path:
        material = self.cache_key(segment) if self.cache_key else f"{segment.id}|{segment.start:.3f}|{segment.end:.3f}|{segment.translated_text}"
        key = hashlib.sha256(material.encode("utf-8")).hexdigest()
        return self.config.cache_dir / f"{key}.wav"

    @staticmethod
    def _window_repair_cache_path(cache_path: Path) -> Path:
        return cache_path.with_name(f"{cache_path.stem}.window-fit-v1{cache_path.suffix}")

    @staticmethod
    def _cache_fits_segment(
        path: Path,
        segment: Segment,
        *,
        window_seconds: float | None = None,
        require_within_window: bool = False,
    ) -> bool:
        try:
            from novelfinder.services.dubbing_timing import (
                MAX_SINGLE_OVERRUN_RATIO, TIMING_GATE_TOLERANCE_SECONDS,
            )

            if path.stat().st_size <= 44:
                return False
            with wave.open(str(path), "rb") as audio:
                frames = audio.getnframes()
                sample_rate = audio.getframerate()
                if frames <= 0 or sample_rate <= 0 or audio.getnchannels() <= 0:
                    return False
                duration = frames / float(sample_rate)
            end = float(segment.window_end if segment.window_end is not None else segment.end)
            window = max(
                0.25,
                float(window_seconds)
                if window_seconds is not None
                else end - float(segment.start) - 0.04,
            )
            if not 0.04 <= duration:
                return False
            if require_within_window:
                # A unit already rejected by the placement gate must fit the
                # exact reserved slot.  Its nominal cache slot is not evidence
                # that it can be reused at the planned position.
                return duration <= window + TIMING_GATE_TOLERANCE_SECONDS
            # Ordinary cache reuse follows the final gate's per-line limit.
            # The aggregate gate remains authoritative for the complete mix.
            return (
                duration <= window + TIMING_GATE_TOLERANCE_SECONDS
                or duration / window <= MAX_SINGLE_OVERRUN_RATIO
            )
        except (OSError, wave.Error, EOFError, ZeroDivisionError):
            return False

    def reusable_cache_path(
        self,
        segment: Segment,
        *,
        window_seconds: float | None = None,
        require_within_window: bool = False,
    ) -> Path | None:
        """Return only a readable cached WAV that fits this line's time window."""
        if not self.config.reuse_cache:
            return None
        cache_path = self._cache_path(segment)
        repair_path = self._window_repair_cache_path(cache_path)
        candidates = [cache_path, repair_path]
        if self.config.acoustic_quality_gate:
            # An earlier crash can occur just after an acoustically valid
            # alternate cache is atomically published. Discover that file on
            # the next run rather than synthesizing an already completed line.
            try:
                alternates = self._acoustic_alternates(cache_path)
                timing_fits = [
                    path for path in alternates
                    if ".acoustic-timing-fit-" in path.name
                ]
                candidates = [*timing_fits, *candidates, *[
                    path for path in alternates if path not in timing_fits
                ]]
            except OSError:
                pass
        for candidate in candidates:
            # Only an existing cache artifact can be fitted.  Trying the
            # missing repair/alternate names wastes a bounded FFmpeg attempt
            # for every rejected line.
            if candidate.is_symlink() or not candidate.is_file():
                continue
            if not self._cache_fits_segment(
                candidate,
                segment,
                window_seconds=window_seconds,
                require_within_window=require_within_window,
            ):
                fitted = self._fit_overrun_cache(
                    candidate,
                    segment,
                    window_seconds=window_seconds,
                    require_within_window=require_within_window,
                )
                if fitted is None:
                    continue
                candidate = fitted
            if self.config.acoustic_quality_gate:
                from novelfinder.services.tts_acoustic_quality import assess_speech_wav
                if not assess_speech_wav(candidate)["ok"]:
                    continue
            return candidate
        return None

    def _write_checkpoint(
        self, segments: list[Segment], status: str,
        *, timing_failure_report: dict[str, Any] | None = None,
    ) -> None:
        path = self.config.checkpoint_path
        if not path: return
        path = Path(path)
        _cp_pd = str(path.parent)
        if _cp_pd not in _MKDIR_CACHE:
            path.parent.mkdir(parents=True, exist_ok=True)
            _MKDIR_CACHE.add(_cp_pd)
        # Clean only legacy temp files old enough that no live checkpoint
        # writer should still own them. New safe_io temps have a different
        # hidden-file naming scheme and clean themselves on failure.
        cutoff = time.time() - 600.0
        for legacy_tmp in path.parent.glob(path.name + ".*.tmp"):
            try:
                if legacy_tmp.stat().st_mtime < cutoff:
                    legacy_tmp.unlink(missing_ok=True)
            except OSError:
                pass
        with self._acoustic_lock:
            acoustic_history = list(self._acoustic_attempts)
        snapshot = [copy.copy(segment) for segment in segments] if self.timing_repair_report else segments
        repair_report = self.timing_repair_report(snapshot) if self.timing_repair_report else None
        if (repair_report and self._checkpoint_video is not None
                and any(row.get("audio_sha256") for row in repair_report.get("attempts", []))):
            self._checkpoint_identity = self._history_identity(
                self._checkpoint_video, snapshot, self.config.language,
                self.config.history_policy_identity,
            )
        payload = {"status": status, "updated_at": time.time(), "segments": [s.to_dict() for s in snapshot],
                   "history_identity": self._checkpoint_identity,
                   "acoustic_attempts": acoustic_history, "technical_decisions": list(self._technical_decisions),
                   "tts_failures": copy.deepcopy(self._tts_failures)}
        if repair_report is not None:
            payload["measured_timing_repairs"] = repair_report
        if isinstance(timing_failure_report, dict):
            payload["timing_failure_report"] = copy.deepcopy(timing_failure_report)
        atomic_write_json(path, payload, indent=2, attempts=8, delay_seconds=0.12)

    def run(self, *, video: Path, output: Path, segments: list[Segment] | None = None,
            audio_output: Path | None = None) -> PipelineResult:
        started = time.perf_counter(); timings: dict[str, float] = {}; self.config.cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="novelfinder-dub-") as temp:
            if segments is None:
                mark=time.perf_counter(); source_audio = ffmpeg.extract_audio(video, Path(temp) / "source.wav", self.config.sample_rate); timings["extract"] = time.perf_counter()-mark
                self._emit("transcription", .1); self.cancel.raise_if_cancelled()
                mark=time.perf_counter(); segments = list(self.transcribe(source_audio)); self._validate(segments); timings["transcribe"] = time.perf_counter()-mark
                # Preserve any prior quality history until translated-input
                # identity has been checked; stale records are archived afterward.
                prior = load_checkpoint(self.config.checkpoint_path) if self.config.checkpoint_path else {}
                if not (prior.get("acoustic_attempts") or prior.get("technical_decisions")):
                    self._write_checkpoint(segments, "transcribed")
                self._emit("translation", .25); self.cancel.raise_if_cancelled()
                mark=time.perf_counter(); segments = self.translate(segments, self.config.language); self._validate(segments); timings["translate"] = time.perf_counter()-mark
            else:
                # The UI already persisted and audited these translations.  Never redo
                # ASR/translation or mutate its objects on this execution path.
                segments = [
                    Segment(s.id, s.start, s.end, s.text, s.translated_text, s.speaker,
                            s.audio_path, s.status, s.window_end, s.speaker_id, s.voice_id)
                    for s in segments
                ]
                self._validate(segments)
                timings.update({"extract": 0.0, "transcribe": 0.0, "translate": 0.0})
            self._prepare_checkpoint_history(Path(video), segments)
            self._write_checkpoint(segments, "translated")
            pause_reason = self._requested_pause()
            if pause_reason:
                self._raise_paused(segments, pause_reason)
            self._emit("tts", .35); reused = 0; generated = 0
            counters_lock = Lock()
            def one(seg: Segment, *, repair_window_seconds: float | None = None,
                    require_within_window: bool = False) -> Segment:
                nonlocal reused, generated
                self.cancel.raise_if_cancelled(); cached = self._cache_path(seg)
                reusable = self.reusable_cache_path(
                    seg, window_seconds=repair_window_seconds,
                    require_within_window=(
                        repair_window_seconds is not None and require_within_window
                    ),
                )
                if reusable is not None and (
                    repair_window_seconds is None
                    or str(reusable) != str(seg.audio_path or "")
                ):
                    seg.audio_path = str(reusable)
                    with counters_lock: reused += 1
                    return seg
                # Never replace an existing cache entry that failed duration or
                # WAV validation. Keep its evidence and write a separate repair.
                target_cache = cached
                repair_cache = self._window_repair_cache_path(cached)
                if self.config.reuse_cache and (cached.exists() or repair_cache.exists()):
                    target_cache = repair_cache
                # A cache key can legitimately collide for repeated dialogue.  The
                # published path is shared, but each worker needs its own staging file.
                temporary = target_cache.with_name(target_cache.name + f".{os.getpid()}.{get_ident()}.tmp")
                try:
                    if temporary.exists(): temporary.unlink()
                    if repair_window_seconds is not None and self.repair_synthesize is not None:
                        result = Path(self.repair_synthesize(
                            seg, temporary, repair_window_seconds, require_within_window,
                        ))
                    else:
                        result = Path(self.synthesize(seg, temporary))
                    if result != temporary: shutil.copyfile(result, temporary)
                    try:
                        _dc_tmp_sz = temporary.stat().st_size
                    except OSError:
                        _dc_tmp_sz = 0
                    if _dc_tmp_sz <= 44:
                        raise RuntimeError(f"TTS não produziu áudio válido para {seg.id}")
                    try:
                        from novelfinder.services.audio_loudness import level_wav_pcm16
                        level_wav_pcm16(temporary, role="speech")
                    except Exception:
                        pass
                    # The synthesizer may select a reserve voice after the cache
                    # lookup. Reject zero-duration, corrupt or oversized audio
                    # before publishing it under a reusable cache identity.
                    try:
                        with wave.open(str(temporary), "rb") as speech:
                            valid_audio = speech.getnframes() > 0 and speech.getframerate() > 0
                    except (OSError, wave.Error, EOFError):
                        valid_audio = False
                    if not valid_audio:
                        raise RuntimeError(f"TTS_INVALID_AUDIO:{seg.id}")
                    if self.config.acoustic_quality_gate:
                        report = _assess_speech_with_volume_recovery(temporary)
                        if not report["ok"]:
                            reason = f"TTS_ACOUSTIC_REJECTED:{seg.id}:" + ",".join(report["reason_codes"])
                            if self.invalidate_partial_synthesis is not None:
                                try:
                                    self.invalidate_partial_synthesis(seg, reason)
                                except Exception as exc:
                                    raise RuntimeError(
                                        f"TTS_CHUNK_CACHE_QUARANTINE_FAILED:{seg.id}:{type(exc).__name__}"
                                    ) from exc
                            raise RuntimeError(reason)
                    if repair_window_seconds is not None and not self._cache_fits_segment(
                        temporary, seg, window_seconds=repair_window_seconds,
                        require_within_window=require_within_window,
                    ):
                        raise RuntimeError(f"TTS_EFFECTIVE_TIMING_REJECTED:{seg.id}")
                    # Publish only the validated WAV under the voice actually used.
                    final_cache = self._cache_path(seg)
                    final_repair = self._window_repair_cache_path(final_cache)
                    target_cache = final_cache
                    if self.config.reuse_cache and (final_cache.exists() or final_repair.exists()):
                        target_cache = final_repair
                    if target_cache.exists() and self.config.acoustic_quality_gate:
                        # Keep a rejected earlier cache as evidence; never overwrite it.
                        target_cache = final_cache.with_name(
                            final_cache.stem + ".acoustic-" + uuid.uuid4().hex + final_cache.suffix
                        )
                    os.replace(temporary, target_cache)
                    self._note_alternate(target_cache)
                finally:
                    temporary.unlink(missing_ok=True)
                with counters_lock: generated += 1
                seg.audio_path = str(target_cache); return seg
            mark=time.perf_counter()
            progressive = None
            if self.config.progressive_chunk_seconds:
                from .progressive import ProgressiveMixer
                progressive = ProgressiveMixer(segments, Path(temp) / 'blocks', self.config.sample_rate,
                                               self.config.progressive_chunk_seconds)
            # Progressive mixing runs on its own thread so TTS workers are
            # refilled before (never after) the mixer waits for a chunk.
            import queue as _queue
            from threading import Thread as _Thread
            _mixer_queue: Any = _queue.Queue()
            _mixer_state = {"failed": False}
            def _mixer_worker():
                while True:
                    item = _mixer_queue.get()
                    try:
                        if item is None:
                            return
                        if progressive is not None and not _mixer_state["failed"]:
                            progressive.completed(item)
                    except Exception:
                        _mixer_state["failed"] = True
                        timings["progressive_fallback"] = 1
                    finally:
                        _mixer_queue.task_done()
            _mixer_thread = None
            if progressive is not None:
                _mixer_thread = _Thread(target=_mixer_worker, name="nf-progressive-mixer", daemon=True)
                _mixer_thread.start()
            tts_failures: list[tuple[int, Exception]] = []
            with ThreadPoolExecutor(max_workers=max(1, int(self.config.max_workers))) as pool:
                future_indices: dict[Any, int] = {}
                next_index = 0
                completed_count = 0
                worker_count = max(1, int(self.config.max_workers))
                queue_bound = max(1, min(len(segments), worker_count * 2))
                def _submit_next():
                    nonlocal next_index
                    future_indices[pool.submit(self._retry, one, segments[next_index])] = next_index
                    next_index += 1
                while next_index < queue_bound:
                    _submit_next()
                last_checkpoint = time.monotonic()
                checkpoint_every = max(8, min(32, max(1, len(segments) // 50)))
                pause_reason = ""
                while future_indices:
                    done, _pending = wait(
                        tuple(future_indices), timeout=0.5, return_when=FIRST_COMPLETED,
                    )
                    if not done:
                        if not pause_reason:
                            pause_reason = self._requested_pause()
                        if pause_reason:
                            for pending in tuple(future_indices):
                                pending.cancel()
                        continue
                    batch_success: list[int] = []
                    for future in done:
                        index = future_indices.pop(future)
                        if future.cancelled():
                            continue
                        try:
                            future.result()
                        except Exception as exc:
                            if str(exc) == "dubbing cancelled" or self.cancel._event.is_set():
                                for pending in tuple(future_indices):
                                    pending.cancel()
                                try:
                                    self._write_checkpoint(segments, "tts_failed")
                                except OSError:
                                    pass
                                raise RuntimeError("dubbing cancelled") from exc
                            # Keep every other unit: collect the failure,
                            # checkpoint at the end, never promote output.
                            tts_failures.append((index, exc))
                            self._tts_failures.append({
                                "segment_id": segments[index].id,
                                "error": f"{type(exc).__name__}: {exc}"[:500],
                            })
                            continue
                        completed_count += 1
                        batch_success.append(index)
                    if not pause_reason:
                        pause_reason = self._requested_pause()
                    if pause_reason:
                        for pending in tuple(future_indices):
                            pending.cancel()
                    else:
                        # Cancellation observed before refill submits no
                        # new work.
                        if self.cancel._event.is_set():
                            for pending in tuple(future_indices):
                                pending.cancel()
                            raise RuntimeError("dubbing cancelled")
                        while next_index < len(segments) and len(future_indices) < queue_bound:
                            _submit_next()
                    now = time.monotonic()
                    if batch_success and (
                        completed_count == len(segments)
                        or completed_count % checkpoint_every == 0
                        or now - last_checkpoint >= 2.0
                    ):
                        self._write_checkpoint(segments, "tts")
                        last_checkpoint = now
                    for index in batch_success:
                        if progressive is not None and not _mixer_state["failed"]:
                            _mixer_queue.put(index)
                    if batch_success or tts_failures:
                        self._emit(
                            f"tts: {completed_count}/{len(segments)} prontas",
                            .35 + .35 * completed_count / max(1, len(segments)),
                        )
                    if pause_reason and not future_indices:
                        self._raise_paused(segments, pause_reason)
            if _mixer_thread is not None:
                _mixer_queue.put(None)
                _mixer_thread.join(timeout=30)
            if _mixer_state["failed"]:
                progressive = None
                timings["progressive_fallback"] = 1
            if tts_failures:
                try:
                    self._write_checkpoint(segments, "tts_failed")
                except OSError:
                    pass
                raise RuntimeError(
                    f"DUBBING_PARTIAL_CHUNKS_FAILED:{len(tts_failures)}/{len(segments)}"
                )
            timings["tts"] = time.perf_counter()-mark
            pause_reason = self._requested_pause()
            if pause_reason:
                self._raise_paused(segments, pause_reason)
            self.cancel.raise_if_cancelled()
            self._progressive_rebuild_required = False
            try:
                timing_quality = self._validate_and_repair_timing(
                    segments, one,
                    repair_synthesize_one=lambda segment, window, require_within_window=False: one(
                        segment, repair_window_seconds=window,
                        require_within_window=require_within_window,
                    ),
                )
            except Exception as exc:
                # The durable job is terminal after a rejected timing gate:
                # preserve its structured evidence in the checkpoint.
                try:
                    self._write_checkpoint(
                        segments, "tts",
                        timing_failure_report=getattr(exc, "timing_failure_report", None),
                    )
                except OSError:
                    pass
                raise
            if progressive and self._progressive_rebuild_required:
                from .progressive import ProgressiveMixer
                progressive = ProgressiveMixer(
                    segments, Path(temp) / "blocks-timing-validated",
                    self.config.sample_rate, self.config.progressive_chunk_seconds,
                )
                for index in range(len(segments)):
                    progressive.completed(index)
            self._emit("timeline", .75)
            mark=time.perf_counter()
            timeline = Path(audio_output) if audio_output else Path(temp) / "dubbed.wav"
            placements = timing_quality.get("placements") if isinstance(timing_quality, dict) else None
            if progressive:
                try:
                    mix_stats = progressive.finish(timeline, placements=placements)
                except Exception:
                    timings["progressive_fallback"] = 1
                    progressive = None
                    mix_stats = self._mix(segments, timeline, self.config.sample_rate, placements=placements)
            else:
                mix_stats = self._mix(segments, timeline, self.config.sample_rate, placements=placements)
            timeline, quality = self._validate_and_repair_mix(
                timeline, mix_stats["regions"], self.config.sample_rate,
            )
            mix_stats["audio_mix_quality"] = quality
            if timing_quality is not None:
                mix_stats["timing_quality_gate"] = timing_quality
            if self._technical_decisions:
                mix_stats["technical_decisions"] = list(self._technical_decisions)
            with self._acoustic_lock:
                if self._acoustic_attempts:
                    mix_stats["acoustic_attempts"] = list(self._acoustic_attempts)
            timings["timeline"] = time.perf_counter()-mark
            self._write_checkpoint(segments, "timeline")
            pause_reason = self._requested_pause()
            if pause_reason:
                self._raise_paused(segments, pause_reason)
            self._emit("mux", .9); mark=time.perf_counter()
            mux_decision = self._render_verified(
                video, timeline, output, self.config.original_audio_volume,
                duck_regions=mix_stats["regions"] if self.config.duck_original else None,
                voice_filter=self.config.voice_filter, master_filter=self.config.master_filter,
                vocal_removed_background_audio=self.config.vocal_removed_background_audio,
                background_audio_volume=self.config.background_audio_volume,
                timeout=self.config.mux_timeout,
            )
            mix_stats["render_decision"] = mux_decision
            mix_stats["audio_separation"] = {
                "mode": "vocal_removed_background_stem" if self.config.vocal_removed_background_audio else "not_performed_original_mix",
                "original_voice_removed": bool(self.config.vocal_removed_background_audio),
                "background_stem": str(self.config.vocal_removed_background_audio or ""),
                **self.config.audio_separation_metadata,
            }
            timings["mux"] = time.perf_counter()-mark
        self._emit("complete", 1.0)
        self._write_checkpoint(segments, "complete")
        return PipelineResult(output, segments, timeline if audio_output else None, reused, generated, time.perf_counter()-started, ["extract", "transcribe", "translate", "tts", "timeline", "mux"], timings, mix_stats)

    def _validate_and_repair_mix(self, timeline: Path, regions: list[tuple[float, float]],
                                 sample_rate: int) -> tuple[Path, dict[str, Any]]:
        """Accept only a checked mix; apply at most one non-destructive gain fix."""
        from novelfinder.services.audio_mix_validation import (
            assess_mix_wav, bounded_mix_gain_db, write_gain_corrected_wav,
        )
        from novelfinder.services.autonomous_accept_reject import decision_for
        report = assess_mix_wav(timeline, speech_regions=regions, sample_rate=sample_rate)
        self._technical_decisions.append(decision_for(
            "audio_mix", passed=report["ok"], reason=",".join(report["reason_codes"]),
            attempt=1, max_attempts=2,
        ))
        if report["ok"]:
            return timeline, report
        gain = bounded_mix_gain_db(report)
        if gain is None:
            raise RuntimeError("AUDIO_MIX_QUALITY_REJECTED:" + ",".join(report["reason_codes"]))
        corrected = timeline.with_name(timeline.stem + ".verified-gain" + timeline.suffix)
        try:
            write_gain_corrected_wav(timeline, corrected, gain)
            checked = assess_mix_wav(corrected, speech_regions=regions, sample_rate=sample_rate)
            self._technical_decisions.append(decision_for(
                "audio_mix", passed=checked["ok"],
                reason=",".join(checked["reason_codes"]), attempt=2, max_attempts=2,
            ))
            if not checked["ok"]:
                raise RuntimeError("AUDIO_MIX_REPAIR_REJECTED:" + ",".join(checked["reason_codes"]))
            checked["repair_gain_db"] = gain
            return corrected, checked
        except BaseException:
            corrected.unlink(missing_ok=True)
            raise

    def _validate_and_repair_timing(
        self,
        segments: list[Segment],
        synthesize_one: Callable[[Segment], Segment],
        *,
        repair_synthesize_one: Callable[[Segment, float, bool], Segment] | None = None,
    ) -> dict[str, Any] | None:
        """Repair only invalid TTS units once, never bypassing the timing gate."""
        if self.pre_mix_gate is None:
            return None
        from novelfinder.services.autonomous_accept_reject import decision_for
        try:
            report = self.pre_mix_gate(segments)
            self._technical_decisions.append(decision_for("tts", passed=True))
            return report
        except RuntimeError as exc:
            if "DUBBING_TIMING_QUALITY_GATE" not in str(exc):
                raise
            self._technical_decisions.append(decision_for(
                "tts", passed=False, reason=str(exc), attempt=1, max_attempts=2,
            ))
            if self.config.progressive_chunk_seconds:
                # Progressive blocks already consumed these chunks; repairing
                # would mutate audio the timeline has already placed.
                raise
            # If this changes a segment after progressive blocks were prepared,
            # run() rebuilds all blocks from the validated paths before mixing.
            from novelfinder.services.dubbing_timing import (
                MAX_SINGLE_OVERRUN_RATIO, TIMING_GATE_TOLERANCE_SECONDS, wav_duration,
            )
            # Prefer the gate's own verdict (window at the planned position);
            # without a report, keep the nominal window.
            failure = getattr(exc, "timing_failure_report", None)
            rows = failure.get("over_window_units") if isinstance(failure, dict) else None
            over_ids: set[int] | None = None
            if isinstance(rows, list):
                try:
                    over_ids = {int(row["id"]) for row in rows}
                except (KeyError, TypeError, ValueError):
                    over_ids = None
            effective_windows: dict[int, float] = {}
            over_ratios: dict[int, float] = {}
            if isinstance(rows, list):
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    try:
                        sid = int(row["id"])
                        window = float(row["window_seconds"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if math.isfinite(window) and window > 0:
                        effective_windows[sid] = window
                        try:
                            ratio = float(row.get("ratio"))
                        except (TypeError, ValueError):
                            try:
                                ratio = float(row["duration_seconds"]) / window
                            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                                ratio = math.inf
                        if math.isfinite(ratio) and ratio > 0:
                            over_ratios[sid] = ratio

            # The timing gate has two independent limits: a per-line cap and
            # an aggregate allowance for a small share of natural overruns.
            # Earlier repair code treated every listed overrun as though it
            # had to fit the exact slot. That was stricter than the unchanged
            # final gate and rejected a bounded atempo repair that the gate
            # itself would accept. Preserve exact fitting only when reducing
            # the aggregate count is actually necessary; otherwise repair
            # only rows above the final per-line cap against the same measured
            # placement window.
            exact_window_ids: set[int] = set()
            gate_cap_ids = {
                sid for sid, ratio in over_ratios.items()
                if ratio > MAX_SINGLE_OVERRUN_RATIO
            }
            gate = failure.get("gate") if isinstance(failure, dict) else None
            try:
                total_units = int(gate.get("total_units", 0)) if isinstance(gate, dict) else 0
                policy = gate.get("policy") if isinstance(gate, dict) else {}
                aggregate_limit = float(policy.get("max_over_window_ratio", 0.0))
            except (AttributeError, TypeError, ValueError):
                total_units, aggregate_limit = 0, 0.0
            if total_units > 0 and math.isfinite(aggregate_limit) and aggregate_limit >= 0.0:
                permitted_overruns = int(math.floor(total_units * aggregate_limit + 1e-9))
                strict_count = max(0, len(over_ratios) - permitted_overruns)
                exact_window_ids = {
                    sid for sid, _ratio in sorted(
                        over_ratios.items(), key=lambda item: (item[1], item[0]),
                    )[:strict_count]
                }
            elif over_ratios:
                # A partial/custom gate report has no proven aggregate budget.
                # Retain the conservative exact-window behaviour for it.
                exact_window_ids = set(over_ratios)
            invalid: list[Segment] = []
            for segment in segments:
                audio = Path(str(segment.audio_path or ""))
                try:
                    duration = wav_duration(audio) if audio.is_file() else 0.0
                except (OSError, ValueError, RuntimeError):
                    duration = 0.0
                if over_ids is not None:
                    over = int(segment.id) in over_ids
                else:
                    window = max(0.25, float(
                        segment.window_end if segment.window_end is not None else segment.end
                    ) - float(segment.start) - 0.04)
                    over = duration > window + TIMING_GATE_TOLERANCE_SECONDS
                if duration <= 0.04 or over:
                    invalid.append(segment)
            if not invalid or len(invalid) > max(3, int(len(segments) * 0.1)):
                raise
            if self.timing_repair_attempted is not None:
                invalid = [
                    segment for segment in invalid
                    if effective_windows.get(int(segment.id)) is not None
                    or not self.timing_repair_attempted(segment)
                ]
                if not invalid:
                    # A measured repair already tried new text/raw audio before publication.
                    # Repeating the same synthesis cannot make that failed proposal valid.
                    raise
            for segment in invalid:
                self.cancel.raise_if_cancelled()
                effective_window = effective_windows.get(int(segment.id))
                if effective_window is not None:
                    sid = int(segment.id)
                    require_exact_window = sid in exact_window_ids
                    requires_gate_cap_fit = sid in gate_cap_ids
                    if not require_exact_window and not requires_gate_cap_fit:
                        # This row is already inside the final per-line cap
                        # and the measured aggregate allowance. Keeping its
                        # verified speech is the same outcome the final gate
                        # will accept, without needless resynthesis.
                        continue
                    # Always use the gate's measured placement window rather
                    # than the wider nominal subtitle slot. Exact fitting is
                    # reserved for an aggregate-count repair; per-line repairs
                    # use the unchanged final cap.
                    reusable = self.reusable_cache_path(
                        segment,
                        window_seconds=effective_window,
                        require_within_window=require_exact_window,
                    )
                    if reusable is not None:
                        if str(reusable) != str(segment.audio_path or ""):
                            self._progressive_rebuild_required = True
                            segment.audio_path = str(reusable)
                        continue
                    self._progressive_rebuild_required = True
                    if repair_synthesize_one is not None:
                        try:
                            self._retry(
                                lambda item: repair_synthesize_one(
                                    item, effective_window, require_exact_window,
                                ),
                                segment,
                            )
                        except RuntimeError as repair_exc:
                            if "TTS_EFFECTIVE_TIMING_REJECTED" not in str(repair_exc):
                                raise
                            # The candidate was deliberately kept out of the
                            # reusable cache because it still misses the exact
                            # placement window. Keep the already-measured WAV
                            # in place so the second gate can persist its
                            # structured timing evidence instead of leaving a
                            # generic synthesis failure.
                            continue
                    else:
                        self._retry(synthesize_one, segment)
                    continue
                # Without a measured gate window, retain the existing cache
                # policy.  There is no narrower placement evidence to honor.
                reusable = self.reusable_cache_path(segment)
                if reusable is not None:
                    if str(reusable) != str(segment.audio_path or ""):
                        self._progressive_rebuild_required = True
                    segment.audio_path = str(reusable)
                    continue
                self._progressive_rebuild_required = True
                self._retry(synthesize_one, segment)
            self._write_checkpoint(segments, "tts")
            try:
                report = self.pre_mix_gate(segments)
            except Exception as final_exc:
                self._technical_decisions.append(decision_for(
                    "tts", passed=False, reason=str(final_exc), attempt=2, max_attempts=2,
                ))
                raise
            self._technical_decisions.append(decision_for(
                "tts", passed=True, attempt=2, max_attempts=2,
            ))
            return report

    @staticmethod
    def _render_verified(video: Path, audio: Path, output: Path, original_volume: float, **options: Any) -> dict[str, Any]:
        """Hold the destination lease across reuse, mux, validation and promotion."""
        from novelfinder.services.render_ownership import RenderDestinationOwner
        dest = Path(output).resolve()
        stage = dest.with_name(f".{dest.stem}.{uuid.uuid4().hex}.nfstage.mp4")
        with RenderDestinationOwner(dest, stage) as owner:
            return DubbingPipeline._render_unlocked(
                video, audio, output, original_volume,
                _render_stage=stage, _render_child_started=owner.register_child,
                **options,
            )

    @staticmethod
    def _render_unlocked(video: Path, audio: Path, output: Path, original_volume: float, **options: Any) -> dict[str, Any]:
        """Render to a unique same-volume staging MP4, validate, then publish."""
        from novelfinder.services.autonomous_accept_reject import decision_for
        from novelfinder.services.render_recovery import (
            resume_verified_render, save_validated_recovery, clean_abandoned_render_stages,
        )
        dest = Path(output).resolve()
        callback = options.pop("_render_child_started", None)
        supplied_stage = options.pop("_render_stage", None)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Age-gated maintenance: never remove a recent stage from a live render.
        clean_abandoned_render_stages(dest)
        resumed = resume_verified_render(
            destination=dest, video=Path(video), audio=Path(audio),
            original_volume=original_volume, options=options,
        )
        if resumed is not None:
            verdict = decision_for("render", passed=True)
            verdict["reused_verified_recovery"] = True
            return verdict
        stage = Path(supplied_stage) if supplied_stage else dest.with_name(f".{dest.stem}.{uuid.uuid4().hex}.nfstage.mp4")
        try:
            if callback is None:
                ffmpeg.mux(video, audio, stage, original_volume, **options)
            else:
                ffmpeg.mux(video, audio, stage, original_volume, on_process_started=callback, **options)
            if not stage.is_file() or stage.stat().st_size == 0:
                raise RuntimeError("RENDER_EMPTY_STAGING_OUTPUT")
            # ffmpeg.mux performs duration and audio-stream validation.
            # A same-volume atomic replace keeps any prior output untouched
            # until the new artifact is known to be valid.
            for attempt in range(4):
                try:
                    os.replace(stage, dest)
                    break
                except PermissionError:
                    if attempt == 3:
                        # Preserve an already-validated render for diagnosis/
                        # verified recovery, without touching the previous MP4.
                        recovery = dest.with_name(
                            f".{dest.stem}.{uuid.uuid4().hex}.validated-recovery.mp4"
                        )
                        os.replace(stage, recovery)
                        save_validated_recovery(
                            recovery=recovery, destination=dest,
                            video=Path(video), audio=Path(audio),
                            original_volume=original_volume, options=options,
                        )
                        raise RuntimeError(
                            f"RENDER_PUBLISH_LOCKED_RECOVERY:{recovery}"
                        )
                    time.sleep(0.15 * (2 ** attempt))
            return decision_for("render", passed=True)
        finally:
            # Incomplete/failed mux staging is discarded. Validated output
            # blocked at publication was moved to .validated-recovery.mp4.
            try:
                stage.unlink(missing_ok=True)
            except OSError:
                pass

    def _retry(self, fn, seg):
        """Bounded TTS retries; reject permanent errors rather than looping."""
        from novelfinder.services.autonomous_accept_reject import decision_for
        max_attempts = max(1, min(5, int(self.config.retries) + 1))
        last = None
        for attempt in range(1, max_attempts + 1):
            try:
                value = fn(seg)
                if self.config.acoustic_quality_gate:
                    with self._acoustic_lock:
                        self._acoustic_attempts.append({
                            "event_id": uuid.uuid4().hex,
                            "segment_id": str(getattr(seg, "id", "")),
                            "attempt": attempt, "decision": "ACEITO",
                            "reason_code": "acoustic_gate_passed_or_valid_cache",
                        })
                return value
            except Exception as exc:
                last = exc
                if self.config.acoustic_quality_gate:
                    from novelfinder.services.autonomous_accept_reject import decision_for
                    decision = decision_for(
                        "tts", passed=False, reason=f"{type(exc).__name__}: {exc}",
                        attempt=attempt, max_attempts=max_attempts,
                    )
                    with self._acoustic_lock:
                        self._acoustic_attempts.append({
                            "event_id": uuid.uuid4().hex,
                            "segment_id": str(getattr(seg, "id", "")),
                            "attempt": attempt, "decision": "REJEITADO",
                            "reason_code": decision["reason_code"],
                            "reason": str(exc)[:240],
                        })
                verdict = decision_for(
                    "tts", passed=False, reason=f"{type(exc).__name__}: {exc}",
                    attempt=attempt, max_attempts=max_attempts,
                )
                if attempt >= max_attempts or verdict["reason_code"] in {
                    "credentials_or_permission", "provider_quota", "file_write_locked",
                } or any(token in str(exc).casefold() for token in (
                    "review_required", "source_changed", "fingerprint_mismatch",
                    "hash_mismatch", "semantic_review", "blocked_by",
                    "copyright", "unsupported", "permissionerror",
                )):
                    break
                time.sleep(.2 * (2 ** (attempt - 1)))
        raise last

    @staticmethod
    def _validate(segments: list[Segment]) -> None:
        if not segments: raise ValueError("transcrição sem segmentos")
        if any(b.start < a.start for a,b in zip(segments, segments[1:])): raise ValueError("segmentos fora de ordem")

    @staticmethod
    def _mix(segments: list[Segment], output: Path, sample_rate: int = 48000,
             placements: dict[Any, float] | None = None) -> dict:
        """Place complete speech with bounded latency and controlled overlap.

        TTS fitting gets the first chance to fit each utterance. A line starts
        at its planned position from placements (dubbing_placement) when given,
        else at its original start. The mixer then preserves every spoken
        sample. It may delay a line by at most 350 ms to avoid a boundary
        collision; any remaining collision is overlap-added at the original
        timeline instead of accumulating minutes of drift.
        """
        import math
        import numpy as np

        planned: dict[int, float] = {}
        for key, value in (placements or {}).items():
            try:
                position = float(value)
                if math.isfinite(position):
                    planned[int(key)] = max(0.0, position)
            except (TypeError, ValueError):
                continue  # a malformed entry keeps the original start

        def _desired_seconds(item: Segment) -> tuple[float, bool]:
            if planned:
                try:
                    key = int(getattr(item, "id"))
                except (AttributeError, TypeError, ValueError):
                    key = None
                if key in planned:
                    return planned[key], True
            return float(item.start), False

        ordered = sorted(
            ((item, *_desired_seconds(item)) for item in segments), key=lambda row: row[1],
        )
        placements_applied = sum(1 for _item, _seconds, applied in ordered if applied)
        max_shift_samples = max(1, int(round(0.35 * sample_rate)))

        def read(path: Path):
            return _read_mono_pcm16(path, sample_rate)

        target_rms = 32767.0 * (10.0 ** (-20.0 / 20.0))
        activity_floor = 32767.0 * (10.0 ** (-45.0 / 20.0))
        per_clip_ceiling = 32767.0 * (10.0 ** (-2.0 / 20.0))
        master_ceiling = 32767.0 * (10.0 ** (-1.0 / 20.0))
        limiter_block_samples = max(1, int(round(sample_rate * 0.01)))
        limiter_release_step = limiter_block_samples / max(1.0, sample_rate * 0.5)

        layout: list[tuple[int, Path, int, float]] = []
        per_clip_gain: list[float] = []
        clip_cache: list[np.ndarray] = []
        clip_cache_bytes = 0
        clip_cache_enabled = _MIX_CLIP_CACHE_MAX_BYTES > 0
        latest_end = 0
        planned_end = 0  # end of the latest planned clip
        previous_actual = 0
        shifted_count = 0
        max_shift = 0
        overlap_count = 0
        overlap_samples = 0

        # Pass 1: choose bounded placements and loudness gains from full clips.
        # A planned line yields only to planned clips (safety net for a bad
        # plan); an unplanned overrun overlaps it instead of pushing it past
        # the position the timing gate measured.
        for seg, desired_seconds, applied in ordered:
            path = Path(str(seg.audio_path))
            clip = read(path).astype(np.float32)
            desired = max(0, int(round(desired_seconds * sample_rate)))
            blocking_end = planned_end if applied else latest_end
            actual = desired
            if layout and blocking_end > desired:
                actual = min(blocking_end, desired + max_shift_samples)
            actual = max(actual, previous_actual)  # pass 2 needs ordered starts
            shift = max(0, actual - desired)
            if shift:
                shifted_count += 1
                max_shift = max(max_shift, shift)
            if actual < latest_end:
                overlap_count += 1
                overlap_samples += min(latest_end - actual, clip.size)

            absolute = np.abs(clip)
            voiced = clip[absolute >= activity_floor]
            basis = voiced if voiced.size >= max(32, int(sample_rate * 0.03)) else clip
            rms = float(np.sqrt(np.mean(np.square(basis.astype(np.float64))))) if basis.size else 0.0
            speech_gain = target_rms / max(rms, 1.0)
            speech_gain = max(10.0 ** (-6.0 / 20.0), min(10.0 ** (15.0 / 20.0), speech_gain))
            clip_peak = float(absolute.max()) if absolute.size else 1.0
            if clip_peak * speech_gain > per_clip_ceiling:
                speech_gain = per_clip_ceiling / max(clip_peak, 1.0)
            per_clip_gain.append(float(speech_gain))
            if clip_cache_enabled:
                clip_bytes = int(clip.nbytes)
                if clip_cache_bytes + clip_bytes > _MIX_CLIP_CACHE_MAX_BYTES:
                    # Keep transient mixer memory bounded. If the full mix does
                    # not fit, retain no clips and use the existing reread path.
                    clip_cache.clear()
                    clip_cache_bytes = 0
                    clip_cache_enabled = False
                else:
                    clip_cache.append(clip)
                    clip_cache_bytes += clip_bytes
            layout.append((actual, path, int(clip.size), desired_seconds))
            latest_end = max(latest_end, actual + int(clip.size))
            previous_actual = actual
            if applied:
                planned_end = max(planned_end, actual + int(clip.size))

        events: list[tuple[int, int]] = []
        for actual, _path, length, _desired_s in layout:
            events.append((actual, 1)); events.append((actual + length, -1))
        active = 0; max_concurrency = 1
        for _pos, delta in sorted(events, key=lambda item: (item[0], item[1])):
            active += delta
            max_concurrency = max(max_concurrency, active)
        # Limit only real overlap peaks. A global worst-case gain previously
        # turned theoretical concurrency into quiet dialogue across the whole film.
        master_gain = 1.0
        limiter_gain = 1.0
        limiter_gain_min = 1.0
        limiter_blocks = 0

        regions: list[tuple[float, float]] = []
        output.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output), "wb") as sink:
            sink.setnchannels(1); sink.setsampwidth(2); sink.setframerate(sample_rate)
            cursor = 0
            pending = np.zeros(0, dtype=np.float32)

            def flush_prefix(count: int) -> None:
                nonlocal pending, cursor, limiter_gain, limiter_gain_min, limiter_blocks
                if count <= 0:
                    return
                take = min(int(count), int(pending.size))
                if take:
                    source_chunk = pending[:take]
                    (
                        limited,
                        limiter_gain,
                        chunk_limiter_gain_min,
                        chunk_limiter_blocks,
                    ) = _limit_pcm16_chunk(
                        source_chunk,
                        limiter_gain,
                        master_ceiling,
                        limiter_block_samples,
                        limiter_release_step,
                    )
                    limiter_gain_min = min(limiter_gain_min, chunk_limiter_gain_min)
                    limiter_blocks += chunk_limiter_blocks
                    sink.writeframes(limited.tobytes())
                    pending = pending[take:]
                    cursor += take
                remaining = int(count) - take
                if remaining > 0:
                    sink.writeframes(np.zeros(remaining, dtype=np.int16).tobytes())
                    cursor += remaining
                    limiter_gain = min(
                        1.0,
                        limiter_gain + limiter_release_step * remaining / limiter_block_samples,
                    )

            for placement_index, (actual, path, _length, _desired_s) in enumerate(layout):
                if actual > cursor:
                    flush_prefix(actual - cursor)
                offset = max(0, actual - cursor)
                clip = (
                    clip_cache[placement_index]
                    if clip_cache_enabled
                    else read(path).astype(np.float32)
                )
                gain = per_clip_gain[placement_index] if placement_index < len(per_clip_gain) else 1.0
                need = offset + clip.size
                if need > pending.size:
                    pending = np.pad(pending, (0, need - pending.size))
                pending[offset:offset + clip.size] += clip * gain
                regions.append((actual / sample_rate, (actual + clip.size) / sample_rate))
            if pending.size:
                flush_prefix(int(pending.size))

        return {
            "regions": regions,
            "trimmed_count": 0,
            "trimmed_seconds": 0.0,
            "speech_cut_policy": "never_cut_spoken_audio",
            "bounded_shift_max_seconds": round(max_shift / sample_rate, 3),
            "shifted_count": shifted_count,
            "placements_applied": placements_applied,
            "overlap_count": overlap_count,
            "overlap_seconds": round(overlap_samples / sample_rate, 3),
            "max_concurrency": max_concurrency,
            "speech_loudness_target_dbfs": -20.0,
            "speech_gain_min": round(min(per_clip_gain), 4) if per_clip_gain else 1.0,
            "speech_gain_max": round(max(per_clip_gain), 4) if per_clip_gain else 1.0,
            "speech_gain_mean": round(sum(per_clip_gain) / len(per_clip_gain), 4) if per_clip_gain else 1.0,
            "master_gain": round(float(master_gain), 4),
            "overlap_limiter_min_gain": round(float(limiter_gain_min), 4),
            "overlap_limiter_blocks": int(limiter_blocks),
        }

def _clip_frame_count(path: Path, sample_rate: int) -> int:
    """Frames the mixer will use, without decoding the clip when it is native."""
    try:
        with wave.open(str(path), "rb") as source:
            if (source.getnchannels() == 1 and source.getsampwidth() == 2
                    and source.getframerate() == sample_rate):
                return int(source.getnframes())
    except (wave.Error, EOFError, OSError):
        pass
    return int(_read_mono_pcm16(path, sample_rate).size)


def _read_mono_pcm16(path: Path, sample_rate: int):
    """A clip as int16 samples at sample_rate, mono. The WAVs the synthesizers
    write already are; anything else is converted through ffmpeg once."""
    import numpy as np

    try:
        with wave.open(str(path), "rb") as source:
            if source.getnchannels() == 1 and source.getsampwidth() == 2 and source.getframerate() == sample_rate:
                return np.frombuffer(source.readframes(source.getnframes()), dtype=np.int16)
    except (wave.Error, EOFError, OSError):
        pass
    with tempfile.TemporaryDirectory(prefix="novelfinder-clip-") as temp:
        converted = Path(temp) / "clip.wav"
        ffmpeg.run(["ffmpeg", "-y", "-i", str(path), "-ac", "1", "-ar", str(sample_rate), "-sample_fmt", "s16", "-f", "wav", str(converted)])
        with wave.open(str(converted), "rb") as source:
            return np.frombuffer(source.readframes(source.getnframes()), dtype=np.int16)
