"""Exact-source-bound manual review for suspicious platform-caption speech.

A receipt is authored either by a person who listens to the source audio and
confirms the *original* caption is truly spoken, with timing, or (user decision
of 2026-11-26) automatically, when two cached local Whisper models hear exactly
the caption's numbers and words at its start (caption_source_auto_decision).
An automatic receipt never claims human review. Visual-only/noise/correction-
needed decisions cannot release dubbing.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

REVIEW_SCHEMA_VERSION = 1
SPEECH_DECISION = "confirmed_spoken_caption"


def review_sidecar_path(transcript_path: Path | str) -> Path:
    path = Path(transcript_path)
    return path.with_name("transcript.caption_integrity_review.json")


def anomaly_evidence_sha256(segment: dict[str, Any], flags: list[str]) -> str:
    """Exact id/start/end/text/flags provenance without modifying original."""
    payload = {
        "segment_id": int(segment["id"]),
        "start": float(segment["start"]),
        "end": float(segment["end"]),
        "text": str(segment.get("text") or ""),
        "flags": sorted(str(flag) for flag in flags),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def review_receipt_status(
    *,
    review_path: Path,
    anomalies: list[tuple[dict[str, Any], list[str]]],
    source_fingerprint: str,
    video_fingerprint: str,
) -> dict[str, Any]:
    """Only exact fully witnessed spoken captions can pass this review."""
    base = {
        "verified": False,
        "status": "missing",
        "count": len(anomalies),
        "path": str(review_path),
    }
    if not review_path.is_file():
        rejected, decided_video = _try_automatic_decision(
            review_path=review_path, anomalies=anomalies,
            source_fingerprint=source_fingerprint, video_fingerprint=video_fingerprint,
        )
        if not review_path.is_file():
            return {**base, "status": rejected} if rejected else base
        # The gate only fingerprints the video when a receipt already exists.
        video_fingerprint = video_fingerprint or decided_video
    try:
        receipt = json.loads(review_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError):
        return {**base, "status": "unreadable"}
    if not isinstance(receipt, dict):
        return {**base, "status": "invalid"}
    automatic = receipt.get("decision_mode") == "automatic"
    if automatic:
        from novelfinder.services.caption_source_auto_decision import AUTO_POLICY_VERSION
        if (
            type(receipt.get("schema_version")) is not int
            or receipt["schema_version"] != REVIEW_SCHEMA_VERSION
            or receipt.get("status") != "approved"
            or receipt.get("automatic_policy_version") != AUTO_POLICY_VERSION
            or receipt.get("human_review_acknowledged") is not False
        ):
            return {**base, "status": "not_automatically_approved"}
    elif (
        type(receipt.get("schema_version")) is not int
        or receipt["schema_version"] != REVIEW_SCHEMA_VERSION
        or receipt.get("status") != "approved"
        or receipt.get("human_review_acknowledged") is not True
        or not str(receipt.get("reviewer_confirmation") or "").strip()
    ):
        return {**base, "status": "not_human_approved"}
    if (
        not source_fingerprint or not video_fingerprint
        or receipt.get("source_transcript_fingerprint") != source_fingerprint
        or receipt.get("source_video_fingerprint") != video_fingerprint
    ):
        return {**base, "status": "stale_source_or_video"}
    items = receipt.get("reviewed_segments")
    if not isinstance(items, list):
        return {**base, "status": "no_reviewed_segments"}
    by_id = {}
    for entry in items:
        if not isinstance(entry, dict):
            return {**base, "status": "invalid_review_row"}
        try:
            sid = int(entry["segment_id"])
        except (ValueError, TypeError, KeyError):
            return {**base, "status": "invalid_review_id"}
        if sid <= 0 or sid in by_id:
            return {**base, "status": "duplicate_review_id"}
        by_id[sid] = entry
    required_ids = {int(row["id"]) for row, _ in anomalies}
    if set(by_id) != required_ids:
        return {**base, "status": "incomplete_or_extra_segments"}
    for row, flags in anomalies:
        sid = int(row["id"])
        entry = by_id[sid]
        if entry.get("segment_evidence_sha256") != anomaly_evidence_sha256(row, flags):
            return {**base, "status": "stale_segment_evidence"}
        if entry.get("decision") != SPEECH_DECISION:
            return {**base, "status": "non_speech_or_correction_pending"}
        if automatic:
            from novelfinder.services.caption_source_auto_decision import automatic_evidence_valid
            if (
                entry.get("reviewed_original_text") != str(row.get("text") or "")
                or any(entry.get(key) is not False for key in (
                    "human_audio_checked", "human_text_verified", "human_timing_verified"))
                or not automatic_evidence_valid(row, entry.get("automatic_evidence"))
            ):
                return {**base, "status": "automatic_evidence_invalid"}
            continue
        if (
            entry.get("human_audio_checked") is not True
            or entry.get("human_text_verified") is not True
            or entry.get("human_timing_verified") is not True
            or entry.get("reviewed_original_text") != str(row.get("text") or "")
        ):
            return {**base, "status": "speech_or_timing_not_verified"}
    return {
        **base,
        "verified": True,
        "status": ("all_spoken_captions_automatically_verified" if automatic
                   else "all_spoken_captions_human_verified"),
        "decision_mode": "automatic" if automatic else "human",
        "reviewed_ids": sorted(required_ids),
        "review_receipt_sha256": hashlib.sha256(review_path.read_bytes()).hexdigest(),
    }


def _try_automatic_decision(
    *, review_path: Path, anomalies: list[tuple[dict[str, Any], list[str]]],
    source_fingerprint: str, video_fingerprint: str,
) -> tuple[str, str]:
    """Write an automatic receipt when two local models confirm every caption.

    Returns (rejection status or "", video fingerprint used). A rejection is
    remembered per policy/source/video/evidence, so the ASR is not repeated on
    every dubbing attempt. Never raises: on any failure nothing is approved.
    """
    try:
        return _automatic_decision(
            review_path=review_path, anomalies=anomalies,
            source_fingerprint=source_fingerprint, video_fingerprint=video_fingerprint,
        )
    except Exception:  # the gate stays closed; the plain "missing" status remains
        return "", ""


def _automatic_decision(
    *, review_path: Path, anomalies: list[tuple[dict[str, Any], list[str]]],
    source_fingerprint: str, video_fingerprint: str,
) -> tuple[str, str]:
    import os
    from datetime import datetime, timezone

    switch = str(os.environ.get("NOVELFINDER_CAPTION_AUTO_DECISION") or "1").casefold()
    if switch in ("0", "false", "off"):
        return "", ""
    if "PYTEST_CURRENT_TEST" in os.environ and switch != "force":
        return "", ""  # tests never run the real ASR nor write next to real projects
    media = review_path.parent / "source.mp4"
    if not anomalies or not source_fingerprint or not media.is_file():
        return "", ""
    if not video_fingerprint:
        from novelfinder.services.media_identity import sampled_file_fingerprint
        video_fingerprint = sampled_file_fingerprint(media)
        if not video_fingerprint:
            return "", ""
    from novelfinder.services.caption_source_auto_decision import (
        AUTO_POLICY_VERSION, automatic_receipt, decide_captions,
    )
    from novelfinder.services.safe_io import atomic_write_json

    key = {
        "policy": AUTO_POLICY_VERSION, "source": source_fingerprint, "video": video_fingerprint,
        "evidence": sorted(anomaly_evidence_sha256(row, flags) for row, flags in anomalies),
    }
    rejection_path = review_path.with_name("transcript.caption_integrity_auto_rejection.json")
    try:
        previous = json.loads(rejection_path.read_text(encoding="utf-8-sig"))
        if isinstance(previous, dict) and previous.get("key") == key:
            return "automatic_rejected", video_fingerprint
    except (OSError, ValueError, UnicodeError):
        pass
    decision = decide_captions(media=media, anomalies=anomalies)
    if not decision.get("segments") or decision.get("reason"):
        return "", video_fingerprint  # could not decide: nothing recorded
    now = datetime.now(timezone.utc).isoformat()
    if not decision["accepted"]:
        try:
            atomic_write_json(rejection_path, {"key": key, "decided_at_utc": now,
                                               "decision": decision}, indent=2)
        except OSError:
            pass  # still rejected; only the memory of it was not saved
        return "automatic_rejected", video_fingerprint
    receipt = automatic_receipt(
        decision=decision, anomalies=anomalies, source_fingerprint=source_fingerprint,
        video_fingerprint=video_fingerprint, decided_at=now,
    )
    try:  # exclusive create: a receipt saved meanwhile (e.g. by a person) is kept
        with review_path.open("x", encoding="utf-8") as handle:
            json.dump(receipt, handle, ensure_ascii=False, indent=2)
    except FileExistsError:
        pass
    return "", video_fingerprint


def blank_review_template(
    *,
    anomalies: list[tuple[dict[str, Any], list[str]]],
    source_fingerprint: str,
    video_fingerprint: str,
) -> dict[str, Any]:
    """Create a non-approving template for the user's audio review workflow."""
    return {
        "schema_version": REVIEW_SCHEMA_VERSION,
        "status": "pending_review",
        "human_review_acknowledged": False,
        "reviewer_confirmation": "",
        "source_transcript_fingerprint": source_fingerprint,
        "source_video_fingerprint": video_fingerprint,
        "reviewed_segments": [
            {
                "segment_id": int(row["id"]),
                "segment_evidence_sha256": anomaly_evidence_sha256(row, flags),
                "decision": "unresolved",
                "human_audio_checked": False,
                "human_text_verified": False,
                "human_timing_verified": False,
                "reviewed_original_text": "",
                "notes": "",
            }
            for row, flags in anomalies
        ],
    }
