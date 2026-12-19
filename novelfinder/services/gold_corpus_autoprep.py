from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from novelfinder.services.translation_gold_corpus import build_review_corpus

REVIEW_FIELDS = (
    "approved_reference", "accepted_variants", "manual_review", "review_provenance",
    "reviewer_confirmed", "reviewer_role", "reviewed_at_utc", "reviewed_source_sha256",
    "reviewed_candidate_sha256", "reviewed_reference_sha256", "review_note",
)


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


def prepare_gold_corpus_if_ready(
    root: str | Path,
    *,
    pt_translation: dict[str, Any] | None,
    en_translation: dict[str, Any] | None,
    limit_per_language: int = 30,
) -> dict[str, Any]:
    """Prepare a draft PT/EN gold corpus from real translation artifacts.

    This never approves entries.  If a prior draft/review exists, independent
    human-review fields are retained only for stable IDs that still exist in the
    newly generated corpus (same language/source/candidate/position identity).
    """
    root_path = Path(root).resolve()
    pt_path = Path(str((pt_translation or {}).get("json_path") or ""))
    en_path = Path(str((en_translation or {}).get("json_path") or ""))
    missing = []
    if not pt_path.is_file():
        missing.append("pt-BR")
    if not en_path.is_file():
        missing.append("en-US")
    output = root_path / "data" / "diagnostics" / "translation_gold_corpus_pt_en.json"
    if missing:
        return {"status": "waiting_artifacts", "missing": missing, "output": str(output)}

    previous = _read(output)
    previous_rows: dict[str, dict[str, Any]] = {}
    for language_rows in (previous.get("languages") or {}).values() if isinstance(previous.get("languages"), dict) else []:
        for row in language_rows or []:
            if isinstance(row, dict) and row.get("id"):
                previous_rows[str(row["id"])] = row

    temp = output.with_suffix(".build.json")
    fresh = build_review_corpus(
        pt_artifact=pt_path,
        en_artifact=en_path,
        output=temp,
        limit_per_language=limit_per_language,
    )
    preserved = 0
    for rows in (fresh.get("languages") or {}).values():
        for row in rows or []:
            old = previous_rows.get(str(row.get("id") or ""))
            if not old:
                continue
            for key in REVIEW_FIELDS:
                if key in old:
                    row[key] = old[key]
            preserved += 1
    fresh["status"] = "draft_with_preserved_reviews" if preserved else "draft_unreviewed"
    fresh["review_rows_preserved"] = preserved
    fresh["sources"] = {"pt-BR": str(pt_path), "en-US": str(en_path)}
    fresh["automatic_approval"] = False
    _atomic(output, fresh)
    temp.unlink(missing_ok=True)
    return {
        "status": fresh["status"],
        "output": str(output),
        "pt_cases": len((fresh.get("languages") or {}).get("pt") or []),
        "en_cases": len((fresh.get("languages") or {}).get("en") or []),
        "review_rows_preserved": preserved,
        "automatic_approval": False,
    }


__all__ = ["prepare_gold_corpus_if_ready"]
