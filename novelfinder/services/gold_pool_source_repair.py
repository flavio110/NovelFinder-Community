"""Repair corpus selection without approving or changing production translations.

An invalid identity-copy sample is archived, not counted as bilingual evidence.
Real rejected translations remain in the selected corpus: this module cannot
hide quality failures by replacing them with easier passing examples.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .translation_gold_pool import (
    POOL_FILENAME, POOL_PT_ARTIFACT, POOL_EN_ARTIFACT, _atomic, _read, _write_pool_artifact,
    ingest_translation_artifact, _is_partial_gold_source,
)


def _archive(path: Path, directory: Path) -> str | None:
    if not path.is_file():
        return None
    raw = path.read_bytes()
    fingerprint = hashlib.sha256(raw).hexdigest()
    target = directory / (path.stem + "_" + fingerprint + ".json")
    if not target.exists():
        from .safe_io import atomic_write_bytes
        atomic_write_bytes(target, raw)
    elif target.read_bytes() != raw:
        raise ValueError("GOLD_HISTORY_HASH_CONFLICT")
    return str(target)


def identity_only(row: dict[str, Any], language: str) -> bool:
    source = str(row.get("source") or "").strip().casefold()
    target = str(row.get("target") or row.get("current_translation") or "").strip().casefold()
    declared = str(row.get("source_language") or "").split("-")[0].lower()
    return bool(source and source == target) or declared == language.split("-")[0].lower()


def rebuild_identity_sources(root: str | Path, *, artifacts: list[dict[str, Any]],
                             expected_pool_sha256: str) -> dict[str, Any]:
    """Archive old selections and replace only samples invalid as translation tests."""
    root = Path(root).resolve()
    diagnostics = root / "data/diagnostics"
    pool_path = diagnostics / POOL_FILENAME
    if hashlib.sha256(pool_path.read_bytes()).hexdigest() != expected_pool_sha256:
        raise ValueError("GOLD_POOL_CHANGED")
    # Validate every supplied replacement before any mutation or archival.
    corpus_path = diagnostics / "translation_gold_corpus_pt_en.json"
    corpus = _read(corpus_path)
    if not isinstance(corpus.get("languages"), dict):
        raise ValueError("GOLD_CORPUS_MISSING")
    for item in artifacts:
        path = Path(item["path"]).resolve()
        if not any(path.is_relative_to(root / d) for d in ("data/analyses", "data/youtube_archives")):
            raise ValueError("GOLD_REPLACEMENT_SOURCE_OUTSIDE_PROJECT")
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("GOLD_REPLACEMENT_SOURCE_CHANGED")
        metadata = _read(path)
        if not metadata or _is_partial_gold_source(metadata):
            raise ValueError("GOLD_REPLACEMENT_PARTIAL_OR_INVALID_SOURCE")
        target = str(item["language"]).split('-')[0].lower()
        if (str(metadata.get('source_language') or '').split('-')[0].lower()==target
                or str(metadata.get('target_language') or '').split('-')[0].lower()!=target):
            raise ValueError("GOLD_REPLACEMENT_NOT_CROSS_LANGUAGE")
    pool = _read(pool_path)
    languages = pool.get("languages") or {}
    removed = {}
    history = diagnostics / "automatic_reviews/source_repair_history"
    archived = [_archive(pool_path, history)]
    for language in ("pt-BR", "en-US"):
        original = list(languages.get(language) or [])
        languages[language] = [r for r in original if not identity_only(r, language)]
        removed[language] = len(original) - len(languages[language])
    # Excluded identity copies remain in the exact-byte archive above. Keep
    # their inventory separate from the current eligible working pool.
    excluded = dict(pool.get("archived_identity_counts") or {})
    for language, count in removed.items():
        excluded[language] = int(excluded.get(language, 0)) + count
    pool["archived_identity_counts"] = excluded
    if any(removed.values()):
        pool.setdefault("identity_exclusion_history", []).append({
            "archive": archived[0], "counts": removed,
            "reason": "same_language_or_identity_copy_not_bilingual_evidence",
        })
    pool["languages"] = languages
    pool["counts"] = {lang: len(rows) for lang, rows in languages.items()}
    pool["identity_filter_applied"] = True
    _atomic(pool_path, pool)
    imported = []
    for item in artifacts:
        path = Path(item["path"]).resolve()
        if not any(path.is_relative_to(root / p) for p in ("data/analyses", "data/youtube_archives")):
            raise ValueError("GOLD_REPLACEMENT_SOURCE_OUTSIDE_PROJECT")
        if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError("GOLD_REPLACEMENT_SOURCE_CHANGED")
        imported.append(ingest_translation_artifact(root, language=item["language"], artifact_path=path,
            work_id=str(item.get("work_id") or ""), accepted_only=True,
            allowed_generator_engines={'m2m100','argos'}))
    pool = _read(pool_path)
    for language, filename in (("pt-BR", POOL_PT_ARTIFACT), ("en-US", POOL_EN_ARTIFACT)):
        target = diagnostics / filename
        archived.append(_archive(target, history))
        _write_pool_artifact(target, list(pool.get("languages", {}).get(language) or []))
    archived.append(_archive(corpus_path, history))
    from .translation_gold_corpus import select_candidate_rows
    replaced = {}
    for language, pool_language in (("pt", "pt-BR"), ("en", "en-US")):
        current = corpus["languages"].get(language) or []
        # Preserve every valid old sample, including rejected translations and
        # existing human/AI approvals. Only identity tests are ineligible.
        keep = [r for r in current if not identity_only(r, language)]
        count = len(current) - len(keep)
        if not count:
            replaced[language] = 0
            continue
        seen = {(str(r.get("source")), str(r.get("current_translation"))) for r in keep}
        entries = [{"index": i, "source": r["source"], "target": r["target"], "raw": r}
                   for i, r in enumerate(pool.get("languages", {}).get(pool_language) or [])
                   if not identity_only(r, language) and (str(r["source"]), str(r["target"])) not in seen]
        chosen = select_candidate_rows(entries, language=language, limit=30)
        added = []
        for item in chosen[:max(0, 30 - len(keep))]:
            raw = item["raw"]
            rid = hashlib.sha256(f"{language}\n{item['source']}\n{item['target']}\n{item['index']}".encode()).hexdigest()[:16]
            added.append({"id": rid, "language": language, "source": item["source"],
                "current_translation": item["target"], "category": "cross_language_persisted",
                "manual_review": "pending", "approved_reference": "", "accepted_variants": [],
                "reviewer_confirmed": False, "review_provenance": "", "automatic_review": "pending",
                "source_provenance": {k: raw.get(k) for k in ("source_artifact", "source_artifact_sha256",
                    "source_language", "target_language", "artifact_role", "source_segment_id",
                    "source_row_index", "translation_status", "acceptance_status", "source_quality_issues", "generator_engine", "generator_model")}})
        corpus["languages"][language] = keep + added
        replaced[language] = len(added)
    corpus["status"] = "automatic_review_in_progress"
    corpus["identity_sources_replaced"] = replaced
    corpus["human_action_required"] = False
    from .stable_review_capture import _write_corpus_payload
    _write_corpus_payload(corpus_path, corpus)
    report = {"identity_pool_rows_archived": removed, "new_selected_rows": replaced,
        "pool_counts": pool.get("counts"), "archives": [p for p in archived if p],
        "archived_identity_counts": pool.get("archived_identity_counts", {}),
        "imported": imported, "translation_operationally_modified": False,
        "automatic_approval": False, "stable_certified": False,
        "human_action_required": False}
    _atomic(diagnostics / "automatic_reviews/source_repair_latest.json", report)
    return report


def attach_persisted_text_context(root: str | Path) -> dict[str, Any]:
    """Bind neighboring source text for unresolved references; no scene/audio claim."""
    root = Path(root).resolve()
    diagnostics = root / "data/diagnostics"
    corpus_path = diagnostics / "translation_gold_corpus_pt_en.json"
    corpus = _read(corpus_path)
    pool = _read(diagnostics / POOL_FILENAME)
    from .translation_gold_corpus import reference_review_approved
    attached = 0
    preserved = 0
    unresolved: dict[str, int] = {}
    cache = {}
    archive = None
    for language, pool_language in (("pt", "pt-BR"), ("en", "en-US")):
        for row in corpus.get("languages", {}).get(language, []):
            if reference_review_approved(row):
                preserved += 1
                continue
            matches = [r for r in pool.get("languages", {}).get(pool_language, [])
                       if r.get("source") == row.get("source") and r.get("target") == row.get("current_translation")]
            if len(matches) != 1:
                unresolved['source_pair_not_unique'] = unresolved.get('source_pair_not_unique',0)+1
                continue
            origin = matches[0]
            path = Path(str(origin.get("source_artifact") or "")).resolve()
            if not any(path.is_relative_to(root / d) for d in ("data/analyses", "data/youtube_archives")):
                unresolved['source_outside_project'] = unresolved.get('source_outside_project',0)+1
                continue
            if str(path) not in cache:
                raw = path.read_bytes()
                cache[str(path)] = (hashlib.sha256(raw).hexdigest(), json.loads(raw.decode('utf-8-sig')))
            sha, payload = cache[str(path)]
            if sha != origin.get('source_artifact_sha256'):
                unresolved['source_hash_changed'] = unresolved.get('source_hash_changed',0)+1
                continue
            segments = payload.get('segments') or []
            candidates = [i for i,r in enumerate(segments) if isinstance(r,dict)
                and str(r.get('text') or r.get('source') or '').strip() == str(row.get('source') or '').strip()
                and str(r.get('translated_text') or r.get('target') or '').strip() == str(row.get('current_translation') or '').strip()]
            index = origin.get('source_row_index')
            if type(index) is not int or index not in candidates:
                index = candidates[0] if len(candidates)==1 else None
            if index is None:
                unresolved['row_not_unique'] = unresolved.get('row_not_unique',0)+1
                continue
            neighbors = {}
            for label, position in (('before', index-1), ('after', index+1)):
                if not 0 <= position < len(segments):
                    continue
                adjacent = segments[position]
                text = str(adjacent.get('text') or adjacent.get('source') or '').strip()
                if text and len(text)<=1200:
                    neighbors[label] = {'text':text, 'row_index':position, 'segment_id':adjacent.get('id'),
                        'start':adjacent.get('start'),'end':adjacent.get('end')}
            if not neighbors:
                unresolved['neighbors_absent'] = unresolved.get('neighbors_absent',0)+1
                continue
            context = {'source_artifact':str(path), 'source_artifact_sha256':sha,
                'row_index':index, 'neighbors':neighbors,
                'same_speaker_verified':False,'same_scene_verified':False,
                'audio_verified':False,'timing_alignment_verified':False}
            if row.get('review_source_context') == context:
                continue
            if archive is None:
                archive = _archive(corpus_path, diagnostics/'automatic_reviews/source_repair_history')
            if row.get('automatic_evidence'):
                row['prior_review_evidence_sha256'] = row['automatic_evidence'].get('evidence_sha256')
            row['review_source_context'] = context
            row['automatic_review'] = 'pending'
            row['review_update_reason'] = 'persisted_neighbor_text_recovered_without_audio_or_scene_verification'
            attached += 1
    if attached:
        from .stable_review_capture import _write_corpus_payload
        _write_corpus_payload(corpus_path, corpus)
    report = {'context_attached':attached,'approved_references_preserved':preserved,
        'unresolved':unresolved,'archive':archive,'production_translation_modified':False,
        'automatic_approval':False,'human_action_required':False}
    _atomic(diagnostics/'automatic_reviews/context_recovery_latest.json',report)
    return report
