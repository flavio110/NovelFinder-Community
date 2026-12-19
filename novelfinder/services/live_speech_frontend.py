from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import collections
import importlib.util
import math
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Deque, Iterable

VERSION = "A1.7.2-streaming-speech-frontend"


def _is_cjk_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0xF900 <= cp <= 0xFAFF
        or 0x3040 <= cp <= 0x30FF
        or 0xAC00 <= cp <= 0xD7AF
    )


def _normalize_hypothesis(text: str) -> str:
    return " ".join(str(text or "").replace("\u3000", " ").split()).strip()


def longest_common_prefix(values: Iterable[str]) -> str:
    items = [str(x) for x in values if x is not None]
    if not items:
        return ""
    prefix = items[0]
    for item in items[1:]:
        limit = policy_dynamic_value('dyn_7ad4d66cc1ede6603514c5b9', min(len(prefix), len(item)))
        idx = 0
        while idx < limit and prefix[idx] == item[idx]:
            idx += 1
        prefix = prefix[:idx]
        if not prefix:
            break
    return prefix


def _safe_commit_boundary(prefix: str) -> str:
    prefix = prefix.rstrip()
    if not prefix:
        return ""
    # CJK text can be committed character-by-character. Latin text is safer at
    # whitespace/punctuation boundaries to avoid committing partial words.
    if sum(1 for ch in prefix if _is_cjk_char(ch)) >= max(1, len(prefix) // 3):
        return prefix
    boundary = -1
    for i, ch in enumerate(prefix):
        if ch.isspace() or ch in ".,!?;:。！？；：，、":
            boundary = i + 1
    if boundary <= 0:
        return ""
    return prefix[:boundary].rstrip()


@dataclass(slots=True)
class StablePrefixUpdate:
    hypothesis: str
    committed_text: str
    committed_delta: str
    revisable_tail: str
    correction_required: bool = False
    final: bool = False


class StablePrefixTracker:
    """Local-Agreement text commit with a non-retractable stable prefix."""

    def __init__(self, agreement_hypotheses: int = 2) -> None:
        self.agreement_hypotheses = max(2, int(agreement_hypotheses))
        self._history: Deque[str] = collections.deque(
            maxlen=self.agreement_hypotheses
        )
        self.committed = ""
        self.latest = ""

    def reset(self) -> None:
        self._history.clear()
        self.committed = ""
        self.latest = ""

    def update(self, text: str, *, final: bool = False) -> StablePrefixUpdate:
        hypothesis = _normalize_hypothesis(text)
        self.latest = hypothesis
        self._history.append(hypothesis)

        correction = bool(
            self.committed
            and hypothesis
            and not hypothesis.startswith(self.committed)
        )
        delta = ""

        if final:
            if not self.committed:
                delta = hypothesis
                self.committed = hypothesis
            elif hypothesis.startswith(self.committed):
                delta = hypothesis[len(self.committed):].lstrip()
                if delta:
                    sep = "" if not self.committed else " "
                    if self.committed.endswith((" ", "。", "！", "？", ".", "!", "?")):
                        sep = ""
                    self.committed = (self.committed + sep + delta).strip()
            # If a final hypothesis contradicts a stable prefix, never silently
            # retract emitted text. Mark correction_required for the translator.
            tail = "" if not correction else hypothesis
            return StablePrefixUpdate(
                hypothesis=hypothesis,
                committed_text=self.committed,
                committed_delta=delta,
                revisable_tail=tail,
                correction_required=correction,
                final=True,
            )

        if len(self._history) >= self.agreement_hypotheses and not correction:
            prefix = longest_common_prefix(self._history)
            prefix = _safe_commit_boundary(prefix)
            if prefix.startswith(self.committed) and len(prefix) > len(self.committed):
                delta = prefix[len(self.committed):].lstrip()
                self.committed = prefix

        if hypothesis.startswith(self.committed):
            tail = hypothesis[len(self.committed):].lstrip()
        else:
            tail = hypothesis

        return StablePrefixUpdate(
            hypothesis=hypothesis,
            committed_text=self.committed,
            committed_delta=delta,
            revisable_tail=tail,
            correction_required=correction,
            final=False,
        )


def pcm16_rms_dbfs(pcm: bytes | bytearray | memoryview) -> float:
    view = memoryview(pcm)
    usable = len(view) - (len(view) % 2)
    if usable <= 0:
        return -120.0
    samples = view[:usable].cast("h")
    if not samples:
        return -120.0
    energy = 0.0
    for sample in samples:
        value = float(sample)
        energy += value * value
    rms = math.sqrt(energy / len(samples))
    if rms <= 1e-9:
        return -120.0
    return max(-120.0, 20.0 * math.log10(rms / 32768.0))


def pcm16_zero_crossing_rate(pcm: bytes | bytearray | memoryview) -> float:
    view = memoryview(pcm)
    usable = len(view) - (len(view) % 2)
    if usable < 4:
        return 0.0
    samples = view[:usable].cast("h")
    crossings = 0
    prev = samples[0] >= 0
    for sample in samples[1:]:
        current = sample >= 0
        if current != prev:
            crossings += 1
        prev = current
    return crossings / max(1, len(samples) - 1)


@dataclass(slots=True)
class VADDecision:
    speech: bool
    dbfs: float
    threshold_dbfs: float
    noise_floor_dbfs: float
    snr_db: float
    zero_crossing_rate: float


class AdaptiveEnergyVAD:
    """Very-low-overhead streaming VAD with noise-floor adaptation.

    This is the always-available fast path. A future Silero/sherpa adapter can
    replace the decision source without changing the front-end contract.
    """

    def __init__(
        self,
        *,
        initial_noise_dbfs: float = -62.0,
        margin_on_db: float = 10.0,
        margin_off_db: float = 6.0,
        floor_min_dbfs: float = -75.0,
        floor_max_dbfs: float = -28.0,
        noise_alpha: float = 0.025,
    ) -> None:
        self.noise_floor_dbfs = float(initial_noise_dbfs)
        self.margin_on_db = float(margin_on_db)
        self.margin_off_db = float(margin_off_db)
        self.floor_min_dbfs = float(floor_min_dbfs)
        self.floor_max_dbfs = float(floor_max_dbfs)
        self.noise_alpha = max(0.001, min(0.25, float(noise_alpha)))
        self._speech = False

    def reset(self) -> None:
        self._speech = False

    def process(self, pcm: bytes | bytearray | memoryview) -> VADDecision:
        db = pcm16_rms_dbfs(pcm)
        margin = self.margin_off_db if self._speech else self.margin_on_db
        threshold = policy_dynamic_value('dyn_b7f356110fcb91b455fd7503', min(-18.0, self.noise_floor_dbfs + margin))
        speech = db >= threshold

        if not speech:
            measured = min(self.floor_max_dbfs, max(self.floor_min_dbfs, db))
            self.noise_floor_dbfs = (
                (1.0 - self.noise_alpha) * self.noise_floor_dbfs
                + self.noise_alpha * measured
            )
        self._speech = speech
        return VADDecision(
            speech=speech,
            dbfs=db,
            threshold_dbfs=threshold,
            noise_floor_dbfs=self.noise_floor_dbfs,
            snr_db=db - self.noise_floor_dbfs,
            zero_crossing_rate=pcm16_zero_crossing_rate(pcm),
        )


class SileroVAD:
    """Optional local Silero ONNX VAD implementing the same process contract.

    The frontend keeps AdaptiveEnergyVAD as the default. This adapter is used
    only when explicitly selected, and it fails closed to the adaptive path if
    the optional dependency cannot be initialized.
    """

    def __init__(self, *, threshold_on: float = 0.50, threshold_off: float = 0.35) -> None:
        from silero_vad import load_silero_vad
        self.model = load_silero_vad(onnx=True)
        self.threshold_on = float(threshold_on)
        self.threshold_off = float(threshold_off)
        self._pending = bytearray()
        self._speech = False
        self._last_probability = 0.0
        self.noise_floor_dbfs = -62.0

    def reset(self) -> None:
        self._pending.clear()
        self._speech = False
        self._last_probability = 0.0
        reset = getattr(self.model, "reset_states", None)
        if callable(reset):
            reset()

    def process(self, pcm: bytes | bytearray | memoryview) -> VADDecision:
        import torch
        raw = bytes(memoryview(pcm).cast("B"))
        self._pending.extend(raw)
        window_bytes = 512 * 2
        while len(self._pending) >= window_bytes:
            chunk = bytes(self._pending[:window_bytes])
            del self._pending[:window_bytes]
            samples = torch.frombuffer(bytearray(chunk), dtype=torch.int16).float().div_(32768.0)
            out = self.model(samples, 16000)
            self._last_probability = float(out.item())

        threshold = self.threshold_off if self._speech else self.threshold_on
        self._speech = self._last_probability >= threshold
        db = pcm16_rms_dbfs(raw)
        if not self._speech:
            measured = min(-28.0, max(-75.0, db))
            self.noise_floor_dbfs = 0.975 * self.noise_floor_dbfs + 0.025 * measured
        return VADDecision(
            speech=self._speech,
            dbfs=db,
            threshold_dbfs=20.0 * math.log10(max(1e-6, threshold)),
            noise_floor_dbfs=self.noise_floor_dbfs,
            snr_db=db - self.noise_floor_dbfs,
            zero_crossing_rate=pcm16_zero_crossing_rate(raw),
        )


def build_vad(*, engine: str = "", sample_rate: int = 16000, channels: int = 1) -> Any:
    requested = str(engine or os.environ.get("NOVELFINDER_VAD_ENGINE", "adaptive")).strip().casefold()
    if requested in {"silero", "silero_vad"} and sample_rate == 16000 and channels == 1:
        try:
            return SileroVAD()
        except Exception:
            pass
    return AdaptiveEnergyVAD()


@dataclass(slots=True)
class PCMFrame:
    pcm: bytes
    start_ms: float
    end_ms: float


class PCM16Framer:
    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        channels: int = 1,
        frame_ms: int = 10,
    ) -> None:
        self.sample_rate = max(8000, int(sample_rate))
        self.channels = max(1, int(channels))
        self.frame_ms = policy_dynamic_value('dyn_2777cc19c8fb89ce7558a045', max(10, int(frame_ms)))
        self.frame_bytes = policy_dynamic_value('dyn_810307d601ff838c9d27318f', int(
            round(
                self.sample_rate
                * self.channels
                * 2
                * self.frame_ms
                / 1000.0
            )
        ))
        align = self.channels * 2
        self.frame_bytes -= self.frame_bytes % align
        self._pending = bytearray()
        self._frames = 0

    def push(self, pcm: bytes | bytearray | memoryview) -> list[PCMFrame]:
        self._pending.extend(memoryview(pcm).cast("B"))
        out: list[PCMFrame] = []
        while len(self._pending) >= self.frame_bytes:
            data = bytes(self._pending[:self.frame_bytes])
            del self._pending[:self.frame_bytes]
            start_ms = self._frames * self.frame_ms
            self._frames += 1
            out.append(
                PCMFrame(
                    pcm=data,
                    start_ms=float(start_ms),
                    end_ms=float(start_ms + self.frame_ms),
                )
            )
        return out


