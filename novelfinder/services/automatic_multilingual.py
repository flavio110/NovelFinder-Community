"""Automatic multilingual (pt-BR/en-US/zh-CN) step of the full cycle.

prepare_automatic_multilingual_cycle runs global_media's per-language engine
for all three languages (reusing whatever the main flow already produced),
and once every language is complete it adds what a publication needs on top:

- one MKV master holding the dubbed tracks, the original audio and every
  subtitle (skipped, with a warning, when the disk lacks room for it);
- multilingual_manifest.json listing every per-language file; and
- an approval item in the review queue, since nothing is published before a
  person has checked the dubbed audio and the subtitles.

The report is written to <output_dir>/multilingual_report.json, the same
file the manual Central Multilíngue updates, and app.py reads it back through
load_automatic_multilingual_report.
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, Callable, Optional

from novelfinder.services.global_media import (
    DEFAULT_MINIMUM_COVERAGE,
    MULTILINGUAL_MEDIA_VERSION,
    REPORT_FILENAME,
    SUPPORTED_LANGUAGES,
    _non_empty_file,
    _profile,
    _scaled,
    load_multilingual_report,
    multilingual_media_dependency_signature,
    run_multilingual_languages,
    write_multilingual_report,
)

AUTOMATIC_LANGUAGES: tuple[str, ...] = SUPPORTED_LANGUAGES
MASTER_FILENAME = "NovelFinder_mestre_original_pt_en_zh.mkv"
MANIFEST_FILENAME = "multilingual_manifest.json"
# Room kept free beyond the master's own size, so building it never fills the disk.
_MASTER_DISK_MARGIN_BYTES = 512 * 1024 * 1024
_ORIGINAL_AUDIO_ISO639_2 = {"zh": "zho", "en": "eng", "pt": "por", "es": "spa", "ja": "jpn", "ko": "kor", "ru": "rus"}


def load_automatic_multilingual_report(directory: Path) -> dict[str, Any]:
    """Read the persisted multilingual-cycle report, or {} if none exists yet."""
    return load_multilingual_report(Path(directory))


def multilingual_cycle_ready(report: Optional[dict]) -> bool:
    """True when every automatic language finished successfully."""
    if not isinstance(report, dict):
        return False
    languages = report.get("languages") or {}
    return all((languages.get(lang) or {}).get("completed") for lang in AUTOMATIC_LANGUAGES)


def _work_title(result: Optional[dict[str, Any]], transcript_path: Path) -> str:
    identification = (result or {}).get("identification") or {}
    if (result or {}).get("identified"):
        for key in ("portuguese_name", "original_name", "english_name", "chinese_name"):
            value = str(identification.get(key) or "").strip()
            if value:
                return value
    video = _video_info(transcript_path)
    return str(video.get("title") or "").strip()


def _video_info(transcript_path: Path) -> dict[str, Any]:
    """The pipeline's video.json next to the transcript (title, source_url, ...)."""
    path = Path(transcript_path).parent / "video.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def _build_master(
    *, video_path: Path, output_dir: Path, languages_media: dict[str, Any], transcript_language: str,
    progress: Callable[[str, float], None],
) -> dict[str, Any]:
    from novelfinder.services.youtube_publish import (
        build_local_multilingual_master, find_existing_local_multilingual_master,
    )

    audio_tracks: list[dict[str, Any]] = []
    subtitle_tracks: list[dict[str, Any]] = []
    for language in AUTOMATIC_LANGUAGES:
        media = languages_media.get(language) or {}
        profile = _profile(language)
        if not media.get("uses_original_audio"):
            source = media.get("audio_track_path") or (media.get("dubbing") or {}).get("video_path")
            if _non_empty_file(source):
                audio_tracks.append({"path": str(source), "language": profile["iso639_2"], "title": profile["track_title"]})
        subtitle = (media.get("translation") or {}).get("srt_path")
        if _non_empty_file(subtitle):
            subtitle_tracks.append({"path": str(subtitle), "language": profile["iso639_2"], "title": profile["subtitle_title"]})

    master_path = Path(output_dir) / MASTER_FILENAME
    inputs = [Path(video_path), *(Path(track["path"]) for track in audio_tracks), *(Path(track["path"]) for track in subtitle_tracks)]
    # File timestamps are not evidence of source/track identity. The mux
    # coordinator reuses only files accompanied by verified SHA-256 manifests.
    original_language = _ORIGINAL_AUDIO_ISO639_2.get(transcript_language, "und")
    verified = find_existing_local_multilingual_master(
        video_path=Path(video_path), audio_tracks=audio_tracks,
        subtitle_tracks=subtitle_tracks, output_path=master_path,
        original_audio_language=original_language,
    )
    if verified is not None:
        return {"master_status":"ready","master_path":str(verified),
                "master_warning":"","publication_mode":"multilingual_master",
                "master_reused":True}

    needed = sum(item.stat().st_size for item in inputs if item.is_file()) + _MASTER_DISK_MARGIN_BYTES
    free = shutil.disk_usage(Path(output_dir)).free
    if free < needed:
        return {
            "master_status": "skipped_low_disk", "master_path": "", "publication_mode": "separate_language_videos",
            "master_warning": (
                f"Espaço livre insuficiente para o mestre MKV: {free / 1e9:.1f} GB livres, "
                f"cerca de {needed / 1e9:.1f} GB necessários."
            ),
        }

    progress("Montando o mestre MKV com todas as faixas e legendas...", 0.2)
    original_language = _ORIGINAL_AUDIO_ISO639_2.get(transcript_language, "und")
    built = build_local_multilingual_master(
        video_path=Path(video_path), audio_tracks=audio_tracks, subtitle_tracks=subtitle_tracks,
        output_path=master_path, original_audio_language=original_language,
    )
    if built is None:
        return {
            "master_status": "failed", "master_path": "", "publication_mode": "separate_language_videos",
            "master_warning": "O ffmpeg não conseguiu montar o mestre MKV; os vídeos por idioma continuam prontos.",
        }
    progress("Mestre MKV pronto.", 1.0)
    return {"master_status": "ready", "master_path": str(built), "master_warning": "",
            "publication_mode": "multilingual_master", "master_reused": False}


