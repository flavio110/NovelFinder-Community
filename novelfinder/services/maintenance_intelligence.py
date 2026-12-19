from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Any


from novelfinder.services.safe_io import atomic_write_json


MAINTENANCE_INTELLIGENCE_VERSION = "1.0.0-hf2"


def classify_failure(raw_text: str) -> dict[str, Any]:
    text = str(raw_text or "")[-200000:]
    rules = (
        ("windows_file_lock", r"WinError\s*32|usado por outro processo", "retry_file_only"),
        ("youtube_403", r"HTTP Error 403|403 Forbidden", "download_only"),
        ("youtube_description", r"invalidDescription|invalid video description", "metadata_only"),
        ("ffmpeg_missing", r"Couldn't find ffmpeg|FFmpeg.+(?:ausente|não localizado)", "runtime_path_only"),
        ("cuda_memory", r"CUDA out of memory", "worker_count_only"),
    )
    for code, pattern, scope in rules:
        if re.search(pattern, text, flags=re.I):
            return {"code": code, "scope": scope, "known": True}
    return {"code": "unknown", "scope": "diagnostic_only", "known": False}


def incident_fingerprint(raw_text: str) -> str:
    normalized = re.sub(r"0x[0-9a-f]+|\b\d{4,}\b|[A-Z]:\\[^\n]+", "#", str(raw_text or ""), flags=re.I)
    return hashlib.sha256(normalized[-50000:].encode("utf-8", errors="replace")).hexdigest()[:24]


def patch_risk(*, files_changed: int, lines_changed: int, dependency_changes: int = 0) -> dict[str, Any]:
    value = min(1.0, files_changed * 0.06 + lines_changed / 2500.0 + dependency_changes * 0.3)
    return {"score": round(value, 4), "level": "high" if value >= 0.65 else "medium" if value >= 0.3 else "low"}


def build_verification_plan(classification: dict[str, Any]) -> list[str]:
    code = str(classification.get("code") or "unknown")
    base = ["compile_changed_files", "run_targeted_unit_test", "verify_cache_preserved"]
    extras = {
        "youtube_403": ["mock_403_then_retry", "cache_hit_without_network", "diagnostic_redacts_credentials"],
        "windows_file_lock": ["atomic_retry_test", "rollback_test"],
        "youtube_description": ["metadata_utf8_test", "no_media_rebuild_test"],
    }
    return base + extras.get(code, ["small_integration_smoke"])


def critic_review(*, classification: dict[str, Any], risk: dict[str, Any], tests_passed: bool) -> dict[str, Any]:
    approved = bool(tests_passed and risk.get("level") != "high" and classification.get("known"))
    return {"approved": approved, "requires_human_approval": not approved, "reason": "targeted tests and bounded risk" if approved else "unknown failure, high risk or failed tests"}


def remember(path: Path | str, incident: dict[str, Any]) -> None:
    target = Path(path)
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        payload = {"version": MAINTENANCE_INTELLIGENCE_VERSION, "incidents": []}
    item = dict(incident)
    item.setdefault("fingerprint", incident_fingerprint(str(item.get("raw_text") or item)))
    item["remembered_at"] = time.time()
    payload.setdefault("incidents", []).append(item)
    payload["incidents"] = payload["incidents"][-500:]
    atomic_write_json(target, payload)


def similar(path: Path | str, fingerprint: str) -> list[dict[str, Any]]:
    try:
        incidents = json.loads(Path(path).read_text(encoding="utf-8")).get("incidents", [])
    except (OSError, ValueError, TypeError):
        incidents = []
    return [dict(item) for item in incidents if str(item.get("fingerprint")) == str(fingerprint)][-20:]


def enrich_maintenance_report(
    project_root: Path | str,
    report: dict[str, Any],
    *,
    raw_text: str = "",
) -> dict[str, Any]:
    """Add economical, non-executing guidance to a maintenance report."""

    output = dict(report or {})
    text = str(raw_text or "")[-1_000_000:]
    patterns = {
        "windows_file_lock": r"WinError\s*32|usado por outro processo",
        "ffmpeg_missing": r"Couldn't find ffmpeg|FFmpeg.+(?:ausente|não localizado)",
        "youtube_description": r"invalidDescription|invalid video description",
        "tts_empty_audio": r"No audio was received|áudio.+não.+recebido",
        "cuda_memory": r"CUDA out of memory",
    }
    counts = Counter(
        {
            name: len(re.findall(pattern, text, flags=re.IGNORECASE))
            for name, pattern in patterns.items()
        }
    )
    counts = Counter({name: value for name, value in counts.items() if value})
    actions = {
        "windows_file_lock": "retry the affected atomic write only",
        "ffmpeg_missing": "refresh the runtime FFmpeg path",
        "youtube_description": "sanitize metadata and resume publication only",
        "tts_empty_audio": "change only the unavailable voice and resume TTS chunks",
        "cuda_memory": "reduce the heavy GPU worker count and resume the current stage",
    }
    output["maintenance_intelligence"] = {
        "version": MAINTENANCE_INTELLIGENCE_VERSION,
        "project_root": str(Path(project_root).resolve()),
        "diagnostic_mode": "economic",
        "observed_patterns": dict(counts),
        "recommended_actions": [actions[name] for name in counts],
        "automatic_code_changes": False,
        "reprocess_completed_media": False,
        "approval_required_for_code_or_dependencies": True,
        "classification": classify_failure(text),
        "incident_fingerprint": incident_fingerprint(text),
    }
    return output
