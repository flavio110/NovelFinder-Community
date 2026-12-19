from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from novelfinder.services.translation_gold_corpus import load_translation_artifact

POOL_VERSION = "1.0.0-stable-gold-candidate-pool"
POOL_FILENAME = "translation_gold_candidate_pool.json"
POOL_PT_ARTIFACT = "translation_gold_pool_pt.json"
POOL_EN_ARTIFACT = "translation_gold_pool_en.json"
MIN_CASES_PER_LANGUAGE = 20
TARGET_CASES_PER_LANGUAGE = 30
MAX_POOL_ROWS_PER_LANGUAGE = 500


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _diag(root: str | Path) -> Path:
    path = Path(root).resolve() / "data" / "diagnostics"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _key(language: str, source: str, target: str) -> str:
    raw = f"{language}\n{source.strip()}\n{target.strip()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _artifact_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_partial_gold_source(metadata: Any) -> bool:
    """True when an artifact cannot serve as a complete replacement source.

    A ``partial`` artifact whose segments are all present and accepted is a
    usable source (the repair flow imports exactly those); partial with
    missing/unaccepted segments, or no segments at all, is not.
    """
    if not isinstance(metadata, dict):
        return True
    segments = metadata.get("segments")
    if not isinstance(segments, list) or not segments:
        return True
    for segment in segments:
        if not isinstance(segment, dict):
            return True
        source = str(segment.get("text") or segment.get("source") or "").strip()
        target = str(segment.get("translated_text") or segment.get("target") or "").strip()
        if not source or not target:
            return True
    status = str(metadata.get("translation_status") or "").strip().casefold()
    if status in {"partial", "incomplete", "in_progress", "running"}:
        return any(
            str(segment.get("acceptance_status") or "").strip().casefold() != "accepted"
            for segment in segments
        )
    return False


def _generator_engine(segment: dict[str, Any]) -> str:
    engine = str(segment.get("generator_engine") or segment.get("engine") or "").strip().casefold()
    if engine:
        return engine
    status = str(segment.get("translation_status") or "").strip().casefold()
    if status.startswith("translated_"):
        return status.removeprefix("translated_")
    return ""


