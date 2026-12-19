from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CORPUS_FILENAME = "translation_gold_corpus_pt_en.json"
REVIEW_ITEM_ID = "stable_translation_gold_corpus_review"
GOLD_TARGET_CASES_PER_LANGUAGE = 30
GOLD_MIN_CASES_PER_LANGUAGE = 20


def _translation_json(languages_media: dict[str, Any], language: str) -> Path | None:
    row = dict((languages_media or {}).get(language) or {})
    translation = dict(row.get("translation") or {})
    value = str(translation.get("json_path") or "").strip()
    if not value:
        return None
    path = Path(value)
    return path if path.is_file() and path.stat().st_size > 0 else None


def ensure_translation_gold_review_draft(
    *,
    root: str | Path,
    languages_media: dict[str, Any],
    review_store: Any = None,
) -> dict[str, Any]:
    """Create the global PT/EN Stable review corpus once real artifacts exist.

    This function never approves references. Existing corpora are immutable from
    this automatic path so human review progress can never be overwritten by a
    later project.
    """
    project = Path(root).resolve()
    output = project / "data" / "diagnostics" / CORPUS_FILENAME
    pt = _translation_json(languages_media, "pt-BR")
    en = _translation_json(languages_media, "en-US")
    if pt is None or en is None:
        return {
            "ready": False,
            "created": False,
            "reason": "real_pt_en_translation_artifacts_missing",
            "pt_artifact": str(pt or ""),
            "en_artifact": str(en or ""),
            "corpus_path": str(output),
        }

    created = False
    expanded = False
    if output.is_file():
        try:
            payload = json.loads(output.read_text(encoding="utf-8-sig"))
        except Exception:
            return {
                "ready": False,
                "created": False,
                "reason": "existing_gold_corpus_unreadable_preserved",
                "corpus_path": str(output),
            }
        if not isinstance(payload, dict):
            return {
                "ready": False,
                "created": False,
                "reason": "existing_gold_corpus_invalid_preserved",
                "corpus_path": str(output),
            }
        languages = payload.get("languages") if isinstance(payload.get("languages"), dict) else {}
        pt_existing = len((languages or {}).get("pt") or [])
        en_existing = len((languages or {}).get("en") or [])
        if min(pt_existing, en_existing) < GOLD_MIN_CASES_PER_LANGUAGE:
            from novelfinder.services.gold_corpus_autoprep import prepare_gold_corpus_if_ready

            prep = prepare_gold_corpus_if_ready(
                project,
                pt_translation={"json_path": str(pt)},
                en_translation={"json_path": str(en)},
                limit_per_language=GOLD_TARGET_CASES_PER_LANGUAGE,
            )
            payload = json.loads(output.read_text(encoding="utf-8-sig"))
            expanded = prep.get("status") in {"draft_unreviewed", "draft_with_preserved_reviews"}
    else:
        from novelfinder.services.translation_gold_corpus import build_review_corpus

        payload = build_review_corpus(
            pt_artifact=pt, en_artifact=en, output=output,
            limit_per_language=GOLD_TARGET_CASES_PER_LANGUAGE,
        )
        created = True

    languages = payload.get("languages") if isinstance(payload, dict) else {}
    pt_count = len((languages or {}).get("pt") or []) if isinstance(languages, dict) else 0
    en_count = len((languages or {}).get("en") or []) if isinstance(languages, dict) else 0
    item_id = ""
    review_status = "not_requested"
    if review_store is not None:
        item = {
            "item_id": REVIEW_ITEM_ID,
            "kind": "stable_translation_gold_corpus",
            "title": "Revisar corpus ouro PT/EN para certificacao Stable",
            "summary": (
                f"Corpus criado a partir de traducoes reais: {pt_count} casos PT e {en_count} casos EN. "
                "Cada referencia precisa de revisao independente antes da certificacao Stable."
            ),
            "reason": "O gate Stable exige revisão independente verificável para cada referência PT e EN. A revisão automática local autorizada pode atender a esse requisito quando comprova origem, modelo distinto, hashes e validações; referências sem evidência seguem bloqueadas.",
            "corpus_path": str(output),
            "pt_artifact": str(pt),
            "en_artifact": str(en),
        }
        current = review_store.status(REVIEW_ITEM_ID) if hasattr(review_store, "status") else None
        if current is None or expanded:
            item_id = review_store.add(item, status="pending")
            review_status = "pending"
        else:
            item_id = REVIEW_ITEM_ID
            review_status = str(current)

    return {
        "ready": True,
        "created": created,
        "expanded": expanded,
        "reason": "review_corpus_ready",
        "corpus_path": str(output),
        "pt_artifact": str(pt),
        "en_artifact": str(en),
        "pt_cases": pt_count,
        "en_cases": en_count,
        "review_item_id": item_id,
        "review_status": review_status,
        "automatic_approval": False,
    }


