"""Read-only technical evidence for publishing an existing partial dub.

This does not authorize TTS or change any machine-quality flag.  The caller
still owns publication intent, rights, all package hashes and source guards.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


class _EvidenceFailure(ValueError):
    pass


def _need(condition: bool, reason: str) -> None:
    if not condition:
        raise _EvidenceFailure(reason)


def _canonical(value: Any) -> str:
    # Unlike Python equality, this distinguishes false/0 and integer/float IDs.
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def current_partial_dub_evidence(
    manifest: dict[str, Any], language: str, translation: str, video: Path,
) -> dict[str, Any]:
    """Validate the exact existing partial plan, media identity and final mux.

    Uses the native partial-plan/receipt APIs and the same recovery path as
    ``global_media``: recovery receives a *recomputed* silenced-content
    fingerprint, without ``json_path`` (which would compare the full text).
    A bad full-content fingerprint is never ignored or turned into approval.

    During preparation a manifest may contain only ``source_video_path``.
    Declared translation/video paths and hashes, when present, are binding.
    Timing exclusions require still-current native checkpoint evidence; an
    old receipt alone cannot establish them.  The result is a point-in-time
    check, to be used inside the caller's final package/source verification.
    """
    try:
        from novelfinder.services.artifact_recovery import (
            completed_dubbing_mux_evidence, recover_dubbing_artifacts,
        )
        from novelfinder.services.global_media import _partial_sidecar
        from novelfinder.services.translation_semantic_review import (
            PARTIAL_DUBBING_POLICY,
            augment_partial_dubbing_plan_with_timing_exclusions,
            partial_dubbing_content_fingerprint,
            partial_dubbing_plan,
            partial_dubbing_receipt,
            partial_dubbing_timing_exclusions,
        )

        _need(isinstance(manifest, dict), "PARTIAL_MANIFEST_INVALID")
        prefix = {"pt-BR": "portuguese", "en-US": "english"}.get(language)
        _need(prefix is not None, "PARTIAL_LANGUAGE_UNSUPPORTED")
        source_value = manifest.get("source_video_path")
        _need(isinstance(source_value, str) and bool(source_value.strip()), "PARTIAL_SOURCE_MISSING")
        source = Path(source_value)
        translated = Path(translation)
        video = Path(video)
        for path, reason in (
            (source, "PARTIAL_SOURCE_MISSING"),
            (translated, "PARTIAL_TRANSLATION_MISSING"),
            (video, "PARTIAL_VIDEO_MISSING"),
        ):
            _need(path.is_absolute() and path.is_file() and path.stat().st_size > 0, reason)
        for suffix, path in (("translation", translated), ("video", video)):
            declared = manifest.get(f"{prefix}_{suffix}_path")
            if declared:
                _need(Path(str(declared)).resolve() == path.resolve(), "PARTIAL_DECLARED_PATH_MISMATCH")

        translation_sha = _sha256(translated)
        expected_translation = manifest.get(f"{prefix}_translation_sha256")
        if expected_translation is not None:
            _need(expected_translation == translation_sha, "PARTIAL_TRANSLATION_HASH_CHANGED")
        expected_video = manifest.get(f"{prefix}_video_sha256")
        if expected_video is not None:
            _need(expected_video == _sha256(video), "PARTIAL_VIDEO_HASH_CHANGED")

        sidecar = _partial_sidecar(video)
        _need(isinstance(sidecar, dict) and bool(sidecar), "PARTIAL_RECEIPT_MISSING_OR_STALE")
        _need(type(sidecar.get("video_size")) is int and type(sidecar.get("video_mtime_ns")) is int,
              "PARTIAL_VIDEO_STAT_INVALID")
        frozen_sidecar = _canonical(sidecar)
        receipt = sidecar.get("receipt")
        _need(isinstance(receipt, dict), "PARTIAL_RECEIPT_INVALID")

        checkpoint = video.parent / f"{source.stem}.{language}.dubbing_checkpoint.json"

        def current_plan() -> dict[str, Any]:
            result = partial_dubbing_plan(
                translated, expected_sha256=translation_sha, target_language=language,
            )
            _need(isinstance(result, dict) and result.get("ok") is True, "PARTIAL_PLAN_NOT_CURRENT")
            _need(result.get("policy") == PARTIAL_DUBBING_POLICY, "PARTIAL_POLICY_CHANGED")
            timing = partial_dubbing_timing_exclusions(result, checkpoint)
            return augment_partial_dubbing_plan_with_timing_exclusions(result, timing) if timing else result

        plan = current_plan()
        expected_receipt = partial_dubbing_receipt(plan)
        # created_at is descriptive. Every other field must equal a fresh,
        # source-verified plan, including all three false quality flags.
        observed_receipt = {key: value for key, value in receipt.items() if key != "created_at"}
        _need(_canonical(observed_receipt) == _canonical(expected_receipt), "PARTIAL_PLAN_RECEIPT_CHANGED")
        _need(type(plan.get("accepted_count")) is int and plan["accepted_count"] > 0,
              "PARTIAL_NO_ACCEPTED_LINES")
        partial_fingerprint = partial_dubbing_content_fingerprint(plan)
        _need(bool(partial_fingerprint), "PARTIAL_CONTENT_FINGERPRINT_UNAVAILABLE")
        _need(sidecar.get("partial_content_fingerprint") == partial_fingerprint,
              "PARTIAL_CONTENT_FINGERPRINT_CHANGED")

        def recover_current() -> dict[str, Any]:
            recovered = recover_dubbing_artifacts(
                output_dir=video.parent, video_path=source, target_language=language,
                translation_artifacts={
                    "translation_content_fingerprint": partial_fingerprint,
                    "target_language": language,
                },
            )
            _need(isinstance(recovered, dict) and bool(recovered), "PARTIAL_DUB_RECOVERY_MISSING")
            _need(recovered.get("requires_regeneration") is False
                  and recovered.get("content_identity_compatible") is True,
                  "PARTIAL_DUB_IDENTITY_CHANGED")
            _need(Path(str(recovered.get("video_path") or "")).resolve() == video.resolve(),
                  "PARTIAL_DUB_PATH_CHANGED")
            return recovered

        recovered = recover_current()
        _need(completed_dubbing_mux_evidence(video.parent, {"video_path": str(video)}).get("ready") is True,
              "PARTIAL_MUX_NOT_READY")
        # No lock is invented here. Detect changes during the native mux check;
        # the publication flow must also retain its final source/package guard.
        _need(_sha256(translated) == translation_sha, "PARTIAL_TRANSLATION_HASH_CHANGED")
        _need(_canonical(_partial_sidecar(video)) == frozen_sidecar, "PARTIAL_RECEIPT_CHANGED_DURING_CHECK")
        if expected_video is not None:
            _need(_sha256(video) == expected_video, "PARTIAL_VIDEO_HASH_CHANGED")
        _need(_canonical(partial_dubbing_receipt(current_plan())) == _canonical(expected_receipt),
              "PARTIAL_PLAN_CHANGED_DURING_CHECK")
        rechecked = recover_current()
        _need(rechecked.get("current_source_video_fingerprint") == recovered.get("current_source_video_fingerprint"),
              "PARTIAL_SOURCE_CHANGED_DURING_CHECK")
        return {
            "ready": True, "reasons": [], "partial_policy": PARTIAL_DUBBING_POLICY,
            "accepted_count": plan["accepted_count"], "excluded_count": plan["excluded_count"],
            "machine_accepted": False, "automatic_quality_accepted": False,
            "automatic_dubbing_authorized": False,
        }
    except _EvidenceFailure as exc:
        return {"ready": False, "reasons": [str(exc)]}
    except Exception:
        # Do not expose paths, private row text or arbitrary exception payloads.
        return {"ready": False, "reasons": ["PARTIAL_EVIDENCE_UNAVAILABLE"]}


__all__ = ["current_partial_dub_evidence"]