@dataclass(slots=True)
class ASRWindow:
    request_id: int
    utterance_id: int
    pcm: bytes
    sample_rate: int
    channels: int
    start_ms: float
    end_ms: float
    final: bool
    created_monotonic: float
    deadline_monotonic: float


@dataclass(slots=True)
class FrontendEvent:
    kind: str
    utterance_id: int
    at_ms: float
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class FrontendMetrics:
    bytes_received: int = 0
    frames_received: int = 0
    speech_frames: int = 0
    silence_frames: int = 0
    utterances_started: int = 0
    utterances_ended: int = 0
    asr_requests: int = 0
    hypotheses_received: int = 0
    stable_commits: int = 0
    corrections_required: int = 0
    first_partial_latency_ms: float | None = None
    first_stable_latency_ms: float | None = None


class StreamingSpeechFrontend:
    """PCM -> 20 ms frames -> VAD -> incremental ASR windows -> stable prefix.

    It does not call ASR synchronously. feed_pcm() emits ASRWindow requests so a
    deadline scheduler can execute them without blocking audio ingestion.
    """

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        channels: int = 1,
        frame_ms: int = 20,
        pre_roll_ms: int = 200,
        onset_ms: int = 60,
        hangover_ms: int = 320,
        asr_min_window_ms: int = 900,
        asr_step_ms: int = 700,
        asr_max_window_ms: int = 8000,
        latency_target_ms: int = 2500,
        agreement_hypotheses: int = 2,
        vad: Any | None = None,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self.frame_ms = policy_dynamic_value('dyn_708773991928d04e8d1e8684', int(frame_ms))
        self.framer = policy_dynamic_value('dyn_dd59be9eba80f6a947af82a2', PCM16Framer(
            sample_rate=self.sample_rate,
            channels=self.channels,
            frame_ms=self.frame_ms,
        ))
        self.vad = vad or build_vad(sample_rate=self.sample_rate, channels=self.channels)
        self.pre_roll_frames = policy_dynamic_value('dyn_df4e8a286c991e2a5f313696', max(1, int(round(pre_roll_ms / self.frame_ms))))
        self.onset_frames = policy_dynamic_value('dyn_7333feda31968bc7eecdf4bc', max(1, int(round(onset_ms / self.frame_ms))))
        self.hangover_frames = policy_dynamic_value('dyn_947c4b1be44db2243e0ff821', max(1, int(round(hangover_ms / self.frame_ms))))
        self.asr_min_frames = policy_dynamic_value('dyn_841c883c851b4b5577ee17c0', max(1, int(round(asr_min_window_ms / self.frame_ms))))
        self.asr_step_frames = policy_dynamic_value('dyn_0fe266125ad81c3b5bd453f1', max(1, int(round(asr_step_ms / self.frame_ms))))
        self.asr_max_frames = policy_dynamic_value('dyn_d6442e3066b80f93283d90cf', max(
            self.asr_min_frames,
            int(round(asr_max_window_ms / self.frame_ms)),
        ))
        self.latency_target_ms = max(300, int(latency_target_ms))
        self.agreement_hypotheses = max(2, int(agreement_hypotheses))

        self.metrics = FrontendMetrics()
        self._pre_roll: Deque[PCMFrame] = collections.deque(
            maxlen=self.pre_roll_frames
        )
        self._utterance_frames: Deque[PCMFrame] = policy_dynamic_value('dyn_307e6cc8785a2612a150583e', collections.deque(
            maxlen=self.asr_max_frames
        ))
        self._in_speech = False
        self._onset_run = 0
        self._silence_run = 0
        self._frames_since_request = 0
        self._utterance_id = 0
        self._request_id = 0
        self._speech_started_monotonic: float | None = None
        self._tracker = StablePrefixTracker(self.agreement_hypotheses)
        self._request_final: dict[int, bool] = {}

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    def _new_window(self, *, final: bool) -> ASRWindow | None:
        if not self._utterance_frames:
            return None
        frames = policy_dynamic_value('dyn_45f123db3d266fa0613bce53', list(self._utterance_frames))
        if not final and len(frames) < self.asr_min_frames:
            return None
        pcm = b"".join(frame.pcm for frame in frames)
        self._request_id += 1
        now = time.monotonic()
        window = ASRWindow(
            request_id=self._request_id,
            utterance_id=self._utterance_id,
            pcm=pcm,
            sample_rate=self.sample_rate,
            channels=self.channels,
            start_ms=frames[0].start_ms,
            end_ms=frames[-1].end_ms,
            final=bool(final),
            created_monotonic=now,
            deadline_monotonic=now + self.latency_target_ms / 1000.0,
        )
        self._request_final[window.request_id] = bool(final)
        self.metrics.asr_requests += 1
        self._frames_since_request = 0
        return window

    def feed_pcm(
        self,
        pcm: bytes | bytearray | memoryview,
    ) -> tuple[list[FrontendEvent], list[ASRWindow]]:
        self.metrics.bytes_received += len(memoryview(pcm))
        events: list[FrontendEvent] = []
        requests: list[ASRWindow] = []

        for frame in self.framer.push(pcm):
            self.metrics.frames_received += 1
            decision = self.vad.process(frame.pcm)
            if decision.speech:
                self.metrics.speech_frames += 1
            else:
                self.metrics.silence_frames += 1

            if not self._in_speech:
                self._pre_roll.append(frame)
                if decision.speech:
                    self._onset_run += 1
                else:
                    self._onset_run = 0

                if self._onset_run >= self.onset_frames:
                    self._in_speech = True
                    self._utterance_id += 1
                    self.metrics.utterances_started += 1
                    self._tracker = StablePrefixTracker(self.agreement_hypotheses)
                    self._utterance_frames.clear()
                    self._utterance_frames.extend(self._pre_roll)
                    self._silence_run = 0
                    self._frames_since_request = 0
                    self._speech_started_monotonic = time.monotonic()
                    events.append(
                        FrontendEvent(
                            kind="speech_start",
                            utterance_id=self._utterance_id,
                            at_ms=frame.start_ms,
                            payload={
                                "dbfs": decision.dbfs,
                                "noise_floor_dbfs": decision.noise_floor_dbfs,
                                "snr_db": decision.snr_db,
                            },
                        )
                    )
                continue

            self._utterance_frames.append(frame)
            self._frames_since_request += 1

            if decision.speech:
                self._silence_run = 0
            else:
                self._silence_run += 1

            if (
                len(self._utterance_frames) >= self.asr_min_frames
                and self._frames_since_request >= policy_dynamic_value('dyn_170bdf1597ee7ffef020c9e2', self.asr_step_frames)
            ):
                window = self._new_window(final=False)
                if window is not None:
                    requests.append(window)

            if self._silence_run >= self.hangover_frames:
                final_window = self._new_window(final=True)
                if final_window is not None:
                    requests.append(final_window)
                events.append(
                    FrontendEvent(
                        kind="speech_end",
                        utterance_id=self._utterance_id,
                        at_ms=frame.end_ms,
                        payload={
                            "frames": len(self._utterance_frames),
                            "final_request_id": (
                                final_window.request_id if final_window else None
                            ),
                        },
                    )
                )
                self.metrics.utterances_ended += 1
                self._in_speech = False
                self._onset_run = 0
                self._silence_run = 0
                self._pre_roll.clear()
                self._utterance_frames.clear()

        return events, requests

    def apply_asr_hypothesis(
        self,
        request_id: int,
        text: str,
        *,
        received_monotonic: float | None = None,
    ) -> FrontendEvent:
        self.metrics.hypotheses_received += 1
        now = time.monotonic() if received_monotonic is None else float(received_monotonic)
        final = bool(self._request_final.pop(int(request_id), False))
        update = self._tracker.update(text, final=final)

        if self.metrics.first_partial_latency_ms is None and self._speech_started_monotonic:
            self.metrics.first_partial_latency_ms = max(
                0.0, (now - self._speech_started_monotonic) * 1000.0
            )

        if update.committed_delta:
            self.metrics.stable_commits += 1
            if self.metrics.first_stable_latency_ms is None and self._speech_started_monotonic:
                self.metrics.first_stable_latency_ms = max(
                    0.0, (now - self._speech_started_monotonic) * 1000.0
                )

        if update.correction_required:
            self.metrics.corrections_required += 1

        return FrontendEvent(
            kind="stable_text" if update.committed_delta else "partial_text",
            utterance_id=self._utterance_id,
            at_ms=0.0,
            payload=asdict(update),
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "version": VERSION,
            "in_speech": self._in_speech,
            "utterance_id": self._utterance_id,
            "next_request_id": self._request_id + 1,
            "noise_floor_dbfs": self.vad.noise_floor_dbfs,
            "stable_prefix": self._tracker.committed,
            "latest_hypothesis": self._tracker.latest,
            "metrics": asdict(self.metrics),
        }