def _write_manifest(
    *, video_id: str, video_path: Path, output_dir: Path, languages_media: dict[str, Any], master: dict[str, Any],
) -> Path:
    from novelfinder.services.safe_io import atomic_write_json

    languages: dict[str, Any] = {}
    for language in AUTOMATIC_LANGUAGES:
        media = languages_media.get(language) or {}
        translation = media.get("translation") or {}
        dubbing = media.get("dubbing") or {}
        entry: dict[str, Any] = {
            "label": _profile(language)["label"],
            "uses_original_audio": bool(media.get("uses_original_audio")),
            "subtitle_srt": str(translation.get("srt_path") or ""),
            "subtitle_vtt": str(translation.get("vtt_path") or ""),
            "subtitle_ass": str(translation.get("ass_path") or ""),
            "translation_json": str(translation.get("json_path") or ""),
            "video": str(dubbing.get("video_path") or ""),
            "audio_track": str(media.get("audio_track_path") or ""),
            "voice": str(dubbing.get("voice") or ""),
        }
        if media.get("completed_with_warnings"):
            entry.update({
                "completed_with_warnings": True,
                "warnings_count": len(media.get("warnings") or []),
                "partial_dubbing": dict(media.get("partial_dubbing") or {}),
                "partial_issues_path": str(media.get("partial_issues_path") or ""),
                "machine_accepted": False,
                "automatic_quality_accepted": False,
                "automatic_dubbing_authorized": False,
            })
        languages[language] = entry
    from novelfinder.services.multilingual_package_integrity import package_integrity
    integrity = package_integrity(
        source_video=str(video_path), languages=languages,
        master_path=str(master.get("master_path") or ""),
        master_status=str(master.get("master_status") or ""),
    )
    manifest_path = Path(output_dir) / MANIFEST_FILENAME
    atomic_write_json(manifest_path, {
        "technical_integrity": integrity,
        "version": MULTILINGUAL_MEDIA_VERSION,
        "video_id": video_id,
        "source_video_path": str(video_path),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "languages": languages,
        "partial_languages": [
            language for language in AUTOMATIC_LANGUAGES
            if (languages_media.get(language) or {}).get("completed_with_warnings")
        ],
        "master_path": str(master.get("master_path") or ""),
        "master_status": str(master.get("master_status") or ""),
        "publication_mode": str(master.get("publication_mode") or ""),
    }, attempts=8, delay_seconds=0.12)
    return manifest_path


