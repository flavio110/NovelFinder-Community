from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import argparse
import json
import os
from pathlib import Path
import wave


VERSION = "1.0.1-rc1-voice-foundation-3"


def _emit(**data):
    data.setdefault("version", VERSION)
    print(json.dumps(data, ensure_ascii=False))


def _voice_cache() -> Path:
    configured = str(os.getenv("NOVELFINDER_VOICE_CACHE_DIR") or "").strip()
    if configured:
        base = Path(configured)
    elif os.name == "nt":
        drive = str(os.getenv("SystemDrive") or "C:").rstrip("\\/")
        base = Path(drive + r"\NFTemp\cache")
    else:
        base = Path.home() / ".cache" / "novelfinder" / "voice"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _pcm_to_float(raw, sample_width: int):
    """Decode raw PCM bytes to a 1-D float32 array in [-1, 1]."""
    import numpy as np

    if sample_width == 1:
        return (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    if sample_width == 2:
        return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if sample_width == 3:
        data = np.frombuffer(raw, dtype=np.uint8)
        if len(data) % 3:
            raise RuntimeError("invalid_pcm24_length")
        triples = data.reshape(-1, 3).astype(np.int32)
        signed = triples[:, 0] | (triples[:, 1] << 8) | (triples[:, 2] << 16)
        signed = np.where(signed & 0x800000, signed - 0x1000000, signed)
        return signed.astype(np.float32) / 8388608.0
    if sample_width == 4:
        return np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    raise RuntimeError(f"unsupported_sample_width:{sample_width}")


def _load_pcm_wave(path: Path):
    """Load PCM WAV without TorchCodec, FFmpeg or torchaudio backends."""

    import torch

    with wave.open(str(path), "rb") as stream:
        channels = int(stream.getnchannels())
        sample_width = int(stream.getsampwidth())
        sample_rate = int(stream.getframerate())
        frame_count = policy_dynamic_value('dyn_124cb159eac8f7e009c59e97', int(stream.getnframes()))
        compression = str(stream.getcomptype() or "NONE")
        if compression != "NONE":
            raise RuntimeError(f"unsupported_wave_compression:{compression}")
        raw = stream.readframes(frame_count)

    values = _pcm_to_float(raw, sample_width)

    if channels < 1 or values.size % channels:
        raise RuntimeError("invalid_channel_layout")
    matrix = values.reshape(-1, channels).T.copy()
    waveform = torch.from_numpy(matrix).float()
    return waveform, sample_rate


def _load_pcm_range(path: Path, start_seconds: float, end_seconds: float):
    """Decode only ``[start, end)`` from a PCM WAV.

    Diarization asks for at most 12 short ranges per speaker; loading the whole
    program (hundreds of MB for a long video) just to slice a few seconds is the
    largest avoidable allocation in the ECAPA path.
    """
    import numpy as np

    with wave.open(str(path), "rb") as stream:
        channels = int(stream.getnchannels())
        sample_width = int(stream.getsampwidth())
        sample_rate = int(stream.getframerate())
        compression = str(stream.getcomptype() or "NONE")
        if compression != "NONE":
            raise RuntimeError(f"unsupported_wave_compression:{compression}")
        total_frames = int(stream.getnframes())
        begin = max(0, min(total_frames, int(float(start_seconds) * sample_rate)))
        finish = max(begin, min(total_frames, int(float(end_seconds) * sample_rate)))
        stream.setpos(begin)
        raw = stream.readframes(finish - begin)

    values = _pcm_to_float(raw, sample_width)
    if channels < 1 or values.size % channels:
        raise RuntimeError("invalid_channel_layout")
    return values.reshape(-1, channels).T, sample_rate


def _load_group_waveform(path: Path, ranges):
    """Load and concatenate only the requested ranges of one speaker."""
    import numpy as np
    import torch

    parts = []
    rate = 0
    for start, end in list(ranges or [])[:12]:
        matrix, current_rate = _load_pcm_range(path, float(start), float(end))
        if rate and current_rate != rate:
            raise RuntimeError("sample_rate_changed_between_ranges")
        rate = current_rate
        if matrix.shape[-1] >= int(rate * 0.35):
            parts.append(matrix)
    if not parts:
        return None, rate
    return torch.from_numpy(np.concatenate(parts, axis=1)).float(), rate


def _mono(waveform):
    return waveform.mean(dim=0, keepdim=True) if waveform.shape[0] > 1 else waveform


def _resample(waveform, source_rate: int, target_rate: int = 16000):
    if int(source_rate) == int(target_rate):
        return waveform
    import torch.nn.functional as functional

    source_frames = policy_dynamic_value('dyn_bf5ca303f8e19f2685edb9d4', int(waveform.shape[-1]))
    target_frames = policy_dynamic_value('dyn_9497cb7c10ecdad711b7f505', max(1, int(round(source_frames * float(target_rate) / float(source_rate)))))
    return functional.interpolate(
        waveform.unsqueeze(0),
        size=target_frames,
        mode="linear",
        align_corners=False,
    ).squeeze(0)


def _device(torch_module) -> str:
    requested = str(os.getenv("NOVELFINDER_VOICE_DEVICE") or "auto").strip().casefold()
    if requested == "cpu":
        return "cpu"
    if requested == "cuda":
        return "cuda" if torch_module.cuda.is_available() else "cpu"
    return "cuda" if torch_module.cuda.is_available() else "cpu"


def _classifier(device: str):
    from speechbrain.inference.speaker import EncoderClassifier

    source = str(
        os.getenv("NOVELFINDER_ECAPA_SOURCE")
        or "speechbrain/spkrec-ecapa-voxceleb"
    ).strip()
    savedir = _voice_cache() / "ecapa"
    savedir.mkdir(parents=True, exist_ok=True)
    return EncoderClassifier.from_hparams(
        source=source,
        savedir=str(savedir),
        run_opts={"device": device},
    )


def _encode_with_fallback(waveform):
    import torch

    selected = _device(torch)
    attempted = [selected]
    try:
        classifier = _classifier(selected)
        with torch.inference_mode():
            vector = classifier.encode_batch(waveform).squeeze().detach().cpu().float().tolist()
        return vector, selected, attempted
    except Exception as first_error:
        if selected != "cuda":
            raise
        attempted.append("cpu")
        try:
            torch.cuda.empty_cache()
        except Exception:
            pass
        try:
            classifier = _classifier("cpu")
            with torch.inference_mode():
                vector = classifier.encode_batch(waveform.cpu()).squeeze().detach().cpu().float().tolist()
            return vector, "cpu", attempted
        except Exception as second_error:
            raise RuntimeError(
                f"ecapa_cuda_failed:{type(first_error).__name__}:{first_error}; "
                f"ecapa_cpu_failed:{type(second_error).__name__}:{second_error}"
            ) from second_error


def embed(path: Path, ranges_json: str) -> int:
    import torch

    waveform, sample_rate = _load_pcm_wave(path)
    waveform = _mono(waveform)
    try:
        ranges = json.loads(ranges_json or "[]")
    except Exception:
        ranges = []
    chunks = []
    for start, end in ranges[:12]:
        begin = max(0, int(float(start) * sample_rate))
        finish = min(waveform.shape[-1], int(float(end) * sample_rate))
        if finish - begin >= int(sample_rate * 0.35):
            chunks.append(waveform[:, begin:finish])
    if chunks:
        waveform = torch.cat(chunks, dim=-1)
    if waveform.shape[-1] > sample_rate * 30:
        waveform = waveform[:, : sample_rate * 30]
    waveform = _resample(waveform, sample_rate, 16000)
    vector, used_device, attempted_devices = _encode_with_fallback(waveform)
    _emit(
        ok=True,
        engine="speechbrain_ecapa",
        sample_rate=16000,
        dimensions=len(vector),
        embedding=[round(float(value), 7) for value in vector],
        device=used_device,
        attempted_devices=attempted_devices,
        decoder="stdlib_wave_pcm",
        torchcodec_used=False,
    )
    return 0


def embed_groups(path: Path, groups_json: str) -> int:
    import torch

    groups = json.loads(groups_json or "{}")
    selected_device = _device(torch)
    attempted_devices = [selected_device]
    try:
        classifier = _classifier(selected_device)
    except Exception as first_error:
        if selected_device != "cuda":
            raise
        attempted_devices.append("cpu")
        selected_device = "cpu"
        classifier = _classifier("cpu")

    sample_rate = 16000
    result = {}
    try:
        with torch.inference_mode():
            for key, ranges in groups.items():
                waveform, source_rate = _load_group_waveform(path, ranges)
                if waveform is None:
                    continue
                sample = _resample(_mono(waveform), source_rate, sample_rate)
                sample = sample[:, : sample_rate * 30]
                if selected_device == "cpu":
                    sample = sample.cpu()
                vector = classifier.encode_batch(sample).squeeze().detach().cpu().float().tolist()
                result[str(key)] = [round(float(value), 7) for value in vector]
    except Exception as first_error:
        if selected_device != "cuda":
            raise
        attempted_devices.append("cpu")
        try:
            torch.cuda.empty_cache()
        except Exception:
            pass
        classifier = _classifier("cpu")
        selected_device = "cpu"
        result = {}
        with torch.inference_mode():
            for key, ranges in groups.items():
                waveform, source_rate = _load_group_waveform(path, ranges)
                if waveform is None:
                    continue
                sample = _resample(_mono(waveform), source_rate, sample_rate)
                sample = sample[:, : sample_rate * 30].cpu()
                vector = classifier.encode_batch(sample).squeeze().detach().cpu().float().tolist()
                result[str(key)] = [round(float(value), 7) for value in vector]
    _emit(
        ok=True,
        engine="speechbrain_ecapa",
        embeddings=result,
        sample_rate=sample_rate,
        device=selected_device,
        attempted_devices=attempted_devices,
        decoder="stdlib_wave_pcm",
        torchcodec_used=False,
    )
    return 0


def enhance(inp: Path, out: Path) -> int:
    from df.enhance import enhance as df_enhance, init_df, load_audio, save_audio

    model, df_state, _ = init_df()
    audio, _ = load_audio(str(inp), sr=df_state.sr())
    enhanced = df_enhance(model, df_state, audio)
    out.parent.mkdir(parents=True, exist_ok=True)
    save_audio(str(out), enhanced, df_state.sr())
    _emit(
        ok=True,
        engine="deepfilternet",
        output=str(out),
        sample_rate=int(df_state.sr()),
    )
    return 0


def _load_pyannote_pipeline(model: str, token: str):
    from pyannote.audio import Pipeline

    kwargs = {}
    if token:
        kwargs["token"] = token
    return Pipeline.from_pretrained(model, **kwargs)


def diarize(inp: Path, token: str = "", max_speakers: int = 8) -> int:
    """Run Pyannote with an in-memory PCM waveform, bypassing TorchCodec."""

    import torch

    model = str(
        os.getenv("NOVELFINDER_PYANNOTE_MODEL")
        or "pyannote/speaker-diarization-community-1"
    ).strip()
    waveform, sample_rate = _load_pcm_wave(inp)
    waveform = _mono(waveform)
    source = {"waveform": waveform, "sample_rate": int(sample_rate)}
    run_kwargs = {}
    if int(max_speakers or 0) > 0:
        run_kwargs["max_speakers"] = int(max_speakers)

    selected_device = _device(torch)
    attempted_devices = [selected_device]
    pipeline = _load_pyannote_pipeline(model, token)
    if selected_device == "cuda":
        try:
            pipeline.to(torch.device("cuda"))
        except Exception:
            selected_device = "cpu"
            attempted_devices.append("cpu")
    try:
        output = pipeline(source, **run_kwargs)
    except Exception as first_error:
        if selected_device != "cuda":
            raise
        attempted_devices.append("cpu")
        try:
            torch.cuda.empty_cache()
        except Exception:
            pass
        pipeline = _load_pyannote_pipeline(model, token)
        try:
            pipeline.to(torch.device("cpu"))
        except Exception:
            pass
        selected_device = "cpu"
        try:
            output = pipeline({"waveform": waveform.cpu(), "sample_rate": int(sample_rate)}, **run_kwargs)
        except Exception as second_error:
            raise RuntimeError(
                f"pyannote_cuda_failed:{type(first_error).__name__}:{first_error}; "
                f"pyannote_cpu_failed:{type(second_error).__name__}:{second_error}"
            ) from second_error

    annotation = (
        getattr(output, "exclusive_speaker_diarization", None)
        or getattr(output, "speaker_diarization", None)
        or output
    )
    turns = []
    if hasattr(annotation, "itertracks"):
        for turn, _, speaker in annotation.itertracks(yield_label=True):
            turns.append(
                {
                    "start": round(float(turn.start), 4),
                    "end": round(float(turn.end), 4),
                    "speaker": str(speaker),
                }
            )
    else:
        for item in annotation:
            if len(item) == 2:
                turn, speaker = item
            else:
                turn, _, speaker = item
            turns.append(
                {
                    "start": round(float(turn.start), 4),
                    "end": round(float(turn.end), 4),
                    "speaker": str(speaker),
                }
            )

    speakers = sorted({str(item["speaker"]) for item in turns})
    _emit(
        ok=True,
        engine="pyannote_community_1",
        model=model,
        speaker_count=len(speakers),
        speakers=speakers,
        turn_count=len(turns),
        turns=turns,
        cuda=selected_device == "cuda",
        device=selected_device,
        attempted_devices=attempted_devices,
        exclusive=bool(getattr(output, "exclusive_speaker_diarization", None) is not None),
        decoder="stdlib_wave_pcm",
        torchcodec_used=False,
        sample_rate=int(sample_rate),
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="cmd", required=True)
    embed_parser = subparsers.add_parser("embed")
    embed_parser.add_argument("--input", required=True)
    embed_parser.add_argument("--ranges", default="[]")
    groups_parser = subparsers.add_parser("embed-groups")
    groups_parser.add_argument("--input", required=True)
    groups_parser.add_argument("--groups", default="{}")
    enhance_parser = subparsers.add_parser("enhance")
    enhance_parser.add_argument("--input", required=True)
    enhance_parser.add_argument("--output", required=True)
    diarize_parser = subparsers.add_parser("diarize")
    diarize_parser.add_argument("--input", required=True)
    diarize_parser.add_argument("--token", default="")
    diarize_parser.add_argument("--max-speakers", type=int, default=8)
    arguments = parser.parse_args()
    try:
        if arguments.cmd == "embed":
            return embed(Path(arguments.input), arguments.ranges)
        if arguments.cmd == "embed-groups":
            return embed_groups(Path(arguments.input), arguments.groups)
        if arguments.cmd == "diarize":
            return diarize(Path(arguments.input), arguments.token, arguments.max_speakers)
        return enhance(Path(arguments.input), Path(arguments.output))
    except Exception as exc:
        _emit(ok=False, error=f"{type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