def ingest_translation_artifact(
    root: str | Path,
    *,
    language: str,
    artifact_path: str | Path,
    work_id: str = "",
    accepted_only: bool = False,
    allowed_generator_engines: Any = None,
) -> dict[str, Any]:
    language = str(language).strip()
    if language not in {"pt-BR", "en-US"}:
        raise ValueError(f"GOLD_POOL_LANGUAGE_UNSUPPORTED:{language}")
    artifact = Path(artifact_path)
    if not artifact.is_file():
        raise FileNotFoundError(str(artifact))
    metadata = _read(artifact)
    source_language = str(metadata.get("source_language") or "").strip()
    target_language = str(metadata.get("target_language") or "").strip()
    if source_language and source_language.split("-")[0].casefold() == language.split("-")[0].casefold():
        # Same-language artifact is not bilingual evidence; do not even
        # create the pool file for it.
        return {"added": 0, "reason": "same_language_not_bilingual_evidence",
                "excluded_identity": 0, "excluded_unaccepted": 0}
    rows = load_translation_artifact(artifact)
    diag = _diag(root)
    pool_path = diag / POOL_FILENAME
    payload = _read(pool_path) or {
        "version": POOL_VERSION,
        "created_at_utc": _now(),
        "languages": {"pt-BR": [], "en-US": []},
    }
    languages = payload.setdefault("languages", {})
    current = [dict(x) for x in (languages.get(language) or []) if isinstance(x, dict)]
    existing = {str(row.get("key") or "") for row in current}
    added = 0
    excluded_identity = 0
    excluded_unaccepted = 0
    allowed_engines = (
        {str(engine).strip().casefold() for engine in allowed_generator_engines}
        if allowed_generator_engines else None
    )
    artifact_role = "candidate" if ".translation_candidates" in artifact.parts else "production"
    artifact_sha256 = _artifact_hash(artifact)
    for item in rows:
        source = str(item.get("source") or "").strip()
        target = str(item.get("target") or "").strip()
        if not source or not target:
            continue
        if source.casefold() == target.casefold():
            excluded_identity += 1
            continue
        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        acceptance = str(raw.get("acceptance_status") or "").strip().casefold()
        if (accepted_only and acceptance != "accepted") or (acceptance and acceptance != "accepted"):
            excluded_unaccepted += 1
            continue
        engine = _generator_engine(raw)
        if allowed_engines is not None and engine not in allowed_engines:
            excluded_unaccepted += 1
            continue
        key = _key(language, source, target)
        if key in existing:
            continue
        current.append({
            "key": key,
            "language": language,
            "source": source,
            "target": target,
            "work_id": str(work_id or ""),
            "source_artifact": str(artifact.resolve()),
            "source_artifact_sha256": artifact_sha256,
            "observed_at_utc": _now(),
            "source_language": source_language,
            "target_language": target_language or language,
            "artifact_role": artifact_role,
            "source_segment_id": raw.get("id"),
            "source_row_index": item.get("index"),
            "translation_status": str(raw.get("translation_status") or ""),
            "acceptance_status": acceptance,
            "source_quality_issues": list(raw.get("quality_issues") or []),
            "generator_engine": engine,
            "generator_model": str(raw.get("generator_model") or raw.get("model") or ""),
        })
        existing.add(key)
        added += 1
    languages[language] = current[-MAX_POOL_ROWS_PER_LANGUAGE:]
    payload["version"] = POOL_VERSION
    payload["updated_at_utc"] = _now()
    payload["counts"] = {lang: len(languages.get(lang) or []) for lang in ("pt-BR", "en-US")}
    _atomic(pool_path, payload)
    return {
        "pool_path": str(pool_path),
        "language": language,
        "added": added,
        "excluded_identity": excluded_identity,
        "excluded_unaccepted": excluded_unaccepted,
        "count": len(languages.get(language) or []),
        "counts": dict(payload["counts"]),
    }


def pool_snapshot(root: str | Path) -> dict[str, Any]:
    diag = _diag(root)
    payload = _read(diag / POOL_FILENAME)
    languages = payload.get("languages") if isinstance(payload.get("languages"), dict) else {}
    counts = {lang: len((languages or {}).get(lang) or []) for lang in ("pt-BR", "en-US")}
    return {
        "pool_path": str(diag / POOL_FILENAME),
        "counts": counts,
        "ready": all(counts[lang] >= MIN_CASES_PER_LANGUAGE for lang in counts),
        "target_cases_per_language": TARGET_CASES_PER_LANGUAGE,
        "minimum_cases_per_language": MIN_CASES_PER_LANGUAGE,
    }


def _write_pool_artifact(path: Path, rows: list[dict[str, Any]]) -> None:
    _atomic(path, {
        "source": "stable_gold_candidate_pool",
        "segments": [
            {
                "id": index + 1,
                "source": str(row.get("source") or ""),
                "translated_text": str(row.get("target") or ""),
                "work_id": str(row.get("work_id") or ""),
                "source_artifact_sha256": str(row.get("source_artifact_sha256") or ""),
            }
            for index, row in enumerate(rows)
        ],
    })


def prepare_review_corpus_from_pool(root: str | Path) -> dict[str, Any]:
    project = Path(root).resolve()
    diag = _diag(project)
    payload = _read(diag / POOL_FILENAME)
    languages = payload.get("languages") if isinstance(payload.get("languages"), dict) else {}
    pt_rows = list((languages or {}).get("pt-BR") or [])
    en_rows = list((languages or {}).get("en-US") or [])
    counts = {"pt-BR": len(pt_rows), "en-US": len(en_rows)}
    if min(counts.values(), default=0) < MIN_CASES_PER_LANGUAGE:
        return {
            "ready": False,
            "reason": "gold_pool_minimum_not_reached",
            "counts": counts,
            "minimum_cases_per_language": MIN_CASES_PER_LANGUAGE,
        }
    pt_artifact = diag / POOL_PT_ARTIFACT
    en_artifact = diag / POOL_EN_ARTIFACT
    _write_pool_artifact(pt_artifact, pt_rows)
    _write_pool_artifact(en_artifact, en_rows)
    from novelfinder.services.gold_corpus_autoprep import prepare_gold_corpus_if_ready
    result = prepare_gold_corpus_if_ready(
        project,
        pt_translation={"json_path": str(pt_artifact)},
        en_translation={"json_path": str(en_artifact)},
        limit_per_language=TARGET_CASES_PER_LANGUAGE,
    )
    return {
        "ready": True,
        "counts": counts,
        "pt_artifact": str(pt_artifact),
        "en_artifact": str(en_artifact),
        "corpus": result,
    }



