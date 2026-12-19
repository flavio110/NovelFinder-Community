"""CPU-only, offline, non-approving VAD evidence for suspicious source captions.

Silero VAD indicates speech-like activity; it cannot identify spoken Chinese,
distinguish every sound effect from speech, or authorize any caption edits.
"""
from __future__ import annotations

from hashlib import sha256
from importlib import metadata
from pathlib import Path
import math
import json

import numpy as np
import soundfile as sf

PROTOCOL = "caption_offline_speech_activity_triage_v1"
SAMPLE_RATE = 16000
FRAME_SAMPLES = 512
WINDOW_TOLERANCE_S = 0.04


def _sha_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _rms_dbfs(samples: np.ndarray) -> float | None:
    if not len(samples):
        return None
    value = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    return round(20.0 * math.log10(max(1.0e-9, value)), 1)


def _duration_overlap(a: float, b: float, windows: list[dict]) -> float:
    return sum(max(0.0, min(b, float(window["end"])) - max(a, float(window["start"])))
               for window in windows)


def _verify_cue(item: dict, audio_duration: float) -> tuple[float, float, float]:
    cue = item.get("source_span")
    excerpt = item.get("audio_excerpt_span")
    if (not isinstance(cue, list) or len(cue) != 2 or
            not isinstance(excerpt, list) or len(excerpt) != 2):
        raise ValueError("VAD_MISSING_TIMING_EVIDENCE")
    try:
        cs, ce, es, ee = map(float, (*cue, *excerpt))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("VAD_INVALID_TIMES") from exc
    if (not all(map(math.isfinite, (cs, ce, es, ee))) or
            es < 0 or ce <= cs or ee <= es or cs < es or ce > ee):
        raise ValueError("VAD_CUE_OUTSIDE_AUDIO")
    if abs((ee - es) - audio_duration) > WINDOW_TOLERANCE_S:
        raise ValueError("VAD_AUDIO_WINDOW_LENGTH_MISMATCH")
    return cs - es, ce - es, es


def _model_from_local_package():
    import silero_vad
    import torch

    # Only the model distributed inside this already-installed Python package
    # is allowed. Never use torch.hub, download a model or invoke GPU.
    model_path = Path(silero_vad.__file__).parent / "data" / "silero_vad.jit"
    if not model_path.is_file():
        raise RuntimeError("VAD_OFFLINE_MODEL_NOT_INSTALLED")
    torch.set_num_threads(1)
    model = silero_vad.load_silero_vad(onnx=False)
    model.eval()
    return model, torch, silero_vad, {
        "package_version": metadata.version("silero-vad"),
        "jit_sha256": _sha_file(model_path),
        "model_backend": "bundled_local_jit_cpu",
    }


