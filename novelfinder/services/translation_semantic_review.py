"""Hash-bound machine decisions for translations, with legacy sidecar support.

Human sidecars remain readable for compatibility, but never satisfy the machine
acceptance gate and never authorize dubbing by themselves.
"""
from __future__ import annotations

import json
import hashlib
import math
import threading
from collections import OrderedDict
import copy
from types import SimpleNamespace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services.translation_auto_judge import SEMANTIC_JUDGE_POLICY_VERSION

REVIEW_SCHEMA_VERSION = 1
_SIDECAR_SUFFIX = ".semantic-review.json"
_MEDIA_VERIFICATION_CACHE_LOCK = threading.RLock()
_MEDIA_VERIFICATION_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_MEDIA_VERIFICATION_CACHE_LIMIT = 128
SOURCE_MEDIA_GATE_REVISION = 3
PARTIAL_DUBBING_POLICY = "partial_dubbing_with_warnings_v1"
_PARTIAL_AUTHORIZED_REASONS = frozenset({"identical_to_source", "source_unresolved", "source_excluded", "timing_excluded"})


def semantic_review_sidecar_path(translation_json_path: str | Path) -> Path:
    path_text = str(translation_json_path or "").strip()
    if not path_text or path_text in {".", ".."}:
        raise ValueError("Caminho do JSON da traducao ausente.")
    path = Path(path_text)
    if not path.name or path.name in {".", ".."}:
        raise ValueError("Caminho do JSON da traducao ausente.")
    return path.with_name(path.name + _SIDECAR_SUFFIX)


def _load_translation_bytes(raw: bytes) -> tuple[dict[str, Any], list[Any]]:
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("O arquivo de traducao nao pode ser lido como JSON.") from exc
    if isinstance(payload, dict):
        rows = payload.get("segments")
        if isinstance(rows, list) and rows:
            return payload, rows
    elif isinstance(payload, list) and payload:
        return {}, payload
    raise ValueError("O arquivo nao contem segmentos de traducao para revisar.")


def _load_translation(path: Path) -> tuple[dict[str, Any], list[Any]]:
    return _load_translation_bytes(path.read_bytes())