def backfill_existing_translation_artifacts(
    root: str | Path,
    *,
    maximum_files_per_language: int = 200,
) -> dict[str, Any]:
    """Import real persisted PT/EN translation artifacts into the gold pool.

    This is intentionally explicit/on-demand: it only scans production data
    locations (analyses and youtube_archives), never diagnostics, recovery,
    tests, or canaries, and it never marks references approved.
    """
    project = Path(root).resolve()
    data = project / "data"
    roots = [data / "analyses", data / "youtube_archives"]
    patterns = {
        "pt-BR": ("*_para_pt-BR.json", "translation_pt-BR.json"),
        "en-US": ("*_para_en-US.json", "translation_en-US.json"),
    }
    imported: dict[str, Any] = {}
    for language, language_patterns in patterns.items():
        candidates: list[Path] = []
        for base in roots:
            if not base.is_dir():
                continue
            for pattern in language_patterns:
                candidates.extend(path for path in base.rglob(pattern) if path.is_file())
        unique: list[Path] = []
        seen: set[str] = set()
        for path in sorted(candidates, key=lambda item: item.stat().st_mtime_ns, reverse=True):
            resolved = str(path.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            unique.append(path)
            if len(unique) >= max(1, int(maximum_files_per_language)):
                break
        added = 0
        processed = 0
        errors: list[dict[str, str]] = []
        for artifact in unique:
            try:
                result = ingest_translation_artifact(
                    project,
                    language=language,
                    artifact_path=artifact,
                    work_id=artifact.parent.name,
                )
                added += int(result.get("added") or 0)
                processed += 1
            except Exception as exc:
                errors.append({
                    "path": str(artifact),
                    "error": f"{type(exc).__name__}: {exc}"[:500],
                })
        imported[language] = {
            "candidate_files": len(unique),
            "processed_files": processed,
            "added_rows": added,
            "errors": errors[:20],
        }
    review = prepare_review_corpus_from_pool(project)
    return {
        "imported": imported,
        "pool": pool_snapshot(project),
        "review": review,
        "automatic_approval": False,
    }

def ingest_multilingual_media(
    root: str | Path,
    *,
    languages_media: dict[str, Any],
    work_id: str = "",
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for language in ("pt-BR", "en-US"):
        media = (languages_media or {}).get(language, {}) or {}
        if media.get("completed_with_warnings") or media.get("partial_dubbing"):
            results[language] = {"added": 0, "reason": "partial_package_not_machine_accepted"}
            continue
        translation = dict(media.get("translation") or {})
        path = Path(str(translation.get("json_path") or ""))
        if not path.is_file():
            results[language] = {"added": 0, "reason": "translation_json_missing"}
            continue
        results[language] = ingest_translation_artifact(
            root,
            language=language,
            artifact_path=path,
            work_id=work_id,
        )
    review = prepare_review_corpus_from_pool(root)
    return {"ingest": results, "pool": pool_snapshot(root), "review": review}


__all__ = [
    "MIN_CASES_PER_LANGUAGE", "TARGET_CASES_PER_LANGUAGE", "ingest_translation_artifact",
    "ingest_multilingual_media", "pool_snapshot", "prepare_review_corpus_from_pool",
    "backfill_existing_translation_artifacts",
]
