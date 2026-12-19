"""Deterministic study quality screening, never a translation-approval engine."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services.translation_review_signals import review_signals

_HAN = re.compile(r"[\u3400-\u9fff]")


def evaluate_study_candidates(path: str | Path) -> dict:
    source = Path(path)
    data = json.loads(source.read_text(encoding="utf-8-sig"))
    rows = data.get("candidates", [])
    if not isinstance(rows, list):
        raise ValueError("STUDY_CANDIDATES_INVALID")
    flagged = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            flagged.append({"index": index, "warnings": ["invalid_row"]})
            continue
        warnings = []
        for lang in ("en", "pt-BR", "zh"):
            if lang in data.get("source_sha256", {}) and not str(row.get(lang) or "").strip():
                warnings.append(f"missing_{lang}")
        chinese = str(row.get("zh") or "")
        for lang in ("pt-BR", "en"):
            target = str(row.get(lang) or "")
            if chinese and target:
                warnings.extend(f"{lang}:{x}" for x in review_signals(
                    chinese, target, target_language=lang))
                if len(_HAN.findall(target)) >= 3:
                    warnings.append(f"{lang}:source_script_remains")
        if warnings:
            flagged.append({
                "index": index, "timestamp": str(row.get("timestamp") or ""),
                "warnings": sorted(set(warnings)),
            })
    # Include the screening revision in the report identity: a changed rule
    # must not silently reuse a stale, immutable review report.
    fingerprint = hashlib.sha256(b"language-study-screen-v2:" + source.read_bytes()).hexdigest()
    report = {
        "state": "screened_for_review", "source": str(source),
        "source_sha256": fingerprint, "total_candidates": len(rows),
        "flagged_candidates": len(flagged),
        "passed_automatic_checks": len(rows) - len(flagged),
        "verified_translations": 0, "model_training_performed": False,
        "automatic_promotion": False, "human_review_required": True,
        "review_queue": flagged,
    }
    output = source.with_name("study_quality_" + fingerprint[:16] + ".json")
    if not output.exists():
        atomic_write_json(output, report)
    return {"output": str(output), "total": len(rows),
            "flagged": len(flagged), "approved": 0}