def _register_review(
    *, review_store: Any, video_id: str, title: str, transcript_path: Path, manifest_path: Path,
    master: dict[str, Any], signature: str,
) -> tuple[str, str]:
    """(item_id, approval_status). One item per video: a decision the user
    already made stands while the package is unchanged; a changed package
    (different dependency signature) goes back to "pending"."""
    item_id = f"multilingual_media_{video_id}"
    current_status = review_store.status(item_id) if hasattr(review_store, "status") else None
    current = review_store.get(item_id) or {}
    if current_status and current.get("dependency_signature") == signature:
        return item_id, str(current_status)
    source_url = str(_video_info(transcript_path).get("source_url") or "")
    master_ready = master.get("master_status") == "ready"
    item = {
        "item_id": item_id,
        "kind": "multilingual_media",
        "video_id": video_id,
        "title": "Aprovar pacote multilíngue" + (f" — {title}" if title else ""),
        "summary": (
            "Português e inglês dublados, chinês com o áudio original e legendas nos três idiomas. "
            + ("Confira o mestre MKV" if master_ready else "Confira os vídeos por idioma")
            + " antes de publicar."
        ),
        "reason": "A publicação só deve acontecer depois de uma pessoa ouvir a dublagem e conferir as legendas.",
        "manifest_path": str(manifest_path),
        "master_path": str(master.get("master_path") or ""),
        "dependency_signature": signature,
    }
    if source_url.startswith(("http://", "https://")):
        item["source_url"] = source_url
    return review_store.add(item, status="pending"), "pending"