def analyze_one(item: dict, *, folder: Path, model, torch, silero_vad) -> dict:
    try:
        sid = int(item["segment_id"])
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError("VAD_INVALID_SEGMENT_ID") from exc
    if sid <= 0:
        raise ValueError("VAD_INVALID_SEGMENT_ID")
    audio_dir = (folder / "audio").resolve()
    wav = (audio_dir / f"source_segment_{sid}.wav").resolve()
    if not wav.is_relative_to(audio_dir) or not wav.is_file():
        raise ValueError(f"VAD_SOURCE_AUDIO_MISSING_{sid}")
    expected = item.get("audio_excerpt_sha256")
    if not isinstance(expected, str) or len(expected) != 64 or _sha_file(wav) != expected:
        raise ValueError(f"VAD_AUDIO_SHA_MISMATCH_{sid}")
    samples, sr = sf.read(str(wav),dtype="float32",always_2d=True)
    if sr != SAMPLE_RATE or not 1 <= samples.shape[1] <= 2:
        raise ValueError(f"VAD_INVALID_AUDIO_FORMAT_{sid}")
    signal = samples.mean(axis=1).astype(np.float32)
    if not len(signal) or not np.isfinite(signal).all():
        raise ValueError(f"VAD_INVALID_AUDIO_SAMPLES_{sid}")
    seconds = len(signal) / sr
    a,b,origin = _verify_cue(item,seconds)
    voice = torch.from_numpy(signal.copy())
    model.reset_states()
    with torch.inference_mode():
        speech = silero_vad.get_speech_timestamps(
            voice,model,sampling_rate=sr,threshold=.5,
            min_speech_duration_ms=96,min_silence_duration_ms=96,
            speech_pad_ms=0,return_seconds=True,
        )
    speech = [{"start":round(float(x["start"]),3),
               "end":round(float(x["end"]),3)} for x in speech]
    model.reset_states()
    probabilities=[]
    with torch.inference_mode():
        for offset in range(0,len(signal),FRAME_SAMPLES):
            frame=signal[offset:offset+FRAME_SAMPLES]
            if len(frame)<FRAME_SAMPLES:
                frame=np.pad(frame,(0,FRAME_SAMPLES-len(frame)))
            probabilities.append(float(model(torch.from_numpy(frame),sr).item()))
    cue_indices=[i for i in range(len(probabilities))
                 if a <= (i+.5)*FRAME_SAMPLES/sr < b]
    if not cue_indices:
        cue_indices=[min(range(len(probabilities)),
                         key=lambda i:abs((i+.5)*FRAME_SAMPLES/sr-(a+b)/2))]
    cue_prob=[probabilities[i] for i in cue_indices]
    cue_signal=signal[max(0,int(round(a*sr))):min(len(signal),int(round(b*sr)))]
    cue_db=_rms_dbfs(cue_signal)
    overlap=min(max(0.0,b-a),_duration_overlap(a,b,speech))
    share=round(overlap/max(0.0001,b-a),3)
    if cue_db is not None and cue_db < -60:
        level="very_low_signal_in_caption_window"
    elif overlap > .02:
        level="speech_like_activity_overlaps_caption_not_verified_speech"
    else:
        level="speech_not_confidently_detected_in_caption_window"
    return {
        "segment_id":sid,
        "source_caption_unchanged":item["source_caption_unchanged"],
        "audio_excerpt_sha256":expected,
        "cue_span_seconds":item["source_span"],
        "audio_excerpt_span_seconds":item["audio_excerpt_span"],
        "cue_duration_seconds":round(b-a,3),
        "cue_rms_dbfs":cue_db,
        "context_rms_dbfs":_rms_dbfs(signal),
        "cue_speech_probability_mean":round(float(np.mean(cue_prob)),3),
        "cue_speech_probability_max":round(max(cue_prob),3),
        "speech_overlap_seconds":round(overlap,3),
        "speech_overlap_fraction":share,
        "context_speech_intervals_absolute":[
            {"start":round(origin+x["start"],3),"end":round(origin+x["end"],3)}
            for x in speech
        ],
        "context_speech_intervals_local":speech,
        "signal_interpretation":level,
        "needs_human_audio_review":True,
        "visual_numbers_not_classified_as_speech":True,
        "automatic_caption_replacement_allowed":False,
        "dubbing_authorized":False,
    }


def analyze_batch(proposals_file: Path) -> dict:
    file = Path(proposals_file).resolve()
    proposals = json.loads(file.read_text(encoding="utf-8-sig"))
    if (not isinstance(proposals,dict) or
            proposals.get("protocol")!="caption_source_human_repair_proposals_v1"):
        raise ValueError("VAD_INVALID_SOURCE_PROPOSALS")
    items=proposals.get("proposals")
    if not isinstance(items,list) or not items:
        raise ValueError("VAD_NO_PROPOSALS")
    folder=file.parent.resolve()
    model,torch,silero_vad,model_identity = _model_from_local_package()
    reports=[]
    seen=set()
    for item in items:
        sid=int(item["segment_id"])
        if sid in seen:
            raise ValueError("VAD_DUPLICATE_SEGMENT")
        seen.add(sid)
        reports.append(analyze_one(item,folder=folder,model=model,
                                  torch=torch,silero_vad=silero_vad))
    return {
        "protocol":PROTOCOL,
        "project_id":proposals["project_id"],
        "proposal_sha256":_sha_file(file),
        "source_sha256":proposals["original_transcript_sha256"],
        "source_video_fingerprint":proposals["source_video_sampled_fingerprint"],
        "model":model_identity,
        "status":"technical_evidence_only_pending_human_review",
        "speech_detection_is_not_transcription":True,
        "speech_detection_cannot_classify_visual_text":True,
        "human_audio_review_complete":False,
        "production_modified":False,
        "checkpoints_modified":False,
        "automatic_approval_allowed":False,
        "automatic_caption_replacement_allowed":False,
        "dubbing_authorized":False,
        "publication_authorized":False,
        "segments":reports,
    }
