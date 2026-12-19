"""Read-only, fail-closed display of offline Silero VAD evidence.

The report is informational and cannot approve spoken text, timing, translation,
dubbing or publication. Importing this reader never loads Torch or the model.
"""
from __future__ import annotations

from hashlib import sha256
import json
import math
from pathlib import Path

PROTOCOL = "caption_offline_speech_activity_triage_v1"
REPORT_FILENAME = "speech_activity_triage_v1.json"
MAX_REPORT_BYTES = 512_000
MAX_WAV_BYTES = 8 * 1024 * 1024


def _sha_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as src:
        while chunk := src.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _valid_sha(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(
        ch in "0123456789abcdef" for ch in value
    )


def _number(value: object, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool):
        raise ValueError("VAD_REPORT_NON_NUMERIC")
    try:
        parsed = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("VAD_REPORT_NON_NUMERIC") from exc
    if not math.isfinite(parsed) or not minimum <= parsed <= maximum:
        raise ValueError("VAD_REPORT_NUMBER_OUT_OF_RANGE")
    return parsed


def _same_interval(actual: object, expected: list[float]) -> bool:
    if not isinstance(actual, list) or len(actual) != 2:
        return False
    try:
        return all(abs(_number(a, minimum=0, maximum=100_000)
                       - _number(b, minimum=0, maximum=100_000)) <= .002
                   for a, b in zip(actual, expected))
    except ValueError:
        return False


def load_verified_speech_activity(bundle: dict) -> dict | None:
    """Verify a previously generated technical report against current evidence.

    Returns None when no report exists, otherwise rejects incomplete/stale
    material. No inference or side effects are performed here.
    """
    root = Path(bundle["review_folder"]).resolve()
    learning = (Path(bundle["data_dir"]).resolve() / "learning").resolve()
    if not root.is_relative_to(learning):
        raise ValueError("VAD_REPORT_OUTSIDE_LEARNING")
    report_path = root / REPORT_FILENAME
    if not report_path.exists() and not report_path.is_symlink():
        return None
    if (report_path.is_symlink() or not report_path.is_file()
            or not 0 < report_path.stat().st_size <= MAX_REPORT_BYTES):
        raise ValueError("VAD_REPORT_INVALID_FILE")
    try:
        raw = report_path.read_bytes()
        report = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise ValueError("VAD_REPORT_UNREADABLE") from exc
    if not isinstance(report, dict):
        raise ValueError("VAD_REPORT_INVALID_STRUCTURE")
    if (report.get("protocol") != PROTOCOL
            or report.get("project_id") != bundle["video_id"]
            or report.get("proposal_sha256") != bundle["proposal_sha256"]
            or report.get("source_sha256") != bundle["source_sha256"]
            or report.get("source_video_fingerprint") != bundle["source_video_fingerprint"]
            or report.get("status") != "technical_evidence_only_pending_human_review"
            or any(report.get(k) is not False for k in (
                "human_audio_review_complete", "production_modified",
                "checkpoints_modified", "automatic_approval_allowed",
                "automatic_caption_replacement_allowed",
                "dubbing_authorized", "publication_authorized"
            ))
            or report.get("speech_detection_is_not_transcription") is not True
            or report.get("speech_detection_cannot_classify_visual_text") is not True):
        raise ValueError("VAD_REPORT_STALE_OR_UNSAFE")
    model = report.get("model")
    if (not isinstance(model, dict)
            or model.get("model_backend") != "bundled_local_jit_cpu"
            or not _valid_sha(model.get("jit_sha256"))
            or not str(model.get("package_version") or "")):
        raise ValueError("VAD_REPORT_MODEL_IDENTITY_INVALID")
    proposal = root / "manual_source_caption_proposals.json"
    if not proposal.is_file() or proposal.is_symlink() or (
            _sha_file(proposal) != bundle["proposal_sha256"]):
        raise ValueError("VAD_REPORT_SOURCE_PROPOSAL_CHANGED")
    segments = bundle.get("segments")
    rows = report.get("segments")
    if (not isinstance(segments, list) or not segments
            or not isinstance(rows, list) or len(rows) != len(segments)):
        raise ValueError("VAD_REPORT_MISSING_OR_EXTRA_SEGMENTS")
    expected = {int(item["id"]): item for item in segments}
    if len(expected) != len(segments):
        raise ValueError("VAD_REPORT_DUPLICATE_BUNDLE")
    selected = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("VAD_REPORT_BAD_ROW")
        try:
            sid = int(row["segment_id"])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("VAD_REPORT_INVALID_ID") from exc
        if sid not in expected or sid in selected:
            raise ValueError("VAD_REPORT_ID_MISMATCH")
        item = expected[sid]
        if (row.get("source_caption_unchanged") != item["source"]
                or not _same_interval(row.get("cue_span_seconds"),
                                      [item["start"], item["end"]])
                or not _same_interval(row.get("audio_excerpt_span_seconds"),
                                      item["audio_excerpt_span"])
                or row.get("audio_excerpt_sha256") != item["audio_excerpt_sha256"]
                or row.get("needs_human_audio_review") is not True
                or row.get("visual_numbers_not_classified_as_speech") is not True
                or row.get("automatic_caption_replacement_allowed") is not False
                or row.get("dubbing_authorized") is not False
                or row.get("signal_interpretation") not in {
                    "very_low_signal_in_caption_window",
                    "speech_like_activity_overlaps_caption_not_verified_speech",
                    "speech_not_confidently_detected_in_caption_window",
                }):
            raise ValueError(f"VAD_REPORT_STALE_SEGMENT_{sid}")
        duration = _number(row.get("cue_duration_seconds"),
                           minimum=.001, maximum=7200)
        if abs(duration - (item["end"] - item["start"])) > .002:
            raise ValueError(f"VAD_REPORT_CHANGED_DURATION_{sid}")
        _number(row.get("cue_speech_probability_mean"), minimum=0, maximum=1)
        _number(row.get("cue_speech_probability_max"), minimum=0, maximum=1)
        _number(row.get("speech_overlap_seconds"), minimum=0,
                maximum=duration + .002)
        _number(row.get("speech_overlap_fraction"), minimum=0, maximum=1)
        for key in ("cue_rms_dbfs", "context_rms_dbfs"):
            if row.get(key) is not None:
                _number(row[key], minimum=-200, maximum=20)
        absolute = row.get("context_speech_intervals_absolute")
        if not isinstance(absolute, list) or len(absolute) > 300:
            raise ValueError("VAD_REPORT_INTERVALS_INVALID")
        previous_end = -1.0
        for window in absolute:
            if not isinstance(window, dict):
                raise ValueError("VAD_REPORT_INTERVALS_INVALID")
            start = _number(window.get("start"), minimum=0, maximum=100_000)
            end = _number(window.get("end"), minimum=0, maximum=100_000)
            if (end <= start or start < item["audio_excerpt_span"][0] - .05
                    or end > item["audio_excerpt_span"][1] + .05
                    or start < previous_end - .002):
                raise ValueError("VAD_REPORT_INTERVALS_INVALID")
            previous_end = end
        wav = Path(item["audio_file"]).resolve()
        audio_root = (root / "audio").resolve()
        if (not wav.is_relative_to(audio_root) or not wav.is_file()
                or wav.is_symlink() or not 0 < wav.stat().st_size <= MAX_WAV_BYTES
                or _sha_file(wav) != item["audio_excerpt_sha256"]):
            raise ValueError(f"VAD_REPORT_AUDIO_CHANGED_{sid}")
        selected[sid] = row
    if _sha_file(report_path) != sha256(raw).hexdigest():
        raise ValueError("VAD_REPORT_CHANGED_DURING_READ")
    return {
        "model": model, "by_segment": selected, "protocol": PROTOCOL,
        "report_sha256": sha256(raw).hexdigest(),
    }