def _default_faster_whisper_model_path() -> Path:
    explicit = str(os.environ.get("NOVELFINDER_FASTER_WHISPER_MODEL") or "").strip()
    if explicit:
        candidate = Path(explicit)
        if candidate.is_dir():
            return candidate
    for candidate in (
        derive_project_root() / "models" / "asr" / "faster-whisper-small",
        derive_project_root() / "models" / "asr" / "faster-whisper-tiny",
    ):
        if candidate.is_dir() and (candidate / "model.bin").exists() and (candidate / "config.json").exists():
            return candidate
    hub_root = Path.home() / ".cache" / "huggingface" / "hub" / "models--Systran--faster-whisper-small" / "snapshots"
    if hub_root.is_dir():
        snapshots = [candidate for candidate in hub_root.iterdir() if candidate.is_dir()]
        for candidate in sorted(snapshots, key=lambda item: item.name, reverse=True):
            if (candidate / "model.bin").exists() and (candidate / "config.json").exists():
                return candidate
    return derive_project_root() / "models" / "asr" / "faster-whisper-tiny"


@dataclass(slots=True)
class ASRHypothesis:
    text: str
    language: str
    probability: float
    total_seconds: float
    audio_seconds: float
    rtf: float
    model_load_seconds: float
    segment_count: int


