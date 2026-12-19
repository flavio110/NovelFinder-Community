"""Pre-publication checks for translation/subtitle and dubbing version bindings."""
from __future__ import annotations
import hashlib
from pathlib import Path
from typing import Any


def file_sha256(path: Path) -> str:
    """Return a stable content fingerprint for a publication artifact."""
    sha = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


# Only these modes upload the dubbed videos themselves; every other mode
# sends the original video, metadata and subtitles.
DUBBED_VIDEO_UPLOAD_MODES = frozenset({"separate2", "separate3", "separate_accepted"})


def _is_current_approved_dub(manifest: dict[str, Any], language: str, translation: str, video: Path) -> bool:
    """True when ``video`` is, on its own evidence, the approved dub of the
    bound translation and the package's source video: the dub recovered for
    that translation is this same file, needs no regeneration, has a
    compatible content identity, and its completed-mux proof is ready.
    Anything not proven here still blocks.
    """
    source = str(manifest.get("source_video_path") or "").strip()
    if not source or not Path(source).is_file() or not Path(video).is_file():
        return False
    try:
        from novelfinder.services.artifact_recovery import (
            completed_dubbing_mux_evidence, recover_dubbing_artifacts,
        )

        recovered = recover_dubbing_artifacts(
            output_dir=Path(video).parent, video_path=Path(source), target_language=language,
            translation_artifacts={"json_path": translation, "target_language": language},
        )
        if not recovered or recovered.get("requires_regeneration"):
            return False
        if not recovered.get("content_identity_compatible"):
            return False
        if Path(str(recovered.get("video_path") or "")).resolve() != Path(video).resolve():
            return False
        return bool(completed_dubbing_mux_evidence(Path(video).parent, {"video_path": str(video)}).get("ready"))
    except Exception:
        return False


def _is_current_partial_dub(manifest: dict[str, Any], language: str, translation: str, video: Path) -> bool:
    try:
        from novelfinder.services.publication_partial_media import current_partial_dub_evidence
        return current_partial_dub_evidence(manifest, language, translation, Path(video)).get("ready") is True
    except Exception:
        return False


def publication_media_binding_issues(
    manifest: dict[str, Any],
    *,
    verify_asset_hashes: bool = True,
    publication_mode: str | None = None,
    allow_quality_warnings: bool = False,
    quality_warnings: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Check declared bindings, with optional fast media verification for UI reruns.

    With ``publication_mode`` given, a dubbed video that this mode does not
    upload is not required to match the package. Translation, subtitle and
    audio-track bindings are always checked. ``allow_quality_warnings``
    (manual publication only, default False) downgrades a current-but-not-
    machine-accepted translation to a collected warning; identity, hash and
    source-lineage failures always block.
    """
    mode = str(publication_mode or "").strip()
    skip_video = bool(mode) and mode not in DUBBED_VIDEO_UPLOAD_MODES
    issues: list[str] = []
    pairs = (
        ("portuguese", "pt-BR"),
        ("english", "en-US"),
        ("chinese", "zh-CN"),
    )
    accepted_prefixes = None
    if mode == "separate_accepted":
        declared = manifest.get("accepted_publication_languages")
        if isinstance(declared, list) and declared:
            accepted_prefixes = {
                {"pt-BR": "portuguese", "en-US": "english"}.get(str(item))
                for item in declared
            }
        else:
            accepted_prefixes = {
                prefix for prefix in ("portuguese", "english")
                if manifest.get(f"{prefix}_video_path")
            }
    for prefix, language in pairs:
        if accepted_prefixes is not None and prefix not in accepted_prefixes:
            continue
        translation = str(manifest.get(f"{prefix}_translation_path") or "").strip()
        expected = str(manifest.get(f"{prefix}_translation_sha256") or "").strip()
        subtitle = str(manifest.get(f"{prefix}_subtitle_path") or "").strip()
        audio = str(manifest.get(f"{prefix}_audio_path") or "").strip()
        video = str(manifest.get(f"{prefix}_video_path") or "").strip()
        if not (translation or expected):
            if video or subtitle or audio:
                issues.append(f"{language}:LEGACY_TRANSLATION_PROVENANCE_MISSING")
            continue
        if not translation or not Path(translation).is_file():
            issues.append(f"{language}:TRANSLATION_NOT_FOUND")
            continue
        from novelfinder.services.translation_version_binding import translation_version_status
        status = translation_version_status(
            translation, require_full_dubbing_acceptance=not allow_quality_warnings,
        )
        if not status["ready"]:
            issues.append(f"{language}:TRANSLATION_NOT_READY")
        current_hash = str(status.get("sha256") or "")
        if not expected:
            issues.append(f"{language}:TRANSLATION_SHA256_NOT_BOUND")
        elif current_hash != expected:
            issues.append(f"{language}:TRANSLATION_SHA256_CHANGED")
        else:
            try:
                if allow_quality_warnings:
                    from novelfinder.services.publication_quality_policy import (
                        publication_translation_review,
                    )
                    result = publication_translation_review(
                        translation, expected_sha256=expected,
                        expected_target_language=language, allow_quality_warnings=True,
                    )
                    if quality_warnings is not None:
                        quality_warnings.extend(result.get("warnings") or [])
                else:
                    from novelfinder.services.translation_semantic_review import (
                        require_current_translation_semantic_review,
                    )
                    require_current_translation_semantic_review(
                        translation, expected_sha256=expected,
                        expected_target_language=language, automatic=False,
                    )
            except (OSError, ValueError, TypeError):
                issues.append(f"{language}:SEMANTIC_REVIEW_REQUIRED_OR_STALE")
        for key, path in (("subtitle", subtitle), ("audio", audio), ("video", video)):
            if not path or (key == "video" and skip_video):
                continue
            fingerprint = str(manifest.get(f"{prefix}_{key}_sha256") or "")
            if not fingerprint:
                issues.append(f"{language}:{key.upper()}_SHA256_NOT_BOUND")
                continue
            asset_path = Path(path)
            if not asset_path.is_file():
                issues.append(f"{language}:{key.upper()}_CHANGED")
                continue
            if verify_asset_hashes:
                changed = file_sha256(asset_path) != fingerprint
            else:
                expected_size = manifest.get(f"{prefix}_{key}_size")
                expected_mtime_ns = manifest.get(f"{prefix}_{key}_mtime_ns")
                if expected_size is None and expected_mtime_ns is None:
                    continue
                stat = asset_path.stat()
                changed = (
                    type(expected_size) is not int
                    or type(expected_mtime_ns) is not int
                    or stat.st_size != expected_size
                    or stat.st_mtime_ns != expected_mtime_ns
                )
            if changed and key == "video" and _is_current_approved_dub(manifest, language, translation, asset_path):
                changed = False
            if changed and key == "video" and allow_quality_warnings and _is_current_partial_dub(
                manifest, language, translation, asset_path,
            ):
                changed = False
            if changed:
                issues.append(f"{language}:{key.upper()}_CHANGED")
    return issues