def load_translation_review_preview(
    translation_json_path: str | Path,
    *,
    expected_sha256: str,
    limit: int = 25,
) -> dict[str, Any]:
    """Load a small preview only when it matches the version shown for review."""
    raw = Path(translation_json_path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    expected = str(expected_sha256 or "").strip()
    if not expected or digest != expected:
        raise ValueError("TRANSLATION_SEMANTIC_REVIEW_HASH_CHANGED")
    _payload, rows = _load_translation_bytes(raw)
    safe_limit = max(1, min(100, int(limit)))
    return {
        "translation_sha256": digest,
        "segment_count": len(rows),
        "segments": rows[:safe_limit],
        "translation_bytes": raw,
    }


def _same_language_identity_legacy_translation_issue(issue: object) -> bool:
    """Allow only diagnostics from a prior cross-language review attempt.

    Source, ASR, lineage and evidence diagnostics deliberately remain blocking.
    This helper is used only for an unchanged transcript with matching source
    and target languages.
    """
    normalized = str(issue or "").strip().casefold()
    return (
        normalized in {
            "texto de destino idêntico ao original",
            "translation_semantic_judge_rejected",
            "translation_semantic_judge_warning",
        }
        or normalized.startswith("quantity magnitude mismatch:")
    )


def machine_translation_segment_accepted(
    row: dict[str, Any], target_language: str, *, revalidate_quality: bool = True,
    context_before: str = "", context_after: str = "", source_language: str = "",
) -> bool:
    """Accept only non-empty candidates that pass current deterministic checks.

    Judge status/evidence is advisory. A legacy rejected row is reusable
    whenever current deterministic checks pass; a saved judge verdict never
    decides whether a candidate is usable.
    """
    if not isinstance(row, dict):
        return False
    acceptance = str(row.get("acceptance_status") or "").casefold()
    if acceptance not in {"accepted", "rejected"}:
        return False
    source = str(row.get("text") or "")
    candidate = str(row.get("translated_text") or "").strip()
    if not source.strip() or not candidate or not target_language:
        return False
    raw_issues = row.get("quality_issues")
    if not isinstance(raw_issues, (list, tuple)):
        return False
    issues = [str(issue).strip() for issue in raw_issues if str(issue).strip()]
    caption_override = row.get("caption_start") is not None or row.get("caption_end") is not None
    try:
        from novelfinder.services.translation import caption_display_interval
        display_interval = caption_display_interval(row)
    except Exception:
        return False
    if display_interval is None:
        # Book paragraphs carry no subtitle interval at all; a present but
        # invalid interval (or caption override) still fails closed below.
        if row.get("start") is not None or row.get("end") is not None or caption_override:
            return False
        display_interval = (0.0, 0.25)
    same_language_original = (
        str(source_language or "").casefold() == str(target_language or "").casefold()
        and source.strip() == candidate
    )
    # Identity-preserved text is a valid transcript only when the declared
    # source and target languages match. Otherwise identical text is an
    # untranslated fallback and must not pass the machine gate.
    if source.strip() == candidate and not same_language_original:
        return False
    # Entity bindings are supplied by the translation job, not serialized with
    # every delivery row. Preserve an existing grounded-name blocker instead
    # of accidentally dropping it during an offline advisory revalidation.
    if any(
        issue.casefold().startswith(("nome_proprio_nao_preservado", "toponimo_sem_evidencia"))
        for issue in issues
    ):
        return False
    try:
        from novelfinder.services.subtitle_quality import has_blocking_quality_issue
        if revalidate_quality and (not same_language_original or caption_override):
            has_timing = False
            try:
                raw_start, raw_end = row.get("start"), row.get("end")
                start, end = float(raw_start), float(raw_end)
                has_timing = math.isfinite(start) and math.isfinite(end) and end > start
                if not has_timing:
                    start, end = 0.0, 0.25
                else:
                    start, end = display_interval
            except (TypeError, ValueError):
                start, end, duration = 0.0, 0.25, 0.25
            from novelfinder.services.translation import _is_real_translation, _quality_issues
            current_issues = _quality_issues(
                SimpleNamespace(
                    id=row.get("id", 0), start=start, end=end, text=source,
                    translated_text=candidate,
                    caption_start=row.get("caption_start"),
                    caption_end=row.get("caption_end"),
                ),
                target_language,
                [],
                context_before=context_before,
                context_after=context_after,
            )
            if not has_timing:
                # Book paragraphs have no subtitle interval. Reading speed is
                # an audiovisual gate and cannot be inferred from an invented
                # 250 ms default duration.
                current_issues = [
                    issue for issue in current_issues
                    if not str(issue or "").casefold().startswith("velocidade de leitura alta")
                ]
            if (
                (not same_language_original and not _is_real_translation(
                    source, candidate, target_language=target_language,
                ))
                or has_blocking_quality_issue(current_issues)
            ):
                return False
        elif not revalidate_quality:
            saved_deterministic_issues = [
                issue for issue in issues
                if not issue.casefold().startswith((
                    "translation_semantic_judge_",
                    "semantic_judge_unavailable",
                    "semantic_judge_pending",
                ))
            ]
            if has_blocking_quality_issue(saved_deterministic_issues):
                return False
    except Exception:
        return False
    if acceptance == "rejected":
        # A same-language original package is a transcript, not a translation
        # candidate.  Old cross-language translation-judge findings therefore
        # do not invalidate exact source identity; preserve them as diagnostics
        # while continuing to reject unrelated source or lineage findings.
        identity_only_rejection = (
            same_language_original
            and bool(issues)
            and all(
                _same_language_identity_legacy_translation_issue(issue)
                or (
                    caption_override
                    and issue.casefold().startswith("velocidade de leitura alta")
                )
                for issue in issues
            )
        )
        if same_language_original and not identity_only_rejection:
            return False
    return True


def _unresolved_source_ids(payload: dict[str, Any]) -> tuple[set[int], bool]:
    diagnostics = payload.get("translation_diagnostics") if isinstance(payload, dict) else None
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    raw = diagnostics.get("source_recovery_remaining_ids")
    if raw is None:
        return set(), False
    invalid = not isinstance(raw, list)
    ids: set[int] = set()
    if isinstance(raw, list):
        for value in raw:
            if type(value) is not int or value <= 0:
                invalid = True
            else:
                ids.add(value)
    declared = diagnostics.get("source_recovery_remaining_count")
    if type(declared) is int and declared != len(ids):
        invalid = True
    return ids, invalid


def _machine_translation_verdict(payload: dict[str, Any], rows: list[Any], target_language: str) -> tuple[bool, int, int, str]:
    from novelfinder.services.translation_source_recovery import is_evidence_backed_exclusion
    from novelfinder.services.translation import invalid_caption_timing_override_ids
    from novelfinder.services.subtitle_quality import cross_segment_repetition_ids, source_contexts_by_id

    accepted = 0
    rejected = 0
    source_language = str(payload.get("source_language") or "").strip()
    unresolved_ids, unresolved_invalid = _unresolved_source_ids(payload)
    contexts = source_contexts_by_id(rows)
    invalid_caption_ids = invalid_caption_timing_override_ids(rows)
    views = [
        SimpleNamespace(
            id=int(row.get("id") or index), start=float(row.get("start") or 0.0),
            end=float(row.get("end") or 0.0), text=str(row.get("text") or ""),
            translated_text=str(row.get("translated_text") or ""),
        )
        for index, row in enumerate(rows, start=1) if isinstance(row, dict)
    ]
    repeated_ids = {int(value) for value in cross_segment_repetition_ids(views)}
    for index, row in enumerate(rows, start=1):
        if isinstance(row, dict) and str(row.get("acceptance_status") or "").casefold() == "excluded":
            if is_evidence_backed_exclusion(row):
                continue
            rejected += 1
            continue
        try:
            segment_id = int(row.get("id") or index) if isinstance(row, dict) else index
        except (TypeError, ValueError):
            segment_id = index
        context = contexts.get(segment_id, {})
        if (
            unresolved_invalid or segment_id in unresolved_ids
            or segment_id in invalid_caption_ids or segment_id in repeated_ids
            or not machine_translation_segment_accepted(
                row, target_language, context_before=context.get("before", ""),
                context_after=context.get("after", ""), source_language=source_language,
            )
        ):
            rejected += 1
        else:
            accepted += 1
    decision = str(payload.get("translation_decision") or "").casefold()
    source_fingerprint = str(payload.get("source_transcript_fingerprint") or "").strip()
    ok = bool(rows) and rejected == 0 and decision == "accepted" and bool(target_language) and bool(source_fingerprint) and not unresolved_invalid and not unresolved_ids
    reason = "A decisao automatica aceita todos os segmentos com evidencias atuais." if ok else "A traducao tem segmentos rejeitados, sem evidencias atuais, origem vinculada ou decisao global completa."
    return ok, accepted, rejected, reason

def _source_coordinates(row: dict[str, Any]) -> tuple[str, float, float] | None:
    if not isinstance(row, dict) or type(row.get("text")) is not str:
        return None
    start, end = row.get("start"), row.get("end")
    if type(start) not in (int, float) or type(end) not in (int, float):
        return None
    start, end = float(start), float(end)
    if not math.isfinite(start) or not math.isfinite(end) or end <= start:
        return None
    return row["text"], start, end


def _media_sha256_checked(path: Path) -> str:
    """Read the entire media with bounded memory and reject a concurrent change."""
    before = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        return ""
    return digest.hexdigest()


def _media_verification_cache_signature(translation_path: Path) -> tuple[Any, ...]:
    """Bind cached source verification to all source artifacts and the active contract."""
    from novelfinder.services.caption_dubbing_gate import _locate_source
    from novelfinder.services.translation_source_recovery import SOURCE_RECOVERY_CONTRACT_VERSION

    target = Path(translation_path)
    signature: list[Any] = [
        ("source_recovery_contract", SOURCE_RECOVERY_CONTRACT_VERSION),
        ("translation", str(target.resolve())),
    ]
    try:
        located = _locate_source(target.resolve())
    except (OSError, TypeError, ValueError):
        located = None
    if located:
        for label, candidate in zip(("transcript", "sidecar"), located):
            path = Path(candidate)
            try:
                stat = path.stat()
                signature.append((label, str(path.resolve()), stat.st_size, stat.st_mtime_ns))
            except OSError:
                signature.append((label, str(path.resolve()), None, None))
    try:
        stat = target.stat()
        signature.append(("translation_stat", stat.st_size, stat.st_mtime_ns))
    except OSError:
        signature.append(("translation_stat", None, None))
    return tuple(signature)


def _semantic_source_recovery_current(
    translation_path: Path, transcript_path: Path, source_fingerprint: str,
    source_rows: list[dict[str, Any]], translated_rows: list[dict[str, Any]],
    *, report_paths: list[Path] | None = None,
) -> tuple[bool, str]:
    """Allow changed source cues only when one current local-ASR report reproduces them."""
    from novelfinder.services.translation_source_recovery import (
        SOURCE_RECOVERY_CONTRACT_VERSION,
        apply_source_recovery_plan,
        is_evidence_backed_exclusion,
        rebuild_source_recovery_plan,
        source_recovery_integrity_errors,
    )

    source_by_id = {row["id"]: row for row in source_rows}
    if report_paths is not None:
        candidates = [Path(path) for path in report_paths]
    else:
        candidates = [
            path for path in translation_path.parent.glob(
                translation_path.stem + ".source_recovery*.json"
            )
            if path.name == translation_path.stem + ".source_recovery.json"
            or path.name.startswith(translation_path.stem + ".source_recovery.concurrent.")
        ]
    if not candidates:
        return False, "TRANSLATION_SOURCE_RECOVERY_REPORT_MISSING"
    if len(candidates) > 32:
        return False, "TRANSLATION_SOURCE_RECOVERY_REPORT_AMBIGUOUS"

    for report_path in candidates:
        try:
            if (report_path.is_symlink()
                    or report_path.resolve().parent != translation_path.resolve().parent
                    or not report_path.is_file()
                    or not 0 < report_path.stat().st_size <= 4_000_000):
                continue
            raw = report_path.read_bytes()
            report = json.loads(raw.decode("utf-8-sig"))
            if (not isinstance(report, dict)
                    or type(report.get("schema_version")) is not int
                    or report["schema_version"] != 1
                    or report.get("source_transcript_fingerprint") != source_fingerprint
                    or report.get("applied") is not True):
                continue
            evidence, plan = report.get("evidence"), report.get("plan")
            if not isinstance(evidence, dict) or not isinstance(plan, dict):
                continue
            if plan.get("schema_version") not in {1, 2}:
                continue
            if (plan.get("schema_version") == 2
                    and plan.get("contract_version") != SOURCE_RECOVERY_CONTRACT_VERSION):
                continue
            windows = evidence.get("windows")
            if (evidence.get("verified") is not True
                    or evidence.get("status") != "complete"
                    or evidence.get("offline") is not True
                    or evidence.get("engine") != "faster_whisper"
                    or not isinstance(windows, list) or not windows
                    or type(evidence.get("completed_windows")) is not int
                    or type(evidence.get("requested_windows")) is not int
                    or evidence["completed_windows"] != len(windows)
                    or evidence["requested_windows"] != len(windows)
                    or any(not isinstance(window, dict)
                           or window.get("status") != "complete" for window in windows)):
                continue
            media_sha = evidence.get("media_sha256")
            if (type(media_sha) is not str or len(media_sha) != 64
                    or any(char not in "0123456789abcdef" for char in media_sha)):
                continue
            media_path = Path(str(evidence.get("media_path") or ""))
            source_dir = transcript_path.parent.resolve()
            if (media_path.is_symlink() or media_path.resolve().parent != source_dir
                    or media_path.name not in {"source.mp4", "source.mkv", "source.webm", "source.mov"}
                    or not media_path.is_file()
                    or type(evidence.get("media_size")) is not int
                    or media_path.stat().st_size != evidence["media_size"]):
                continue
            before_media_sha = _media_sha256_checked(media_path)
            if not before_media_sha or before_media_sha != media_sha:
                continue
            recoveries, non_dialogue = plan.get("recoveries"), plan.get("non_dialogue")
            unresolved = plan.get("unresolved_ids")
            if (not isinstance(recoveries, list) or not isinstance(non_dialogue, list)
                    or not isinstance(unresolved, list)):
                continue
            selected_ids: set[int] = set()
            for item in [*recoveries, *non_dialogue]:
                if not isinstance(item, dict) or not isinstance(item.get("source_ids"), list):
                    raise ValueError("invalid_recovery_plan")
                for value in item["source_ids"]:
                    if type(value) is not int or value not in source_by_id:
                        raise ValueError("invalid_recovery_source_id")
                    selected_ids.add(value)
            for value in unresolved:
                if type(value) is not int or value not in source_by_id:
                    raise ValueError("invalid_unresolved_source_id")
                selected_ids.add(value)
            requested_ids = plan.get("requested_ids", [])
            if not isinstance(requested_ids, list):
                continue
            for value in requested_ids:
                if type(value) is not int or value not in source_by_id:
                    raise ValueError("invalid_requested_source_id")
                selected_ids.add(value)
            rebuilt = rebuild_source_recovery_plan(source_rows, plan, evidence)
            if (rebuilt != plan
                    or source_recovery_integrity_errors(source_rows, plan, evidence)):
                continue
            expected_rows = [
                SimpleNamespace(
                    id=row["id"], start=row["start"], end=row["end"], text=row["text"],
                    translated_text="", tts_text="", quality_issues=[],
                    translation_status="pending", source_recovery={},
                )
                for row in source_rows
            ]
            applied = apply_source_recovery_plan(
                expected_rows, rebuilt, asr_report=evidence)
            if (report.get("applied_anchor_ids") != applied["anchor_ids"]
                    or report.get("applied_excluded_ids") != applied["excluded_ids"]):
                continue
            expected_by_id = {row.id: row for row in expected_rows}
            for row in translated_rows:
                expected = expected_by_id[row["id"]]
                if (_source_coordinates(row) !=
                        (expected.text, float(expected.start), float(expected.end))):
                    raise ValueError("recovered_source_mismatch")
                if (row.get("source_recovery") or {}) != expected.source_recovery:
                    raise ValueError("recovery_evidence_mismatch")
                if is_evidence_backed_exclusion(expected):
                    if (row.get("translation_status") != expected.translation_status
                            or row.get("acceptance_status") != "excluded"
                            or str(row.get("translated_text") or "").strip()
                            or str(row.get("tts_text") or "").strip()):
                        raise ValueError("unverified_source_exclusion")
                elif str(row.get("acceptance_status") or "").casefold() == "excluded":
                    raise ValueError("unexpected_source_exclusion")
            if (hashlib.sha256(report_path.read_bytes()).digest()
                    != hashlib.sha256(raw).digest()):
                continue
            if _media_sha256_checked(media_path) != before_media_sha:
                continue
            return True, ""
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            continue
    return False, "TRANSLATION_SOURCE_RECOVERY_EVIDENCE_INVALID"


def _semantic_source_ids_current(
    translation_path: Path, payload: dict[str, Any], rows: list[Any],
    *, verify_recovered_media: bool = False, recovery_report_paths: list[Path] | None = None,
) -> tuple[bool, str]:
    """Bind translated rows to the current source sidecar and transcript.

    A legacy-fragment artifact with no locatable source tree keeps the
    historical behaviour (its fingerprint is still required by the machine
    verdict); once a source tree is located, fingerprint and mapped source
    ids must match exactly, for legacy and semantic-v2 alike.
    """
    semantic_version = str(payload.get("translation_semantic_version") or "")
    if semantic_version != "semantic-utterance-v2":
        if translation_path.name.endswith(".semantic_v2.json"):
            return False, "TRANSLATION_SEMANTIC_VERSION_MISMATCH"
        if not semantic_version:
            return False, "TRANSLATION_SEMANTIC_VERSION_MISSING"
        if semantic_version != "legacy-fragment-v1":
            return False, "TRANSLATION_SEMANTIC_VERSION_MISMATCH"
    try:
        from novelfinder.services.caption_dubbing_gate import _locate_source
        from novelfinder.services.translation import source_transcript_fingerprint

        located = _locate_source(translation_path.resolve())
        if located is None:
            if semantic_version == "legacy-fragment-v1":
                return True, ""
            return False, "TRANSLATION_SOURCE_LINEAGE_UNRESOLVED"
        transcript_path, sidecar_path = located
        if not transcript_path.is_file() or not sidecar_path.is_file():
            return False, "TRANSLATION_SOURCE_MISSING"
        expected_fingerprint = str(payload.get("source_transcript_fingerprint") or "").strip()
        if not expected_fingerprint or source_transcript_fingerprint(transcript_path) != expected_fingerprint:
            return False, "TRANSLATION_SOURCE_FINGERPRINT_MISMATCH"
        source_payload = json.loads(sidecar_path.read_text(encoding="utf-8-sig"))
        source_rows = source_payload.get("segments") if isinstance(source_payload, dict) else None
        if not isinstance(source_rows, list) or not source_rows:
            return False, "TRANSLATION_SOURCE_SEGMENTS_MISSING"

        def ids(values: list[Any]) -> list[int] | None:
            result: list[int] = []
            for value in values:
                if not isinstance(value, dict) or type(value.get("id")) is not int or value["id"] <= 0:
                    return None
                result.append(value["id"])
            return result

        source_ids = ids(source_rows)
        translated_ids = ids(rows)
        if semantic_version == "legacy-fragment-v1":
            if (
                source_ids is None or translated_ids is None
                or len(source_ids) != len(set(source_ids))
                or len(translated_ids) != len(set(translated_ids))
            ):
                return False, "TRANSLATION_SOURCE_SEGMENT_IDS_MISMATCH"
            mapped_source_ids: list[int] = []
            for row in rows:
                if not isinstance(row, dict):
                    return False, "TRANSLATION_SOURCE_SEGMENT_IDS_MISMATCH"
                source_id = row.get("source_segment_id")
                if source_id is None:
                    source_id = row.get("id")
                if type(source_id) is not int or source_id <= 0:
                    return False, "TRANSLATION_SOURCE_SEGMENT_IDS_MISMATCH"
                mapped_source_ids.append(source_id)
            if set(mapped_source_ids) != set(source_ids):
                return False, "TRANSLATION_SOURCE_SEGMENT_IDS_MISMATCH"
            if any(_source_coordinates(row) is None for row in source_rows):
                return False, "TRANSLATION_SOURCE_SEGMENT_STRUCTURE_INVALID"
            if source_transcript_fingerprint(transcript_path) != expected_fingerprint:
                return False, "TRANSLATION_SOURCE_CHANGED_DURING_REVIEW"
            return True, ""

        if (
            source_ids is None or translated_ids is None
            or len(source_ids) != len(set(source_ids))
            or len(translated_ids) != len(set(translated_ids))
            or len(source_ids) != len(translated_ids)
            or set(source_ids) != set(translated_ids)
        ):
            return False, "TRANSLATION_SOURCE_SEGMENT_IDS_MISMATCH"
        source_by_id = {row["id"]: row for row in source_rows}
        if any(_source_coordinates(row) is None for row in [*source_rows, *rows]):
            return False, "TRANSLATION_SOURCE_SEGMENT_STRUCTURE_INVALID"
        recovery_needed = any(
            _source_coordinates(row) != _source_coordinates(source_by_id[row["id"]])
            or bool(row.get("source_recovery"))
            or str(row.get("acceptance_status") or "").casefold() == "excluded"
            for row in rows
        )
        if recovery_needed:
            if not verify_recovered_media:
                return False, "TRANSLATION_SOURCE_MEDIA_VERIFICATION_REQUIRED"
            recovered, reason = _semantic_source_recovery_current(
                translation_path, transcript_path, expected_fingerprint, source_rows, rows,
                report_paths=recovery_report_paths,
            )
            if not recovered:
                return False, reason
        if source_transcript_fingerprint(transcript_path) != expected_fingerprint:
            return False, "TRANSLATION_SOURCE_CHANGED_DURING_REVIEW"
    except Exception as exc:
        return False, f"TRANSLATION_SOURCE_UNREADABLE:{type(exc).__name__}"
    return True, ""

def translation_semantic_review_status(
    translation_json_path: str | Path | None, *, verify_recovered_media: bool = False,
) -> dict[str, Any]:
    path_text = str(translation_json_path or "").strip()
    if path_text in {".", ".."}:
        path_text = ""
    base = {
        "semantic_review_status": "machine_rejected",
        "semantic_review_approved": False,
        "semantic_review_path": "",
        "semantic_reviewed_sha256": "",
        "translation_sha256": "",
        "source_transcript_fingerprint": "",
        "target_language": "",
        "automatic_dubbing_authorized": False,
        "semantic_review_reason": "A versao nao tem um veredito automatico atual.",
    }
    if not path_text:
        return {
            **base,
            "semantic_review_status": "machine_rejected",
            "machine_accepted_count": 0,
            "machine_rejected_count": 1,
            "semantic_review_reason": "JSON ausente: o sistema nao pode validar esta versao e a rejeita ate reavaliar.",
        }

    translation_path = Path(path_text)
    sidecar_path = semantic_review_sidecar_path(translation_path)
    base["semantic_review_path"] = str(sidecar_path)
    if not translation_path.is_file():
        return {
            **base,
            "semantic_review_status": "machine_rejected",
            "machine_accepted_count": 0,
            "machine_rejected_count": 1,
            "semantic_review_reason": "JSON da traducao indisponivel; a versao foi rejeitada para nova avaliacao automatica.",
        }
    try:
        translation_bytes = translation_path.read_bytes()
        payload, rows = _load_translation_bytes(translation_bytes)
        current_hash = hashlib.sha256(translation_bytes).hexdigest()
    except (OSError, ValueError) as exc:
        return {
            **base,
            "semantic_review_status": "machine_rejected",
            "machine_accepted_count": 0,
            "machine_rejected_count": 1,
            "semantic_review_reason": f"JSON invalido ou inacessivel; rejeitado para nova avaliacao automatica: {exc}",
        }
    source_fingerprint = str(payload.get("source_transcript_fingerprint") or "").strip()
    target_language = str(payload.get("target_language") or "").strip()
    base["translation_sha256"] = current_hash
    base["source_transcript_fingerprint"] = source_fingerprint
    base["target_language"] = target_language

    machine_fields_present = ("translation_decision" in payload) or any(
        isinstance(row, dict) and (
            "acceptance_status" in row or "semantic_judge_status" in row
        )
        for row in rows
    )
    if machine_fields_present:
        machine_accepted, accepted_count, rejected_count, machine_reason = _machine_translation_verdict(
            payload, rows, target_language
        )
        source_current, source_reason = _semantic_source_ids_current(
            translation_path, payload, rows, verify_recovered_media=verify_recovered_media,
        )
        if not source_current:
            machine_accepted = False
            accepted_count = 0
            rejected_count = max(1, len(rows))
            machine_reason = source_reason
        return {
            **base,
            "semantic_review_status": "machine_accepted" if machine_accepted else "machine_rejected",
            "semantic_review_approved": False,
            "machine_reviewed_sha256": current_hash,
            "machine_accepted_count": accepted_count,
            "machine_rejected_count": rejected_count,
            "automatic_quality_accepted": machine_accepted,
            "automatic_dubbing_authorized": machine_accepted,
            "semantic_review_reason": machine_reason,
        }

    # A translation without current machine evidence is rejected fail-closed.
    # Legacy human sidecars are deliberately not read as translation decisions.
    return {
        **base,
        "semantic_review_status": "machine_rejected",
        "semantic_review_approved": False,
        "machine_accepted_count": 0,
        "machine_rejected_count": max(1, len(rows)),
        "automatic_quality_accepted": False,
        "automatic_dubbing_authorized": False,
        "semantic_review_reason": (
            "A versao nao tem veredito automatico atual; os segmentos foram rejeitados "
            "ate o sistema reavaliar e corrigir esta traducao."
        ),
    }


def approve_translation_semantic_review(
    translation_json_path: str | Path,
    *,
    expected_sha256: str,
    acknowledged: bool,
    authorize_automatic_dubbing: bool = False,
) -> dict[str, Any]:
    if acknowledged is not True:
        raise ValueError("A aprovacao exige confirmacao explicita da revisao humana.")

    path = Path(translation_json_path)
    if not path.is_file():
        raise ValueError("O JSON atual da traducao nao esta disponivel.")
    translation_bytes = path.read_bytes()
    payload, rows = _load_translation_bytes(translation_bytes)
    source_fingerprint = str(payload.get("source_transcript_fingerprint") or "").strip()
    target_language = str(payload.get("target_language") or "").strip()
    if not source_fingerprint:
        raise ValueError("A traducao nao informa a impressao digital da transcricao de origem.")
    if not target_language:
        raise ValueError("A traducao nao informa o idioma de destino.")
    digest = hashlib.sha256(translation_bytes).hexdigest()
    if not expected_sha256 or digest != str(expected_sha256).strip():
        raise ValueError("TRANSLATION_SEMANTIC_REVIEW_HASH_CHANGED")
    record = {
        "schema_version": REVIEW_SCHEMA_VERSION,
        "status": "approved",
        "acknowledged": True,
        "automatic_dubbing_authorized": authorize_automatic_dubbing is True,
        "translation_sha256": digest,
        "source_transcript_fingerprint": source_fingerprint,
        "target_language": target_language,
        "segment_count": len(rows),
        "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    sidecar_path = semantic_review_sidecar_path(path)
    atomic_write_json(sidecar_path, record)
    return translation_semantic_review_status(path)


def semantic_review_allows_dubbing(status: dict[str, Any], *, automatic: bool = False) -> bool:
    """Allow downstream audio only for a current, evidence-backed machine acceptance.

    ``automatic`` remains in the signature for callers saved by older versions.
    A legacy human sidecar can no longer substitute for a machine verdict.
    """
    if not isinstance(status, dict):
        return False
    return bool(
        status.get("semantic_review_status") == "machine_accepted"
        and status.get("automatic_quality_accepted") is True
        and status.get("automatic_dubbing_authorized") is True
    )


def require_current_translation_semantic_review(
    translation_json_path: str | Path,
    *,
    expected_sha256: str,
    expected_target_language: str = "",
    automatic: bool = False,
) -> dict[str, Any]:
    """Revalidate the exact reviewed translation at the dubbing boundary."""
    status = translation_semantic_review_status(
        translation_json_path, verify_recovered_media=True,
    )
    expected = str(expected_sha256 or "").strip()
    if not expected or status.get("translation_sha256") != expected:
        raise ValueError("TRANSLATION_SEMANTIC_REVIEW_HASH_CHANGED")
    expected_target = str(expected_target_language or "").strip()
    if expected_target and str(status.get("target_language") or "").strip().casefold() != expected_target.casefold():
        raise ValueError("TRANSLATION_SEMANTIC_REVIEW_TARGET_LANGUAGE_MISMATCH")
    if not semantic_review_allows_dubbing(status, automatic=automatic):
        raise ValueError("TRANSLATION_SEMANTIC_REVIEW_NOT_AUTHORIZED")
    return status


def load_approved_translation_segments(
    translation_json_path: str | Path,
    *,
    expected_sha256: str,
    expected_target_language: str = "",
    automatic: bool = False,
) -> list[Any]:
    """Return the exact approved segment snapshot that dubbing must consume."""
    path = Path(translation_json_path)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if not expected_sha256 or digest != str(expected_sha256):
        raise ValueError("TRANSLATION_SEMANTIC_REVIEW_HASH_CHANGED")
    _payload, rows = _load_translation_bytes(raw)
    status = translation_semantic_review_status(path, verify_recovered_media=True)
    if status.get("translation_sha256") != digest:
        raise ValueError("TRANSLATION_SEMANTIC_REVIEW_HASH_CHANGED")
    expected_target = str(expected_target_language or "").strip()
    if expected_target and str(status.get("target_language") or "").strip().casefold() != expected_target.casefold():
        raise ValueError("TRANSLATION_SEMANTIC_REVIEW_TARGET_LANGUAGE_MISMATCH")
    if not semantic_review_allows_dubbing(status, automatic=automatic):
        raise ValueError("TRANSLATION_SEMANTIC_REVIEW_NOT_AUTHORIZED")
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("TRANSLATION_SEMANTIC_REVIEW_HASH_CHANGED")
    return rows


# -- partial dubbing with warnings -------------------------------------------
# Only machine-accepted rows reach TTS. Authorized exclusions keep the
# original audio and stay auditable; every other rejection fails closed.
# A partial plan/receipt never carries the machine acceptance flags.

def machine_rejection_inventory(
    payload: dict[str, Any], rows: list[Any], target_language: str,
) -> dict[str, Any]:
    """Classify every row as accepted or rejected-with-reason (deterministic)."""
    from novelfinder.services.translation import invalid_caption_timing_override_ids
    from novelfinder.services.subtitle_quality import cross_segment_repetition_ids, source_contexts_by_id
    from novelfinder.services.translation_source_recovery import is_evidence_backed_exclusion

    payload = payload if isinstance(payload, dict) else {}
    source_language = str(payload.get("source_language") or "").strip()
    unresolved_ids, unresolved_invalid = _unresolved_source_ids(payload)
    contexts = source_contexts_by_id(rows)
    invalid_caption_ids = invalid_caption_timing_override_ids(rows)
    views = [
        SimpleNamespace(
            id=int(row.get("id") or index), start=float(row.get("start") or 0.0),
            end=float(row.get("end") or 0.0), text=str(row.get("text") or ""),
            translated_text=str(row.get("translated_text") or ""),
        )
        for index, row in enumerate(rows, start=1) if isinstance(row, dict)
    ]
    repeated_ids = {int(value) for value in cross_segment_repetition_ids(views)}
    accepted_ids: list[int] = []
    rejected: dict[int, dict[str, Any]] = {}

    def reject(segment_id: int, reason: str, category: str, row: dict[str, Any]) -> None:
        rejected[segment_id] = {
            "id": segment_id, "reason": reason, "category": category,
            "source_text": str(row.get("text") or ""),
            "target_text": str(row.get("translated_text") or ""),
            "start": row.get("start"), "end": row.get("end"),
        }

    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] <= 0:
            reject(index, "segment_structure_invalid", "integrity", row if isinstance(row, dict) else {})
            continue
        segment_id = row["id"]
        if segment_id in accepted_ids or segment_id in rejected:
            reject(segment_id, "segment_id_duplicated", "integrity", row)
            continue
        acceptance = str(row.get("acceptance_status") or "").casefold()
        if acceptance == "excluded" and is_evidence_backed_exclusion(row):
            reject(segment_id, "source_excluded", "source", row)
            continue
        if unresolved_invalid:
            reject(segment_id, "source_unresolved_state_invalid", "source", row)
            continue
        if segment_id in unresolved_ids:
            reject(segment_id, "source_unresolved", "source", row)
            continue
        if acceptance not in {"accepted", "rejected"}:
            reject(segment_id, "acceptance_status_unknown", "integrity", row)
            continue
        if not isinstance(row.get("quality_issues"), (list, tuple)):
            reject(segment_id, "quality_issues_missing", "integrity", row)
            continue
        candidate = str(row.get("translated_text") or "").strip()
        if not candidate:
            reject(segment_id, "empty_translation", "integrity", row)
            continue
        source_text = str(row.get("text") or "")
        same_language = bool(source_language) and source_language.casefold() == str(target_language or "").casefold()
        if source_text.strip() == candidate and not same_language:
            reject(segment_id, "identical_to_source", "integrity", row)
            continue
        if segment_id in invalid_caption_ids:
            reject(segment_id, "caption_timing_invalid", "integrity", row)
            continue
        if segment_id in repeated_ids:
            reject(segment_id, "cross_segment_repetition", "quality", row)
            continue
        context = contexts.get(segment_id, {})
        if machine_translation_segment_accepted(
            row, target_language, context_before=context.get("before", ""),
            context_after=context.get("after", ""), source_language=source_language,
        ):
            accepted_ids.append(segment_id)
        else:
            reject(segment_id, "machine_rejected", "quality", row)
    return {
        "accepted_ids": accepted_ids,
        "rejected": rejected,
        "accepted_count": len(accepted_ids),
        "rejected_count": len(rejected),
        "unresolved_ids": sorted(unresolved_ids),
        "unresolved_state_invalid": unresolved_invalid,
    }


def _partial_plan_base(*, ok: bool, reason: str = "") -> dict[str, Any]:
    return {
        "ok": ok, "reason": reason, "policy": PARTIAL_DUBBING_POLICY,
        "machine_accepted": False, "automatic_quality_accepted": False,
        "automatic_dubbing_authorized": False,
    }


def partial_dubbing_plan(
    translation_json_path: str | Path, *, expected_sha256: str, target_language: str,
) -> dict[str, Any]:
    """Hash-bound partial plan; ``ok`` only for authorized exclusion classes."""
    path = Path(str(translation_json_path or ""))
    try:
        raw = path.read_bytes()
    except (OSError, ValueError):
        return _partial_plan_base(ok=False, reason="PARTIAL_DUBBING_TRANSLATION_UNAVAILABLE")
    digest = hashlib.sha256(raw).hexdigest()
    if not expected_sha256 or digest != str(expected_sha256).strip():
        return _partial_plan_base(ok=False, reason="PARTIAL_DUBBING_HASH_CHANGED")
    try:
        payload, rows = _load_translation_bytes(raw)
    except ValueError:
        return _partial_plan_base(ok=False, reason="PARTIAL_DUBBING_TRANSLATION_INVALID")
    language = str(payload.get("target_language") or "").strip()
    if not target_language or language.casefold() != str(target_language).strip().casefold():
        return _partial_plan_base(ok=False, reason="PARTIAL_DUBBING_TARGET_LANGUAGE_MISMATCH")
    if payload.get("requires_revalidation") is True:
        return _partial_plan_base(ok=False, reason="PARTIAL_DUBBING_REVALIDATION_REQUIRED")
    if not str(payload.get("source_transcript_fingerprint") or "").strip():
        return _partial_plan_base(ok=False, reason="TRANSLATION_SOURCE_FINGERPRINT_MISSING")
    source_current, source_reason = _semantic_source_ids_current(
        path, payload, rows, verify_recovered_media=True,
    )
    if not source_current:
        return _partial_plan_base(ok=False, reason=source_reason)
    inventory = machine_rejection_inventory(payload, rows, language)
    rejected: dict[int, dict[str, Any]] = inventory["rejected"]
    unauthorized = [
        item for item in rejected.values() if item["reason"] not in _PARTIAL_AUTHORIZED_REASONS
    ]
    accepted_ids = list(inventory["accepted_ids"])
    excluded_ids = sorted(rejected)
    by_reason: dict[str, list[int]] = {}
    by_category: dict[str, list[int]] = {}
    for segment_id in excluded_ids:
        item = rejected[segment_id]
        by_reason.setdefault(item["reason"], []).append(segment_id)
        by_category.setdefault(item["category"], []).append(segment_id)
    plan = {
        **_partial_plan_base(ok=True),
        "translation_sha256": digest,
        "target_language": language,
        "source_language": str(payload.get("source_language") or ""),
        "source_transcript_fingerprint": str(payload.get("source_transcript_fingerprint") or ""),
        "accepted_ids": accepted_ids,
        "excluded_ids": excluded_ids,
        "excluded_ids_by_reason": by_reason,
        "excluded_ids_by_category": by_category,
        "accepted_count": len(accepted_ids),
        "excluded_count": len(excluded_ids),
        "total_count": len(rows),
        "issues": [dict(rejected[segment_id]) for segment_id in excluded_ids],
        "timing_exclusions": [],
        # Silenced rows are the exact TTS input identity; kept in the plan so
        # the content fingerprint can be recomputed without rereading text.
        "_segments": [
            {
                "id": row.get("id"), "start": row.get("start"), "end": row.get("end"),
                "text": str(row.get("text") or ""),
                "translated_text": "" if row.get("id") in rejected else str(row.get("translated_text") or ""),
            }
            for row in rows if isinstance(row, dict)
        ],
    }
    if unauthorized:
        plan.update({
            "ok": False, "reason": "PARTIAL_DUBBING_REJECTION_REASON_NOT_AUTHORIZED",
            "unauthorized_ids": sorted(item["id"] for item in unauthorized),
            "unauthorized_reasons": sorted({item["reason"] for item in unauthorized}),
        })
        return plan
    if not accepted_ids:
        plan.update({"ok": False, "reason": "PARTIAL_DUBBING_NO_ACCEPTED_LINES"})
        return plan
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        return _partial_plan_base(ok=False, reason="PARTIAL_DUBBING_HASH_CHANGED")
    return plan


def partial_dubbing_receipt(plan: dict[str, Any]) -> dict[str, Any]:
    """Auditable receipt bound to a plan; never an acceptance claim."""
    plan = plan if isinstance(plan, dict) else {}
    return {
        "policy": PARTIAL_DUBBING_POLICY,
        "translation_sha256": str(plan.get("translation_sha256") or ""),
        "target_language": str(plan.get("target_language") or ""),
        "source_transcript_fingerprint": str(plan.get("source_transcript_fingerprint") or ""),
        "accepted_ids": list(plan.get("accepted_ids") or []),
        "excluded_ids": list(plan.get("excluded_ids") or []),
        "excluded_ids_by_reason": copy.deepcopy(plan.get("excluded_ids_by_reason") or {}),
        "excluded_ids_by_category": copy.deepcopy(plan.get("excluded_ids_by_category") or {}),
        "accepted_count": int(plan.get("accepted_count") or 0),
        "excluded_count": int(plan.get("excluded_count") or 0),
        "timing_exclusions": copy.deepcopy(plan.get("timing_exclusions") or []),
        "machine_accepted": False,
        "automatic_quality_accepted": False,
        "automatic_dubbing_authorized": False,
    }


def partial_dubbing_content_fingerprint(plan: dict[str, Any]) -> str:
    """Fingerprint of the silenced content actually dubbed (excluded = empty)."""
    if not isinstance(plan, dict) or plan.get("ok") is not True:
        return ""
    segments = plan.get("_segments")
    language = str(plan.get("target_language") or "")
    if not isinstance(segments, list) or not segments or not language:
        return ""
    try:
        from novelfinder.services.subtitle_quality import translation_content_fingerprint
        return translation_content_fingerprint(segments, target_language=language)
    except Exception:
        return ""


def load_partial_dubbing_segments(
    translation_json_path: str | Path, *, expected_sha256: str, expected_target_language: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return in-memory rows with excluded text zeroed, plus the receipt."""
    plan = partial_dubbing_plan(
        translation_json_path, expected_sha256=expected_sha256,
        target_language=expected_target_language,
    )
    if plan.get("ok") is not True:
        raise ValueError(f"PARTIAL_DUBBING_NOT_AUTHORIZED:{plan.get('reason') or 'unknown'}")
    path = Path(str(translation_json_path))
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != plan["translation_sha256"]:
        raise ValueError("PARTIAL_DUBBING_NOT_AUTHORIZED:PARTIAL_DUBBING_HASH_CHANGED")
    _payload, rows = _load_translation_bytes(raw)
    excluded = set(plan["excluded_ids"])
    result: list[dict[str, Any]] = []
    for row in rows:
        copied = copy.deepcopy(row) if isinstance(row, dict) else {"id": None}
        if copied.get("id") in excluded:
            copied["translated_text"] = ""
            copied["tts_text"] = ""
            copied["partial_dubbing_excluded"] = True
        result.append(copied)
    if hashlib.sha256(path.read_bytes()).hexdigest() != plan["translation_sha256"]:
        raise ValueError("PARTIAL_DUBBING_NOT_AUTHORIZED:PARTIAL_DUBBING_HASH_CHANGED")
    return result, partial_dubbing_receipt(plan)


def partial_dubbing_timing_exclusions(
    plan: dict[str, Any], checkpoint_path: str | Path,
) -> list[dict[str, Any]]:
    """Timing exclusions proven by the current dubbing checkpoint, if any.

    Only accepted ids recorded in the checkpoint as timing-rejected/excluded
    count, and only when the checkpoint's own translation binding (when it
    declares one) matches this plan. Anything unreadable proves nothing.
    """
    if not isinstance(plan, dict) or plan.get("ok") is not True:
        return []
    path = Path(str(checkpoint_path or ""))
    try:
        raw = path.read_bytes()
        checkpoint = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return []
    if not isinstance(checkpoint, dict):
        return []
    declared_sha = str(checkpoint.get("translation_sha256") or "").strip()
    if declared_sha and declared_sha != str(plan.get("translation_sha256") or ""):
        return []
    declared_fp = str(checkpoint.get("translation_content_fingerprint") or "").strip()
    if declared_fp and declared_fp not in {
        partial_dubbing_content_fingerprint(plan),
    }:
        # A checkpoint bound to the full (unsilenced) content cannot prove
        # exclusions for this silenced plan.
        return []
    declared_language = str(checkpoint.get("target_language") or checkpoint.get("language") or "").strip()
    if declared_language and declared_language.casefold() != str(plan.get("target_language") or "").casefold():
        return []
    accepted = {value for value in plan.get("accepted_ids") or [] if type(value) is int}
    found: dict[int, str] = {}
    explicit = checkpoint.get("timing_exclusions") or checkpoint.get("partial_timing_exclusions")
    if isinstance(explicit, list):
        for item in explicit:
            segment_id = item.get("id") if isinstance(item, dict) else item
            if type(segment_id) is int and segment_id in accepted:
                found[segment_id] = "timing_excluded"
    for key in ("segments", "units", "attempts"):
        entries = checkpoint.get(key)
        if not isinstance(entries, list):
            continue
        for item in entries:
            if not isinstance(item, dict):
                continue
            status = str(item.get("status") or item.get("timing_status") or "").casefold()
            if status not in {"timing_rejected", "timing_excluded", "excluded_timing"}:
                continue
            segment_id = item.get("id") if type(item.get("id")) is int else item.get("segment_id")
            if type(segment_id) is int and segment_id in accepted:
                found[segment_id] = status
    checkpoint_sha = hashlib.sha256(raw).hexdigest()
    return [
        {
            "id": segment_id, "reason": "timing_excluded",
            "evidence": {"checkpoint_sha256": checkpoint_sha, "checkpoint_status": found[segment_id]},
        }
        for segment_id in sorted(found)
    ]


def augment_partial_dubbing_plan_with_timing_exclusions(
    plan: dict[str, Any], timing_exclusions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Move checkpoint-proven timing exclusions out of the accepted set."""
    if not isinstance(plan, dict) or plan.get("ok") is not True or not timing_exclusions:
        return plan
    accepted = [value for value in plan.get("accepted_ids") or [] if type(value) is int]
    timing_ids = sorted({
        item["id"] for item in timing_exclusions
        if isinstance(item, dict) and type(item.get("id")) is int and item["id"] in accepted
    })
    if not timing_ids:
        return plan
    result = copy.deepcopy(plan)
    result["accepted_ids"] = [value for value in accepted if value not in timing_ids]
    result["excluded_ids"] = sorted(set(result.get("excluded_ids") or []) | set(timing_ids))
    by_reason = result.setdefault("excluded_ids_by_reason", {})
    by_reason["timing_excluded"] = sorted(set(by_reason.get("timing_excluded") or []) | set(timing_ids))
    by_category = result.setdefault("excluded_ids_by_category", {})
    by_category["timing"] = sorted(set(by_category.get("timing") or []) | set(timing_ids))
    result["accepted_count"] = len(result["accepted_ids"])
    result["excluded_count"] = len(result["excluded_ids"])
    result["timing_exclusions"] = [
        copy.deepcopy(item) for item in timing_exclusions
        if isinstance(item, dict) and item.get("id") in timing_ids
    ]
    segments_by_id = {
        row.get("id"): row for row in result.get("_segments") or [] if isinstance(row, dict)
    }
    for segment_id in timing_ids:
        row = segments_by_id.get(segment_id) or {}
        result.setdefault("issues", []).append({
            "id": segment_id, "reason": "timing_excluded", "category": "timing",
            "source_text": str(row.get("text") or ""), "target_text": str(row.get("translated_text") or ""),
            "start": row.get("start"), "end": row.get("end"),
        })
        if segment_id in segments_by_id:
            segments_by_id[segment_id]["translated_text"] = ""
    result["issues"] = sorted(result["issues"], key=lambda item: item.get("id") or 0)
    if not result["accepted_ids"]:
        result.update({"ok": False, "reason": "PARTIAL_DUBBING_NO_ACCEPTED_LINES"})
    return result


def clear_translation_media_verification_cache(
    translation_json_path: str | Path | None, *, expected_sha256: str = "",
) -> None:
    path_text = str(translation_json_path or "").strip()
    if not path_text:
        return
    try:
        resolved = str(Path(path_text).resolve())
    except OSError:
        return
    expected = str(expected_sha256 or "").strip()
    with _MEDIA_VERIFICATION_CACHE_LOCK:
        for key in list(_MEDIA_VERIFICATION_CACHE):
            if key[0] == resolved and (not expected or key[1] == expected):
                _MEDIA_VERIFICATION_CACHE.pop(key, None)


def translation_semantic_review_status_for_gate(
    translation_json_path: str | Path | None,
) -> dict[str, Any]:
    """Gate status: fast check first, media proof only when it is the blocker.

    Also carries the current partial-dubbing plan summary so registration
    checks stay bound to the exact snapshot without re-reading the file.
    """
    quick = translation_semantic_review_status(translation_json_path)
    if str(quick.get("semantic_review_reason") or "") == "TRANSLATION_SOURCE_MEDIA_VERIFICATION_REQUIRED":
        path_text = str(translation_json_path or "").strip()
        expected_sha = str(quick.get("translation_sha256") or "").strip()
        signature = None
        key = None
        if path_text and expected_sha:
            try:
                resolved = Path(path_text).resolve()
                signature = _media_verification_cache_signature(resolved)
                key = (str(resolved), expected_sha, signature)
            except OSError:
                key = None
        if key is not None:
            with _MEDIA_VERIFICATION_CACHE_LOCK:
                cached = _MEDIA_VERIFICATION_CACHE.get(key)
                if cached is not None:
                    _MEDIA_VERIFICATION_CACHE.move_to_end(key)
                    quick = {**cached, "media_verification_cache_hit": True}
                    key = None
        if key is not None or not quick.get("media_verification_cache_hit"):
            verified = translation_semantic_review_status(
                translation_json_path, verify_recovered_media=True,
            )
            if expected_sha and str(verified.get("translation_sha256") or "") != expected_sha:
                verified = {
                    **verified, "semantic_review_status": "machine_rejected",
                    "machine_accepted_count": 0,
                    "machine_rejected_count": max(1, int(verified.get("machine_rejected_count") or 0)),
                    "automatic_quality_accepted": False, "automatic_dubbing_authorized": False,
                    "semantic_review_reason": "TRANSLATION_SEMANTIC_REVIEW_HASH_CHANGED",
                }
                return _with_partial_summary(verified, translation_json_path)
            quick = verified
            if key is not None:
                with _MEDIA_VERIFICATION_CACHE_LOCK:
                    _MEDIA_VERIFICATION_CACHE[key] = dict(verified)
                    _MEDIA_VERIFICATION_CACHE.move_to_end(key)
                    while len(_MEDIA_VERIFICATION_CACHE) > _MEDIA_VERIFICATION_CACHE_LIMIT:
                        _MEDIA_VERIFICATION_CACHE.popitem(last=False)
    return _with_partial_summary(quick, translation_json_path)


def _with_partial_summary(status: dict[str, Any], translation_json_path: Any) -> dict[str, Any]:
    result = dict(status)
    result["partial_dubbing_plan_ok"] = False
    sha = str(result.get("translation_sha256") or "")
    language = str(result.get("target_language") or "")
    if sha and language and translation_json_path:
        try:
            plan = partial_dubbing_plan(
                translation_json_path, expected_sha256=sha, target_language=language,
            )
        except Exception:
            plan = {}
        if plan.get("ok") is True:
            result.update({
                "partial_dubbing_plan_ok": True,
                "partial_dubbing_policy": PARTIAL_DUBBING_POLICY,
                "partial_accepted_ids": list(plan["accepted_ids"]),
                "partial_excluded_ids": list(plan["excluded_ids"]),
            })
    return result


def partial_dubbing_status_eligible(status: dict[str, Any]) -> bool:
    """True when the exact snapshot has a current partial plan with exclusions."""
    return bool(
        isinstance(status, dict)
        and status.get("partial_dubbing_plan_ok") is True
        and status.get("partial_dubbing_policy") == PARTIAL_DUBBING_POLICY
        and status.get("partial_excluded_ids")
        and status.get("automatic_dubbing_authorized") is not True
    )


def partial_dubbing_registered(media: dict[str, Any], status: dict[str, Any]) -> bool:
    """True when a completed-with-warnings media entry matches this snapshot."""
    if not isinstance(media, dict) or not partial_dubbing_status_eligible(status):
        return False
    if media.get("completed") is not True or media.get("completed_with_warnings") is not True:
        return False
    receipt = media.get("partial_dubbing")
    if not isinstance(receipt, dict):
        return False
    return bool(
        receipt.get("policy") == PARTIAL_DUBBING_POLICY
        and receipt.get("translation_sha256") == status.get("translation_sha256")
        and list(receipt.get("accepted_ids") or []) == list(status.get("partial_accepted_ids") or [])
        and list(receipt.get("excluded_ids") or []) == list(status.get("partial_excluded_ids") or [])
        and receipt.get("machine_accepted") is False
        and receipt.get("automatic_quality_accepted") is False
        and receipt.get("automatic_dubbing_authorized") is False
    )