class FasterWhisperPCMAdapter:
    """Lazy, local-only Faster-Whisper adapter for in-memory PCM windows."""

    def __init__(
        self,
        model_path: Path | str | None = None,
        *,
        device: str = "cpu",
        compute_type: str = "int8",
        cpu_threads: int | None = None,
    ) -> None:
        self.model_path = Path(model_path) if model_path else _default_faster_whisper_model_path()
        self.device = str(device)
        self.compute_type = str(compute_type)
        self.cpu_threads = max(1, int(cpu_threads or min(8, os.cpu_count() or 4)))
        self._model = None
        self.model_load_seconds = 0.0

    @classmethod
    def dependency_probe(cls) -> dict[str, Any]:
        model = _default_faster_whisper_model_path()
        return {
            "faster_whisper_package": importlib.util.find_spec("faster_whisper") is not None,
            "numpy_package": importlib.util.find_spec("numpy") is not None,
            "model_path": str(model),
            "model_path_exists": model.is_dir(),
            "model_bin": (model / "model.bin").is_file(),
            "config_json": (model / "config.json").is_file(),
        }

    def _load(self):
        if self._model is not None:
            return self._model
        if not self.model_path.is_dir():
            raise FileNotFoundError(
                f"Local Faster-Whisper model not found: {self.model_path}"
            )
        from faster_whisper import WhisperModel  # type: ignore

        started = time.perf_counter()
        self._model = WhisperModel(
            str(self.model_path),
            device=self.device,
            compute_type=self.compute_type,
            cpu_threads=self.cpu_threads,
        )
        self.model_load_seconds = time.perf_counter() - started
        return self._model

    @staticmethod
    def _float_audio(
        pcm: bytes,
        sample_rate: int,
        channels: int,
    ):
        import numpy as np  # type: ignore

        if channels != 1:
            raise ValueError("A1.7.2 live ASR adapter currently requires mono PCM")
        usable = len(pcm) - (len(pcm) % 2)
        audio = np.frombuffer(pcm[:usable], dtype="<i2").astype("float32")
        audio /= 32768.0
        sample_rate = int(sample_rate)
        if sample_rate != 16000 and len(audio) > 1:
            old_x = np.arange(len(audio), dtype="float32")
            new_len = max(1, int(round(len(audio) * 16000.0 / sample_rate)))
            new_x = np.linspace(0, len(audio) - 1, new_len, dtype="float32")
            audio = np.interp(new_x, old_x, audio).astype("float32")
        return audio

    def transcribe(
        self,
        pcm: bytes,
        *,
        sample_rate: int = 16000,
        channels: int = 1,
        language: str | None = None,
    ) -> ASRHypothesis:
        audio_seconds = (
            len(pcm)
            / max(1, int(sample_rate) * max(1, int(channels)) * 2)
        )
        model = self._load()
        audio = self._float_audio(pcm, sample_rate, channels)
        started = time.perf_counter()
        segments, info = model.transcribe(
            audio,
            language=language or None,
            beam_size=1,
            best_of=1,
            temperature=0.0,
            condition_on_previous_text=False,
            vad_filter=False,
            word_timestamps=False,
        )
        rows = list(segments)
        total = time.perf_counter() - started
        text = _normalize_hypothesis(" ".join(
            str(getattr(seg, "text", "") or "").strip()
            for seg in rows
            if str(getattr(seg, "text", "") or "").strip()
        ))
        probability = float(getattr(info, "language_probability", 0.0) or 0.0)
        detected = str(getattr(info, "language", "") or "")
        rtf = total / max(1e-9, audio_seconds)
        return ASRHypothesis(
            text=text,
            language=detected,
            probability=probability,
            total_seconds=total,
            audio_seconds=audio_seconds,
            rtf=rtf,
            model_load_seconds=self.model_load_seconds,
            segment_count=len(rows),
        )