__all__ = ["CORPUS_FILENAME", "REVIEW_ITEM_ID", "ensure_translation_gold_review_draft", "enqueue_existing_gold_corpus_review"]



def enqueue_existing_gold_corpus_review(
    root: str | Path,
    *,
    review_store: Any,
    corpus_path: str | Path | None = None,
) -> dict[str, Any]:
    """Put an already-built pool corpus into the human review queue.

    This never approves rows or Stable evidence; it only creates/reopens the
    dedicated line-by-line review item when a valid corpus exists.
    """
    project = Path(root).resolve()
    path = Path(corpus_path) if corpus_path else project / "data" / "diagnostics" / CORPUS_FILENAME
    if not path.is_file():
        return {
            "ready": False,
            "reason": "gold_corpus_missing",
            "corpus_path": str(path),
            "automatic_approval": False,
        }
    payload = _load_corpus_payload(path)
    languages = payload.get("languages") or {}
    pt_count = len(languages.get("pt") or [])
    en_count = len(languages.get("en") or [])
    if min(pt_count, en_count) < GOLD_MIN_CASES_PER_LANGUAGE:
        return {
            "ready": False,
            "reason": "gold_corpus_minimum_not_reached",
            "corpus_path": str(path),
            "pt_cases": pt_count,
            "en_cases": en_count,
            "automatic_approval": False,
        }
    diag = project / "data" / "diagnostics"
    pt_artifact = diag / "translation_gold_pool_pt.json"
    en_artifact = diag / "translation_gold_pool_en.json"
    item = {
        "item_id": REVIEW_ITEM_ID,
        "kind": "stable_translation_gold_corpus",
        "title": "Revisar corpus ouro PT/EN para certificacao Stable",
        "summary": (
            f"Corpus acumulado a partir de traducoes reais: {pt_count} casos PT e {en_count} casos EN. "
            "Cada referencia precisa de revisao independente antes da certificacao Stable."
        ),
        "reason": "O gate Stable exige revisão independente verificável para cada referência PT e EN. A revisão automática local autorizada pode atender a esse requisito quando comprova origem, modelo distinto, hashes e validações; referências sem evidência seguem bloqueadas.",
        "corpus_path": str(path),
        "pt_artifact": str(pt_artifact) if pt_artifact.is_file() else "",
        "en_artifact": str(en_artifact) if en_artifact.is_file() else "",
    }
    item_id = review_store.add(item, status="pending")
    return {
        "ready": True,
        "review_item_id": item_id,
        "review_status": "pending",
        "corpus_path": str(path),
        "pt_cases": pt_count,
        "en_cases": en_count,
        "automatic_approval": False,
    }

