"""After a successful YouTube upload, reclaim the disk space the identification
+ translation + dubbing pipeline used: the heavy per-video analysis folder
(source video, OCR frames, web/search caches, dubbed videos) is only removed
once the small, human-facing record of the publication (metadata, subtitles,
thumbnail, identification result, URLs) has been safely archived elsewhere,
and only once every requested upload actually has a URL — a partial or failed
publication never triggers a deletion.
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from novelfinder.services.safe_io import atomic_write_json

# Small, non-media files worth keeping after the heavy folder is gone.
_ARCHIVE_JSON_KEYS = ("manifest_path", "publication_plan_path", "preflight_report_path", "instructions_path", "control_bundle_path")
_ARCHIVE_MANIFEST_PATH_KEYS = (
    "portuguese_subtitle_path", "english_subtitle_path", "chinese_subtitle_path", "thumbnail_path",
    "portuguese_audio_path", "english_audio_path",
)
_RESULT_ARTIFACT_NAMES = ("result.json", "report.html")


def _video_id_and_analyses_dir(data_dir: Path, publication_package: dict[str, Any]) -> tuple[str, Path]:
    """publication_package['manifest_path'] is always
    <data_dir>/analyses/<video_id>/youtube_publication/youtube_manifest.json
    (see prepare_publication_package's output_dir), so the video's analysis
    folder is two levels up from it."""
    manifest_path = Path(str(publication_package.get("manifest_path") or ""))
    analyses_dir = manifest_path.parent.parent
    video_id = analyses_dir.name
    return video_id, analyses_dir


def _copy_into(source: Path, destination_dir: Path, archived: list[str], *, required: bool = False) -> bool:
    if not source.is_file():
        return not required
    destination = destination_dir / source.name
    try:
        shutil.copy2(source, destination)
    except OSError:
        return False
    if not destination.is_file():
        return False
    try:
        if destination.stat().st_size != source.stat().st_size:
            return False
    except OSError:
        return False
    archived.append(destination.name)
    return True


def _archive_translation_jsons(analyses_dir: Path, archive_dir: Path, archived: list[str]) -> dict[str, str]:
    """Preserve real PT/EN translation JSONs before removing the heavy analysis.

    These artifacts are small but contain source+target segment pairs required
    to build/rebuild the Stable translation gold corpus after publication.
    """
    preserved: dict[str, str] = {}
    patterns = {"pt-BR": "*_para_pt-BR.json", "en-US": "*_para_en-US.json"}
    for language, pattern in patterns.items():
        candidates = [
            path for path in analyses_dir.rglob(pattern)
            if path.is_file()
            and ".checkpoint" not in path.name
            and "repair_ai_report" not in path.name
        ]
        if not candidates:
            continue
        candidates.sort(key=lambda path: (path.stat().st_mtime_ns, path.stat().st_size), reverse=True)
        source = candidates[0]
        destination = archive_dir / f"translation_{language}.json"
        try:
            shutil.copy2(source, destination)
        except OSError:
            continue
        try:
            if not destination.is_file() or destination.stat().st_size != source.stat().st_size:
                continue
        except OSError:
            continue
        if destination.name not in archived:
            archived.append(destination.name)
        preserved[language] = str(destination)
    return preserved



def _archive_cross_platform_receipts(
    analyses_dir: Path, archive_dir: Path, archived: list[str]
) -> tuple[str, list[dict[str, Any]]]:
    receipts: list[dict[str, Any]] = []
    cross_dir = analyses_dir / "cross_platform"
    if not cross_dir.is_dir():
        return "", receipts
    for checkpoint in sorted(cross_dir.glob("*.json")):
        if not checkpoint.is_file():
            continue
        discarded = ".discarded." in checkpoint.name
        try:
            payload = json.loads(checkpoint.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        if not discarded and not bool(payload.get("completed")):
            continue
        platform = str(payload.get("platform") or "unknown")
        receipt = {
            "platform": platform,
            "mode": str(payload.get("mode") or ""),
            "completed": bool(payload.get("completed")),
            "discarded": discarded,
            "checkpoint_name": checkpoint.name,
            "account_fingerprint": str(payload.get("account_fingerprint") or ""),
            "publish_id": str(payload.get("publish_id") or ""),
            "video_id": str(payload.get("video_id") or ""),
            "video_uri": str(payload.get("video_uri") or ""),
            "link": str(payload.get("link") or ""),
            "upload_settings": dict(payload.get("upload_settings") or {}),
            "post_settings": dict(payload.get("post_settings") or {}),
            "source_media": {
                "path": str(payload.get("path") or ""),
                "size": int(payload.get("size") or 0),
                "mtime_ns": int(payload.get("mtime_ns") or 0),
            },
        }
        receipts.append(receipt)
    if not receipts:
        return "", receipts
    path = archive_dir / "cross_platform_receipts.json"
    try:
        atomic_write_json(
            path,
            {
                "created_at": time.time(),
                "receipts": receipts,
            },
            indent=2,
        )
    except OSError:
        return "", []
    if path.name not in archived:
        archived.append(path.name)
    return str(path), receipts



def _pending_cross_platform_uploads(analyses_dir: Path) -> list[dict[str, Any]]:
    pending: list[dict[str, Any]] = []
    for checkpoint in analyses_dir.rglob("cross_platform/*.json"):
        if not checkpoint.is_file():
            continue
        if ".discarded." in checkpoint.name:
            continue
        try:
            payload = json.loads(checkpoint.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, TypeError) as exc:
            pending.append({
                "checkpoint": str(checkpoint),
                "platform": "unknown",
                "reason": f"invalid_checkpoint:{type(exc).__name__}",
            })
            continue
        if not isinstance(payload, dict):
            pending.append({"checkpoint": str(checkpoint), "platform": "unknown", "reason": "invalid_checkpoint"})
            continue
        if bool(payload.get("completed")):
            continue
        pending.append({
            "checkpoint": str(checkpoint),
            "platform": str(payload.get("platform") or "unknown"),
            "mode": str(payload.get("mode") or ""),
            "publish_id": str(payload.get("publish_id") or ""),
            "video_uri": str(payload.get("video_uri") or ""),
            "reason": "upload_incomplete",
        })
    return pending

def cleanup_analysis_after_youtube_publication(
    *, data_dir: Path | str, publication_package: dict[str, Any], publish_results: list[dict[str, Any]],
) -> dict[str, Any]:
    data_dir = Path(data_dir).resolve()
    analyses_root = data_dir / "analyses"

    results = list(publish_results or [])
    if not results:
        return {"cleaned": False, "reason": "Nenhum envio foi concluído; nada para limpar."}
    video_urls = [str(item.get("video_url") or "") for item in results]
    if not all(video_urls):
        return {"cleaned": False, "reason": "Nem todos os envios têm URL confirmada; a pasta de análise foi preservada."}

    video_id, analyses_dir = _video_id_and_analyses_dir(data_dir, publication_package)
    try:
        analyses_dir = analyses_dir.resolve()
    except OSError as exc:
        return {"cleaned": False, "reason": f"Não foi possível localizar a pasta de análise: {exc}"}
    # Never delete anything the manifest's own layout doesn't point squarely at.
    if not video_id or analyses_root not in analyses_dir.parents or not analyses_dir.is_dir():
        return {"cleaned": False, "reason": "A pasta de análise não pôde ser confirmada com segurança; nada foi removido."}

    pending_cross_platform = _pending_cross_platform_uploads(analyses_dir)
    if pending_cross_platform:
        platforms = sorted({str(item.get("platform") or "unknown") for item in pending_cross_platform})
        return {
            "cleaned": False,
            "reason": (
                "A publicação do YouTube foi concluída, mas existem uploads cruzados pendentes em "
                + ", ".join(platforms)
                + ". A pasta de análise foi preservada para permitir retomada sem duplicar uploads."
            ),
            "pending_cross_platform": pending_cross_platform,
            "removed_dir": "",
            "video_urls": video_urls,
        }

    archive_dir = data_dir / "youtube_archives" / video_id
    archive_dir.mkdir(parents=True, exist_ok=True)
    archived: list[str] = []
    archived_translations = _archive_translation_jsons(analyses_dir, archive_dir, archived)
    cross_platform_receipts_path, cross_platform_receipts = _archive_cross_platform_receipts(
        analyses_dir, archive_dir, archived
    )

    manifest = dict(publication_package.get("manifest") or {})
    for key in _ARCHIVE_JSON_KEYS:
        _copy_into(Path(str(publication_package.get(key) or "")), archive_dir, archived)
    for key in _ARCHIVE_MANIFEST_PATH_KEYS:
        _copy_into(Path(str(manifest.get(key) or "")), archive_dir, archived)

    archived_manifest = dict(manifest)
    if archived_translations:
        archived_manifest["translation_jsons"] = dict(archived_translations)
    for key in _ARCHIVE_MANIFEST_PATH_KEYS:
        original = Path(str(manifest.get(key) or ""))
        archived_asset = archive_dir / original.name if original.name else None
        if archived_asset is not None and archived_asset.is_file():
            archived_manifest[key] = str(archived_asset)
    for key in ("source_video_path", "portuguese_video_path", "english_video_path"):
        if key in archived_manifest:
            archived_manifest[key] = ""
    archived_manifest_path = archive_dir / "youtube_manifest.json"
    try:
        atomic_write_json(archived_manifest_path, archived_manifest, indent=2)
    except OSError as exc:
        return {
            "cleaned": False,
            "reason": f"O manifesto arquivado n\u00e3o p\u00f4de ser consolidado: {exc}",
            "archive_dir": str(archive_dir),
            "archived_files": archived,
        }
    if archived_manifest_path.name not in archived:
        archived.append(archived_manifest_path.name)

    critical_result = analyses_dir / "result.json"
    if not _copy_into(critical_result, archive_dir, archived, required=True):
        return {
            "cleaned": False,
            "reason": "O resultado principal n\u00e3o p\u00f4de ser arquivado com seguran\u00e7a; a pasta de an\u00e1lise foi preservada.",
            "archive_dir": str(archive_dir),
            "archived_files": archived,
        }
    _copy_into(analyses_dir / "report.html", archive_dir, archived)

    archived_result = archive_dir / "result.json"
    if not archived_result.is_file():
        return {
            "cleaned": False,
            "reason": "O resultado arquivado n\u00e3o foi confirmado; a pasta de an\u00e1lise foi preservada.",
            "archive_dir": str(archive_dir),
            "archived_files": archived,
        }

    alternate_audio_handoff_path: Path | None = archive_dir / "alternate_audio_handoff.json"
    alternate_audio_tracks = {
        "pt-BR": str(archived_manifest.get("portuguese_audio_path") or ""),
        "en-US": str(archived_manifest.get("english_audio_path") or ""),
    }
    alternate_audio_tracks = {
        language: path for language, path in alternate_audio_tracks.items()
        if path and Path(path).is_file()
    }
    if alternate_audio_tracks:
        try:
            atomic_write_json(
                alternate_audio_handoff_path,
                {
                    "delivery": "youtube_studio_manual",
                    "video_id": video_id,
                    "video_urls": video_urls,
                    "audio_tracks": alternate_audio_tracks,
                    "steps": [
                        "Abra o video no YouTube Studio no desktop.",
                        "Abra Idiomas e adicione o idioma desejado.",
                        "Ao lado de Dublagem, escolha Adicionar e selecione o arquivo de audio correspondente.",
                        "Publique a faixa e repita para os demais idiomas.",
                    ],
                    "note": "O YouTube Data API nao expoe neste fluxo um upload documentado para faixas de audio alternativas; os arquivos foram preservados para o YouTube Studio.",
                    "created_at": time.time(),
                },
                indent=2,
            )
            if alternate_audio_handoff_path.name not in archived:
                archived.append(alternate_audio_handoff_path.name)
        except OSError:
            alternate_audio_handoff_path = None
    else:
        alternate_audio_handoff_path = None

    record = {
        "video_id": video_id,
        "published_at": time.time(),
        "video_urls": video_urls,
        "publish_results": results,
        "manifest": archived_manifest,
        "archived_manifest_path": str(archived_manifest_path),
        "archived_files": archived,
        "translation_jsons": dict(archived_translations),
        "alternate_audio_handoff_path": str(alternate_audio_handoff_path) if alternate_audio_handoff_path else "",
        "cross_platform_receipts_path": cross_platform_receipts_path,
        "cross_platform_receipts": cross_platform_receipts,
    }
    record_path = archive_dir / "publication_record.json"
    try:
        atomic_write_json(record_path, record, indent=2)
    except OSError as exc:
        return {"cleaned": False, "reason": f"Não foi possível gravar o registro de arquivamento: {exc}"}
    archived.append(record_path.name)

    try:
        shutil.rmtree(analyses_dir)
    except OSError as exc:
        return {
            "cleaned": False,
            "reason": f"O registro foi arquivado, mas a pasta de análise não pôde ser removida: {exc}",
            "archive_dir": str(archive_dir),
            "archived_files": archived,
        }

    return {
        "cleaned": True,
        "archive_dir": str(archive_dir),
        "archived_files": archived,
        "translation_jsons": dict(archived_translations),
        "archived_manifest": dict(archived_manifest),
        "archived_manifest_path": str(archived_manifest_path),
        "alternate_audio_handoff_path": str(alternate_audio_handoff_path) if alternate_audio_handoff_path else "",
        "cross_platform_receipts_path": cross_platform_receipts_path,
        "cross_platform_receipts": cross_platform_receipts,
        "removed_dir": str(analyses_dir),
        "video_urls": video_urls,
    }