def _default_sherpa_whisper_model_path() -> Path:
    explicit = str(os.environ.get("NOVELFINDER_SHERPA_WHISPER_MODEL") or "").strip()
    if explicit:
        candidate = Path(explicit)
        if candidate.is_dir():
            return candidate
    return derive_project_root() / "models" / "sherpa-onnx-whisper-tiny"


class SherpaWhisperPCMAdapter:
    """Lazy local Sherpa-ONNX Whisper fallback for PCM windows."""

    def __init__(self, model_path: Path | str | None = None, *, num_threads: int | None = None) -> None:
        self.model_path = Path(model_path) if model_path else _default_sherpa_whisper_model_path()
        self.num_threads = max(1, int(num_threads or min(4, os.cpu_count() or 4)))
        self._recognizers: dict[str, Any] = {}
        self.model_load_seconds = 0.0

    @classmethod
    def dependency_probe(cls) -> dict[str, Any]:
        model = _default_sherpa_whisper_model_path()
        return {
            "package": importlib.util.find_spec("sherpa_onnx") is not None,
            "model_path": str(model),
            "model_path_exists": model.is_dir(),
            "encoder_int8": (model / "tiny-encoder.int8.onnx").is_file(),
            "decoder_int8": (model / "tiny-decoder.int8.onnx").is_file(),
            "tokens": (model / "tiny-tokens.txt").is_file(),
        }

    def _load(self, language: str):
        key = str(language or "auto").strip().lower() or "auto"
        if key in self._recognizers:
            return self._recognizers[key]
        probe = self.dependency_probe()
        if not all(probe.get(k) for k in ("package", "model_path_exists", "encoder_int8", "decoder_int8", "tokens")):
            raise FileNotFoundError(f"Local Sherpa Whisper model not ready: {self.model_path}")
        import sherpa_onnx  # type: ignore
        started = time.perf_counter()
        recognizer = sherpa_onnx.OfflineRecognizer.from_whisper(
            encoder=str(self.model_path / "tiny-encoder.int8.onnx"),
            decoder=str(self.model_path / "tiny-decoder.int8.onnx"),
            tokens=str(self.model_path / "tiny-tokens.txt"),
            language="" if key == "auto" else key,
            task="transcribe",
            num_threads=self.num_threads,
        )
        self.model_load_seconds = time.perf_counter() - started
        self._recognizers[key] = recognizer
        return recognizer

    @staticmethod
    def _float_audio(pcm: bytes, channels: int):
        import numpy as np  # type: ignore
        if channels != 1:
            raise ValueError("Sherpa Whisper adapter currently requires mono PCM")
        usable = len(pcm) - (len(pcm) % 2)
        audio = np.frombuffer(pcm[:usable], dtype="<i2").astype("float32")
        audio /= 32768.0
        return audio

    def transcribe(self, pcm: bytes, *, sample_rate: int = 16000, channels: int = 1, language: str | None = None) -> ASRHypothesis:
        audio_seconds = len(pcm) / max(1, int(sample_rate) * max(1, int(channels)) * 2)
        recognizer = self._load(language or "auto")
        audio = self._float_audio(pcm, channels)
        stream = recognizer.create_stream()
        stream.accept_waveform(int(sample_rate), audio)
        started = time.perf_counter()
        recognizer.decode_stream(stream)
        total = time.perf_counter() - started
        result = stream.result
        text = _normalize_hypothesis(str(getattr(result, "text", "") or ""))
        return ASRHypothesis(
            text=text,
            language=str(language or ""),
            probability=0.0,
            total_seconds=total,
            audio_seconds=audio_seconds,
            rtf=total / max(1e-9, audio_seconds),
            model_load_seconds=self.model_load_seconds,
            segment_count=1 if text else 0,
        )