def _load_corpus_payload(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise RuntimeError(f"GOLD_CORPUS_READ_FAILED:{type(exc).__name__}:{exc}") from exc
    if not isinstance(value, dict) or not isinstance(value.get("languages"), dict):
        raise ValueError("GOLD_CORPUS_INVALID")
    return value


def _write_corpus_payload(path: Path, payload: dict[str, Any]) -> None:
    from novelfinder.services.consistency_fabric import write_state_json
    write_state_json(path, payload, domain="translation_gold_corpus", critical=True)


def corpus_review_snapshot(corpus_path: str | Path) -> dict[str, Any]:
    path = Path(corpus_path)
    payload = _load_corpus_payload(path)
    languages = payload.get("languages") or {}
    from novelfinder.services.translation_gold_corpus import (
        _independent_review_valid,
        certify_language,
    )
    from novelfinder.services.independent_review_evidence import gold_inputs, validate_evidence
    rows: dict[str, list[dict[str, Any]]] = {}
    source_origin_cache: dict[tuple[str, int, int, str], tuple[str, set[tuple[str, str]]]] = {}
    for language in ("pt", "en"):
        lang_rows = [dict(x) for x in (languages.get(language) or []) if isinstance(x, dict)]
        for row in lang_rows:
            evidence = row.get("automatic_evidence")
            declared = str(row.get("language") or "").strip().casefold().replace("_", "-")
            same_language = not declared or declared.split("-", 1)[0] == language
            row["automatic_evaluation_current"] = bool(
                same_language and isinstance(evidence, dict)
                and validate_evidence(evidence, scope="gold", inputs=gold_inputs(row, language))
            )
            reference = str(row.get("approved_reference") or "")
            try:
                valid = bool(
                    same_language and reference
                    and _independent_review_valid(
                        row, reference, source_origin_cache=source_origin_cache
                    )
                )
            except Exception:
                valid = False
            row["independent_review_status"] = "approved" if valid else "pending"
        rows[language] = lang_rows
    pt = certify_language(
        rows["pt"], language="pt", min_cases=20,
        source_origin_cache=source_origin_cache,
    )
    en = certify_language(
        rows["en"], language="en", min_cases=20,
        source_origin_cache=source_origin_cache,
    )
    certification = {
        "portuguese_gold_corpus": pt,
        "english_gold_corpus": en,
        "stable_evidence_allowed": pt.get("readiness") == "functional" and en.get("readiness") == "functional",
    }
    return {
        "corpus_path": str(path),
        "status": str(payload.get("status") or ""),
        "rows": rows,
        "counts": {
            language: {
                "total": len(rows[language]),
                "approved": sum(
                    1 for row in rows[language]
                    if row.get("independent_review_status") == "approved"
                ),
                "manual_approved": sum(
                    1 for row in rows[language]
                    if row.get("independent_review_status") == "approved"
                    and str(row.get("manual_review") or "").casefold() == "approved"
                ),
                "automatic_approved": sum(
                    1 for row in rows[language]
                    if row.get("independent_review_status") == "approved"
                    and row.get("review_provenance") == "local_ai_independent"
                ),
                "automatically_evaluated": sum(1 for row in rows[language] if row.get("automatic_evaluation_current")),
                "historically_evaluated": sum(1 for row in rows[language] if row.get("automatic_evidence")),
            }
            for language in ("pt", "en")
        },
        "certification": certification,
        "ready_to_finalize": bool(certification.get("stable_evidence_allowed")),
    }


def approve_corpus_reference(
    corpus_path: str | Path,
    *,
    language: str,
    row_id: str,
    approved_reference: str,
    provenance: str,
    reviewer_role: str = "local_human",
    review_note: str = "",
) -> dict[str, Any]:
    path = Path(corpus_path)
    lang = "pt" if str(language).casefold().startswith("pt") else "en" if str(language).casefold().startswith("en") else ""
    if not lang:
        raise ValueError("GOLD_CORPUS_LANGUAGE_INVALID")
    from novelfinder.services.study_review_drafts import _exclusive_draft_lock
    from novelfinder.services.translation_gold_corpus import approve_reference
    lock_path = path.parent / "automatic_reviews" / "review_cycle.json"
    with _exclusive_draft_lock(lock_path):
        payload = _load_corpus_payload(path)
        rows = payload.get("languages", {}).get(lang) or []
        found = False
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or str(row.get("id") or "") != str(row_id):
                continue
            rows[index] = approve_reference(
                row,
                approved_reference=approved_reference,
                provenance=provenance,
                reviewer_role=reviewer_role,
                review_note=review_note,
            )
            found = True
            break
        if not found:
            raise KeyError(f"GOLD_CORPUS_ROW_NOT_FOUND:{row_id}")
        payload["status"] = "review_in_progress"
        _write_corpus_payload(path, payload)
    return corpus_review_snapshot(path)


def finalize_corpus_review(
    root: str | Path,
    *,
    corpus_path: str | Path,
    review_store: Any = None,
) -> dict[str, Any]:
    from novelfinder.services.translation_gold_corpus import certify_corpus, record_stable_evidence
    report = certify_corpus(corpus_path, min_cases_per_language=20)
    if not report.get("stable_evidence_allowed"):
        raise RuntimeError("GOLD_CORPUS_NOT_FULLY_CERTIFIED")
    record_stable_evidence(root, report)
    path = Path(corpus_path)
    payload = _load_corpus_payload(path)
    payload["status"] = "certified_reviewed"
    _write_corpus_payload(path, payload)
    if review_store is not None:
        review_store.decide(
            REVIEW_ITEM_ID,
            "approved",
            "Corpus ouro PT/EN revisado linha por linha e certificado.",
        )
    return report


__all__ = [
    "CORPUS_FILENAME", "REVIEW_ITEM_ID", "ensure_translation_gold_review_draft",
    "corpus_review_snapshot", "approve_corpus_reference", "finalize_corpus_review",
    "enqueue_existing_gold_corpus_review"
]