def prepare_automatic_multilingual_cycle(
    *,
    video_id: str,
    transcript_path: Path,
    video_path: Path,
    output_dir: Path,
    result: Optional[dict[str, Any]] = None,
    scene_analysis_path: Optional[Path] = None,
    evolutionary_memory_path: Optional[Path] = None,
    client: Any = None,
    progress: Optional[Callable[[str, float], None]] = None,
    existing_media: Optional[dict[str, Any]] = None,
    review_store: Any = None,
    minimum_coverage: float = DEFAULT_MINIMUM_COVERAGE,
    allow_external_services: bool = True,
    allow_free_online_translation: bool = True,
    allow_azure_translator_f0: bool = False,
    **_ignored: Any,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    run = run_multilingual_languages(
        languages=AUTOMATIC_LANGUAGES, transcript_path=Path(transcript_path), video_path=Path(video_path),
        output_dir=output_dir, result=result, scene_analysis_path=scene_analysis_path,
        evolutionary_memory_path=evolutionary_memory_path, client=client,
        progress=_scaled(progress, 0.0, 0.88), existing_media=existing_media, minimum_coverage=minimum_coverage,
        original_audio_languages={"zh-CN"},
        allow_external_services=bool(allow_external_services),
        allow_free_online_translation=bool(allow_free_online_translation),
        allow_azure_translator_f0=allow_azure_translator_f0 is True,
        automatic_dubbing=True,
    )
    report: dict[str, Any] = {
        **run,
        "video_id": str(video_id),
        "last_run": {"kind": "automatic_cycle", "languages": list(AUTOMATIC_LANGUAGES)},
    }
    errors = dict(run["errors"])

    if multilingual_cycle_ready(run):
        master = _build_master(
            video_path=Path(video_path), output_dir=output_dir, languages_media=run["languages"],
            transcript_language=str(run.get("transcript_language") or ""),
            progress=_scaled(progress, 0.88, 0.97),
        )
        report.update(master)
        if master["master_status"] == "failed":
            # Not "ready": keep the stage open for a retry instead of letting
            # the UI announce a master that does not exist.
            errors["master"] = master["master_warning"]
        manifest_path = _write_manifest(
            video_id=str(video_id), video_path=Path(video_path), output_dir=output_dir,
            languages_media=run["languages"], master=master,
        )
        report["manifest_path"] = str(manifest_path)
        from novelfinder.services.multilingual_package_integrity import verify_package_integrity
        integrity = json.loads(manifest_path.read_text(encoding="utf-8")).get("technical_integrity") or {}
        report["technical_integrity_decision"] = integrity.get("decision", "REJEITADO")
        if not verify_package_integrity(integrity):
            errors["package_integrity"] = "Pacote rejeitado: arquivos ausentes, vazios ou hashes divergentes."
        project_root = Path(__file__).resolve().parents[2]
        try:
            from novelfinder.services.translation_gold_pool import ingest_multilingual_media

            report["stable_gold_pool"] = ingest_multilingual_media(
                project_root,
                languages_media=run["languages"],
                work_id=str(video_id),
            )
        except Exception as exc:
            report["stable_gold_pool"] = {
                "pool": {"ready": False},
                "review": {"ready": False},
                "reason": f"{type(exc).__name__}: {exc}",
            }
        try:
            from novelfinder.services.stable_review_capture import ensure_translation_gold_review_draft

            report["stable_gold_review"] = ensure_translation_gold_review_draft(
                root=project_root,
                languages_media=run["languages"],
                review_store=review_store,
            )
        except Exception as exc:
            report["stable_gold_review"] = {
                "ready": False,
                "created": False,
                "reason": f"{type(exc).__name__}: {exc}",
                "automatic_approval": False,
            }
        signature = multilingual_media_dependency_signature(
            report, video_path=Path(video_path), languages=AUTOMATIC_LANGUAGES,
        )
        if review_store is not None and not errors:
            item_id, approval_status = _register_review(
                review_store=review_store, video_id=str(video_id),
                title=_work_title(result, Path(transcript_path)), transcript_path=Path(transcript_path),
                manifest_path=manifest_path, master=master, signature=signature,
            )
            report["review_item_id"] = item_id
            report["approval_status"] = approval_status
        else:
            report["review_item_id"] = ""
            report["approval_status"] = "not_requested" if review_store is None else "pending"
    else:
        # No complete package exists to build a master from or to approve.
        report.update({
            "master_status": "waiting_languages", "master_path": "", "manifest_path": "",
            "publication_mode": "separate_language_videos",
            "master_warning": "O mestre MKV espera todos os idiomas ficarem prontos.",
            "review_item_id": "", "approval_status": "not_requested",
        })

    report["errors"] = errors
    report["status"] = "complete" if not errors else "partial"
    stamped = write_multilingual_report(output_dir, report, video_path=Path(video_path))
    if progress:
        progress(
            "Português, inglês e chinês concluídos." if not errors
            else "Alguns idiomas aguardam retomada; o que ficou pronto foi preservado.",
            1.0,
        )
    return stamped


__all__ = [
    "AUTOMATIC_LANGUAGES",
    "MANIFEST_FILENAME",
    "MASTER_FILENAME",
    "REPORT_FILENAME",
    "load_automatic_multilingual_report",
    "multilingual_cycle_ready",
    "prepare_automatic_multilingual_cycle",
]
