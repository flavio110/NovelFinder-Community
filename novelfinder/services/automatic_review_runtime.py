"""Read-only resource and generation-origin checks for an independent reviewer."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any


def require_idle_resources(root: str | Path, *, max_cpu_percent: float = 70) -> dict[str, Any]:
    """Do not compete with queued/running jobs or a busy/low-memory machine."""
    project = Path(root).resolve()
    database = project / "data/job_server/jobs.sqlite"
    if not database.is_file():
        raise ValueError("AUTOMATIC_REVIEW_JOB_STATE_UNAVAILABLE")
    try:
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1) as connection:
            connection.execute("PRAGMA query_only=ON")
            active = connection.execute("SELECT job_id,kind,state,worker_pid FROM jobs "
                "WHERE state IN ('queued','running','waiting_resource') LIMIT 1").fetchone()
    except sqlite3.Error as exc:
        raise ValueError("AUTOMATIC_REVIEW_JOB_STATE_UNAVAILABLE") from exc
    if active:
        raise ValueError("AUTOMATIC_REVIEW_WAITING_FOR_ACTIVE_JOB")
    activity_database = project / 'data/runtime_activity.sqlite'
    if not activity_database.is_file():
        raise ValueError('AUTOMATIC_REVIEW_ACTIVITY_STATE_UNAVAILABLE')
    try:
        with sqlite3.connect(activity_database.as_uri()+'?mode=ro', uri=True, timeout=1) as connection:
            connection.execute('PRAGMA query_only=ON')
            activity = connection.execute("SELECT 1 FROM activity WHERE state IN ('running','active','processing') "
                'AND updated_at >= ? LIMIT 1', (time.time()-90,)).fetchone()
    except sqlite3.Error as exc:
        raise ValueError('AUTOMATIC_REVIEW_ACTIVITY_STATE_UNAVAILABLE') from exc
    if activity:
        raise ValueError('AUTOMATIC_REVIEW_WAITING_FOR_RUNTIME_ACTIVITY')
    import psutil
    available = int(psutil.virtual_memory().available)
    cpu = float(psutil.cpu_percent(interval=0.2))
    if available < 8 * 1024**3:
        raise ValueError("AUTOMATIC_REVIEW_WAITING_FOR_8_GIB_FREE_RAM")
    ceiling = max(1.0, min(float(max_cpu_percent), 70.0))
    if cpu > ceiling:
        raise ValueError("AUTOMATIC_REVIEW_WAITING_FOR_LOW_CPU")
    return {"free_ram_bytes": available, "cpu_percent": cpu, "cpu_ceiling_percent": ceiling, "active_jobs": 0}


def _json(path: Path, *, maximum: int = 20_000_000) -> tuple[dict[str, Any], str]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
        raise ValueError("REVIEW_ORIGIN_UNAVAILABLE")
    raw = path.read_bytes()
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("REVIEW_ORIGIN_INVALID")
    return value, hashlib.sha256(raw).hexdigest()


def _models(value: dict[str, Any], depth: int = 0) -> list[str]:
    """Read explicit recorded model identifiers; never infer from engine='auto'."""
    found = []
    if depth > 4:
        return found
    for key, item in value.items():
        if key in {"model", "translation_model", "ollama_model", "generator_model"} and isinstance(item, str) and item.strip():
            found.append(item.strip())
        if key in {"translation_diagnostics", "diagnostics", "generation", "provider", "metadata"} and isinstance(item, dict):
            found.extend(_models(item, depth + 1))
    return sorted(set(found))


def recover_generation_origin(root: str | Path, case: dict[str, Any]) -> dict[str, Any]:
    """Try persisted provenance automatically; never rewrite or guess the source."""
    root = Path(root).resolve()
    inputs = case["inputs"]
    result: dict[str, Any] = {"state": "unavailable", "models": [], "human_action_required": False,
                              "next_action": "recover_persisted_source_and_generator_identity"}
    if case["scope"] == "comparison":
        report, report_sha = _json(Path(case["path"]))
        if report_sha != inputs["report_sha256"]:
            raise ValueError("COMPARISON_REPORT_CHANGED")
        origin = Path(str(report.get("benchmark_source") or "")).resolve()
        if not origin.is_relative_to(root / "data/diagnostics/study_ab_holdout"):
            return {**result, "state": "invalid_origin_path"}
        payload, sha = _json(origin)
        if sha != report.get("source_sha256"):
            return {**result, "state": "origin_hash_changed"}
        models = _models(payload)
        engines = []
    elif case["scope"] == "gold":
        pool, _ = _json(root / "data/diagnostics/translation_gold_candidate_pool.json", maximum=4_000_000)
        language = "pt-BR" if inputs["language"] == "pt" else "en-US"
        matches = [row for row in pool.get("languages", {}).get(language, [])[:500]
                   if isinstance(row, dict) and row.get("source") == inputs["source"]
                   and row.get("target") == inputs["current_translation"]]
        if len(matches) != 1:
            return {**result, "state": "origin_pair_missing_or_ambiguous"}
        origin = Path(str(matches[0].get("source_artifact") or "")).resolve()
        if not any(origin.is_relative_to(root / directory) for directory in ("data/analyses", "data/youtube_archives")):
            return {**result, "state": "invalid_origin_path"}
        payload, sha = _json(origin)
        if sha != matches[0].get("source_artifact_sha256"):
            return {**result, "state": "origin_hash_changed", "origin_path": str(origin), "observed_sha256": sha}
        if str(payload.get("source_language") or "").split("-")[0].lower() == language.split("-")[0]:
            return {**result, "state": "same_language_identity_is_not_translation_evidence",
                    "origin_path": str(origin), "origin_sha256": sha,
                    "next_action": "collect_real_cross_language_translation_pairs"}
        models = _models(payload)
        source_rows = payload.get("segments") or []
        exact = [r for r in source_rows if isinstance(r, dict)
                 and str(r.get("text") or r.get("source") or "").strip() == inputs["source"].strip()
                 and str(r.get("translated_text") or r.get("target") or "").strip() == inputs["current_translation"].strip()]
        engines = []
        known_statuses = {"translated_m2m100":"m2m100", "translated_auto_repair_m2m100_local":"m2m100",
                          "translated_argos":"argos", "translated_auto_repair_argos_local":"argos"}
        for row in exact:
            models.extend(_models(row))
            if row.get("translation_status") in known_statuses:
                engines.append(known_statuses[row["translation_status"]])
        # A mixture including an unidentified generator is still ambiguous.
        if not exact or (not models and any(r.get("translation_status") not in known_statuses for r in exact)):
            engines = []
        models = sorted(set(models))
        engines = sorted(set(engines))
    else:
        # Identified publisher/license is not proof of which translator/model
        # created the parallel subtitles. Keep that uncertainty explicit.
        payload, sha = _json(Path(case["path"]))
        models = _models(payload)
        origin = Path(case["path"])
        engines = []
    identified = bool(models or engines)
    return {**result, "state": "identified" if identified else "generator_identity_missing",
            "models": models, "origin_path": str(origin), "origin_sha256": sha,
            "engines": engines,
            "next_action": "review_with_distinct_model" if identified else "recover_generator_identity"}


def weight_digest(show_response: dict[str, Any]) -> str | None:
    """Ollama wrappers can change manifest digests without changing weights."""
    modelfile = str(show_response.get("modelfile") or "")
    lines = [line for line in modelfile.splitlines() if re.match(r"^\s*FROM\s+", line, re.I)]
    if len(lines) != 1:
        return None
    match = re.search(r"sha256[-:]([0-9a-f]{64})(?:\b|$)", lines[0], re.I)
    return match.group(1).lower() if match else None
