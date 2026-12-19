"""Bounded, hash-bound, read-only NPPE observer for an explicit translation JSON.

The observer emits diagnostics only. It cannot approve translation, prove speech,
write artifacts, call a model, create jobs, initiate TTS or publish anything.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from novelfinder.services.translation_preflight_bridge import evaluate_shadow_batch

VERSION = "nppe-shadow-reader-v1"
MAX_INPUT_BYTES = 64 * 1024 * 1024
MAX_SEGMENTS = 15000
PROOF_ONLY_ISSUES = {"SOURCE_PROOF_UNKNOWN", "OFFICIAL_POLICY_UNKNOWN"}


def observe_translation_json(
    translation_path: str | Path,
    *,
    expected_sha256: str | None = None,
    phase: str = "pretranslate",
    target_language: str | None = None,
    max_flagged_ids: int = 20,
) -> dict[str, Any]:
    """Read one explicit JSON file, reverify bytes afterwards, return aggregate only.

    Source proof and official CPS limit are deliberately *not* inferred from a
    translation artifact. Both remain unknown; no gate state may be promoted.
    """
    path = Path(translation_path).resolve()
    if path.suffix.casefold() != ".json" or not path.is_file():
        raise ValueError("EXPLICIT_EXISTING_JSON_REQUIRED")
    if type(max_flagged_ids) is not int or not 0 <= max_flagged_ids <= 100:
        raise ValueError("INVALID_MAX_FLAGGED_IDS")
    if phase not in ("pretranslate", "predubbing"):
        raise ValueError("INVALID_PHASE")
    if expected_sha256 is not None and (
        not isinstance(expected_sha256, str) or len(expected_sha256) != 64
        or any(c not in "0123456789abcdefABCDEF" for c in expected_sha256)
    ):
        raise ValueError("INVALID_EXPECTED_SHA256")
    before = path.stat()
    if not 0 < before.st_size <= MAX_INPUT_BYTES:
        raise ValueError("JSON_INPUT_SIZE_INVALID")
    raw = path.read_bytes()
    if not 0 < len(raw) <= MAX_INPUT_BYTES:
        raise ValueError("JSON_INPUT_SIZE_CHANGED")
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256.lower():
        raise ValueError("TRANSLATION_SHA256_MISMATCH")
    try:
        document = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("TRANSLATION_JSON_INVALID") from exc
    if not isinstance(document, dict):
        raise ValueError("TRANSLATION_SCHEMA_INVALID")
    segments = document.get("segments")
    if not isinstance(segments, list) or not 0 < len(segments) <= MAX_SEGMENTS:
        raise ValueError("TRANSLATION_SEGMENT_COUNT_INVALID")
    detected_language = document.get("target_language") or document.get("language")
    if target_language is None:
        target_language = detected_language
    elif detected_language and str(detected_language).casefold() != target_language.casefold():
        raise ValueError("LANGUAGE_METADATA_MISMATCH")
    if not isinstance(target_language, str) or not target_language.strip():
        raise ValueError("TARGET_LANGUAGE_UNAVAILABLE")
    if not all(isinstance(row, dict) for row in segments):
        raise ValueError("TRANSLATION_SEGMENT_SCHEMA_INVALID")
    # Source and original approved translations are not modified. The existing
    # validators classify submitted texts; no self-attested approval is trusted.
    normalized = []
    for row in segments:
        sid = row.get("id")
        if type(sid) is not int or sid < 1:
            raise ValueError("SEGMENT_ID_INVALID")
        start = row.get("start")
        end = row.get("end")
        if (start is None) != (end is None):
            raise ValueError("SEGMENT_TIMING_PARTIAL")
        if start is not None and (
            type(start) not in (int, float) or type(end) not in (int, float)
            or not math.isfinite(start) or not math.isfinite(end)
            or start < 0 or end < 0
        ):
            raise ValueError("SEGMENT_TIMING_INVALID")
        source = row.get("text") if row.get("text") is not None else row.get("source_text")
        translated = row.get("translated_text")
        if not isinstance(source, str) or (translated is not None and not isinstance(translated, str)):
            raise ValueError("SEGMENT_TEXT_INVALID")
        normalized.append({"id": sid, "text": source, "translated_text": translated,
                           "start": start, "end": end})
    report = evaluate_shadow_batch(
        normalized, phase=phase, target_language=target_language,
        source_proof_by_id=None, official_max_cps=None,
        source_sha256=digest, policy_version=None,
    )
    # A second byte-level read fails closed if another process changed the
    # source while analysis ran. No result from a mixed version is returned.
    after = path.stat()
    if (
        after.st_size != before.st_size
        or after.st_mtime_ns != before.st_mtime_ns
        or hashlib.sha256(path.read_bytes()).hexdigest() != digest
    ):
        raise ValueError("TRANSLATION_CHANGED_DURING_OBSERVATION")
    risk_counts: Counter[str] = Counter()
    priority: Counter[str] = Counter()
    notable: list[tuple[float, int]] = []
    for item in report["forecasts"]:
        own = [finding for finding in item["findings"]
               if finding["code"] not in PROOF_ONLY_ISSUES]
        if own:
            notable.append((max(f["priority_points"] for f in own), item["segment_id"]))
        for finding in own:
            risk_counts[finding["code"]] += 1
            priority[finding["family"]] += 1
    notable.sort(key=lambda value: (-value[0], value[1]))
    counts = dict(sorted(risk_counts.items()))
    return {
        "version": VERSION,
        "input_sha256": digest, "input_bytes": len(raw),
        "phase": phase, "target_language": target_language,
        "segments_input": len(segments),
        "segments_observed": report["segments_processed"],
        "unique_id_count": len(set(report["segment_ids_preserved"])),
        "machine_accepted": False, "automatic_quality_accepted": False,
        "automatic_dubbing_authorized": False,
        "source_proof_verification": "UNKNOWN_NOT_READ_FROM_TRANSLATION",
        "official_timing_policy": "UNKNOWN_NOT_INFERRED_FROM_TRANSLATION",
        "segment_risk_count": len(notable),
        "risk_signal_counts": counts,
        "risk_family_counts": dict(sorted(priority.items())),
        "notable_segment_ids": [sid for _, sid in notable[:max_flagged_ids]],
        "notable_ids_truncated": len(notable) > max_flagged_ids,
        "calibrated_error_probability": None,
        "observed_error_rate": None,
        "can_approve_translation": False, "can_authorize_tts": False,
        "can_publish": False, "production_modified": False,
        "source_unchanged_sha256_verified": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NPPE shadow observer; read-only")
    parser.add_argument("--input", required=True, help="Explicit translation JSON path")
    parser.add_argument("--sha256", help="Expected SHA256 of file bytes")
    parser.add_argument("--phase", choices=("pretranslate","predubbing"), default="pretranslate")
    parser.add_argument("--lang", help="Target language if metadata missing")
    parser.add_argument("--max-ids", type=int, default=20)
    args = parser.parse_args(argv)
    result = observe_translation_json(
        args.input, expected_sha256=args.sha256, phase=args.phase,
        target_language=args.lang, max_flagged_ids=args.max_ids,
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