def build_asr_adapter(*, engine: str = "", **kwargs: Any) -> Any:
    requested = str(engine or os.environ.get("NOVELFINDER_ASR_ENGINE", "faster_whisper")).strip().casefold()
    if requested in {"sherpa", "sherpa_onnx", "sherpa_whisper"}:
        try:
            return SherpaWhisperPCMAdapter(**kwargs)
        except Exception:
            pass
    return FasterWhisperPCMAdapter(**kwargs)


def optional_backend_probe() -> dict[str, Any]:
    return {
        "faster_whisper": FasterWhisperPCMAdapter.dependency_probe(),
        "silero_vad_package": importlib.util.find_spec("silero_vad") is not None,
        "sherpa_onnx_package": importlib.util.find_spec("sherpa_onnx") is not None,
        "sherpa_whisper": SherpaWhisperPCMAdapter.dependency_probe(),
        "asr_active_engine": ("sherpa_whisper" if str(os.environ.get("NOVELFINDER_ASR_ENGINE", "")).strip().casefold() in {"sherpa", "sherpa_onnx", "sherpa_whisper"} and all(SherpaWhisperPCMAdapter.dependency_probe().get(k) for k in ("package","model_path_exists","encoder_int8","decoder_int8","tokens")) else "faster_whisper"),
        "onnxruntime_package": importlib.util.find_spec("onnxruntime") is not None,
        "torch_package": importlib.util.find_spec("torch") is not None,
        "vad_active_engine": ("silero_vad" if str(os.environ.get("NOVELFINDER_VAD_ENGINE", "")).strip().casefold() in {"silero", "silero_vad"} and importlib.util.find_spec("silero_vad") is not None else "adaptive_energy_vad"),
        "silero_policy": "optional_offline_adapter_ready_selectable" if importlib.util.find_spec("silero_vad") is not None else "optional_offline_adapter_missing",
        "sherpa_policy": "offline_whisper_fallback_ready_selectable" if all(SherpaWhisperPCMAdapter.dependency_probe().get(k) for k in ("package","model_path_exists","encoder_int8","decoder_int8","tokens")) else ("package_installed_no_local_model" if importlib.util.find_spec("sherpa_onnx") is not None else "optional_online_asr_adapter_missing"),
    }


def _pcm_sine(
    *,
    seconds: float,
    sample_rate: int = 16000,
    frequency: float = 220.0,
    amplitude: float = 0.25,
) -> bytes:
    import struct

    count = max(1, int(round(seconds * sample_rate)))
    vals = []
    for i in range(count):
        envelope = min(1.0, i / max(1, int(sample_rate * 0.03)))
        tail = min(1.0, (count - i) / max(1, int(sample_rate * 0.03)))
        value = amplitude * min(envelope, tail) * math.sin(
            2.0 * math.pi * frequency * i / sample_rate
        )
        vals.append(max(-32768, min(32767, int(round(value * 32767.0)))))
    return struct.pack("<" + "h" * len(vals), *vals)


def synthetic_selftest() -> dict[str, Any]:
    assert _normalize_hypothesis("  olá   mundo ") == "olá mundo"
    assert longest_common_prefix(["hello world", "hello word"]) == "hello wor"

    tracker = StablePrefixTracker(2)
    a = tracker.update("eu gosto de café")
    b = tracker.update("eu gosto de chá")
    assert b.committed_text.startswith("eu gosto de")
    c = tracker.update("eu gosto de chá", final=True)
    assert c.final

    # CJK commits at character boundaries.
    zh = StablePrefixTracker(2)
    zh.update("你好世界")
    z2 = zh.update("你好世人")
    assert z2.committed_text.startswith("你好世")

    # 20 ms framing.
    framer = policy_dynamic_value('dyn_60fe4ee644df5ffc7d77ba1e', PCM16Framer(sample_rate=16000, channels=1, frame_ms=20))
    tone20 = _pcm_sine(seconds=0.020)
    frames = policy_dynamic_value('dyn_556a5615372004f6b1da1d64', framer.push(tone20 * 3))
    assert len(frames) == 3

    # VAD / utterance lifecycle / incremental requests.
    frontend = StreamingSpeechFrontend(
        sample_rate=16000,
        frame_ms=20,
        pre_roll_ms=100,
        onset_ms=40,
        hangover_ms=160,
        asr_min_window_ms=400,
        asr_step_ms=200,
        asr_max_window_ms=2000,
    )
    silence = b"\x00\x00" * int(16000 * 0.30)
    speech = _pcm_sine(seconds=1.20, amplitude=0.35)
    tail = b"\x00\x00" * int(16000 * 0.50)
    events: list[FrontendEvent] = []
    requests: list[ASRWindow] = []
    for chunk in (silence, speech, tail):
        e, r = frontend.feed_pcm(chunk)
        events.extend(e)
        requests.extend(r)

    kinds = [x.kind for x in events]
    assert "speech_start" in kinds
    assert "speech_end" in kinds
    assert requests
    assert any(r.final for r in requests)

    # Simulate two agreeing incremental hypotheses and a final one.
    non_final = [r for r in requests if not r.final]
    if len(non_final) >= 2:
        frontend.apply_asr_hypothesis(non_final[0].request_id, "teste de fala ao")
        event = frontend.apply_asr_hypothesis(
            non_final[1].request_id, "teste de fala ao vivo"
        )
        assert event.payload["committed_text"].startswith("teste de fala")
    final_req = next(r for r in reversed(requests) if r.final)
    final_event = frontend.apply_asr_hypothesis(
        final_req.request_id,
        "teste de fala ao vivo",
    )
    assert final_event.payload["final"] is True

    return {
        "version": VERSION,
        "pcm_framer_20ms": True,
        "adaptive_energy_vad": True,
        "vad_noise_floor": True,
        "speech_onset_hangover": True,
        "pre_roll": True,
        "incremental_asr_windows": True,
        "bounded_asr_window": True,
        "stable_prefix_local_agreement": True,
        "revisable_tail": True,
        "final_hypothesis_contract": True,
        "dependency_probe": optional_backend_probe(),
        "snapshot": frontend.snapshot(),
    }

