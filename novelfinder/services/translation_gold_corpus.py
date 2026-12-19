from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from novelfinder.services.consistency_fabric import write_state_json

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Iterable

GOLD_CORPUS_VERSION = "1.0.1-stable-gold-corpus-truth-v2"
DEFAULT_LIMIT_PER_LANGUAGE = 10
INDEPENDENT_REVIEW_PROVENANCE = {
    "bilingual_human",
    "trusted_reference",
    "independent_ai_plus_human",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    write_state_json(
        path,
        payload,
        domain="translation_gold_corpus",
        critical=True,
    )


def _text(value: Any) -> str:
    return str(value or "").replace("\x00", "").strip()


def _first(row: dict[str, Any], keys: Iterable[str]) -> str:
    for key in keys:
        value = _text(row.get(key))
        if value:
            return value
    return ""


def _segments_from_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("segments", "items", "rows", "translations", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
        # Common mapping id -> segment
        values = list(payload.values())
        if values and all(isinstance(x, dict) for x in values):
            return values
    return []


def _has_han(text: str) -> bool:
    return bool(re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", text))


def _category(source: str, target: str) -> str:
    joined = f"{source} {target}"
    if _has_han(source):
        return "han_source"
    if re.search(r"\b(?:Qi|Dao|Core|Sect|Realm|Foundation|Nascent|Golden|Spirit)\b", joined, re.I):
        return "cultivation_term"
    if re.search(r"\b\d+(?:[.,]\d+)?\b|https?://|\b[A-Z]{2,6}\b", joined):
        return "number_or_acronym"
    words = re.findall(r"\w+", source, re.UNICODE)
    if len(words) <= 4:
        return "short_phrase"
    if source.casefold() == target.casefold():
        return "identical_candidate"
    if re.search(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\b", source):
        return "proper_name"
    return "general"


def _stable_id(language: str, source: str, target: str, index: int) -> str:
    raw = f"{language}\n{source}\n{target}\n{index}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _content_sha256(value: str) -> str:
    return hashlib.sha256(_text(value).encode("utf-8")).hexdigest()


def approve_reference(
    row: dict[str, Any],
    *,
    approved_reference: str,
    provenance: str,
    reviewer_role: str = "local_human",
    review_note: str = "",
) -> dict[str, Any]:
    """Bind an independent review to the exact source, candidate and reference.

    Merely copying ``current_translation`` into ``approved_reference`` is not
    evidence. A caller must explicitly identify an independent provenance and
    this function records hashes so a later edit invalidates the approval.
    """

    method = _text(provenance).casefold()
    if method not in INDEPENDENT_REVIEW_PROVENANCE:
        raise ValueError("proveniencia de revisao independente invalida")
    reference = _text(approved_reference)
    if not reference:
        raise ValueError("referencia aprovada vazia")
    output = dict(row)
    output.update(
        {
            "approved_reference": reference,
            "manual_review": "approved",
            "review_provenance": method,
            "reviewer_confirmed": True,
            "reviewer_role": _text(reviewer_role) or "local_human",
            "reviewed_at_utc": _utc_now(),
            "reviewed_source_sha256": _content_sha256(_text(output.get("source"))),
            "reviewed_candidate_sha256": _content_sha256(
                _text(output.get("current_translation"))
            ),
            "reviewed_reference_sha256": _content_sha256(reference),
            "review_note": _text(review_note),
        }
    )
    return output


AUTOMATIC_REVIEW_PROVENANCE = "local_ai_independent"


def _base_language(value: str) -> str:
    return _text(value).casefold().replace("_", "-").split("-", 1)[0]


def _gold_language_target(language: str) -> str:
    value = _base_language(language)
    if value == "pt":
        return "pt-BR"
    if value == "en":
        return "en-US"
    return ""


def automatic_reference_warnings(
    row: dict[str, Any], reference: str, language: str
) -> list[str]:
    """Run deterministic checks before an independent reference can be accepted."""
    source = _text(row.get("source"))
    candidate = _text(row.get("current_translation"))
    reference = _text(reference)
    target_language = _gold_language_target(language)
    issues: list[str] = []
    if not target_language:
        return ["gold_reference_language_invalid"]
    if not source:
        issues.append("gold_reference_source_missing")
    if source and _normalize(source) == _normalize(candidate):
        issues.append("gold_original_source_required")
    if not candidate:
        issues.append("gold_reference_candidate_missing")
    if not reference:
        issues.append("gold_reference_empty")
    if _has_han(candidate):
        issues.append("han_leak_in_candidate")
    if _has_han(reference):
        issues.append("han_leak_in_reference")
    if not source or not candidate or not reference:
        return list(dict.fromkeys(issues))

    try:
        from novelfinder.services.translation_review_signals import review_signals

        context = row.get("review_source_context")
        context = context if isinstance(context, dict) else {}
        context_before = _text(context.get("before") or context.get("context_before"))
        context_after = _text(context.get("after") or context.get("context_after"))
        for label, text in (("candidate", candidate), ("reference", reference)):
            issues.extend(
                f"{label}:{warning}"
                for warning in review_signals(
                    source,
                    text,
                    target_language=target_language,
                    context_before=context_before,
                    context_after=context_after,
                )
            )
    except Exception as exc:
        issues.append(f"deterministic_reference_validation_unavailable:{type(exc).__name__}")
    return list(dict.fromkeys(issues))


def review_reference_automatically(
    row: dict[str, Any], *, language: str, evidence: dict[str, Any]
) -> dict[str, Any]:
    """Bind an independent AI review to the exact Gold row without implying human review."""
    from .independent_review_evidence import gold_inputs, validate_evidence

    lang = _base_language(language)
    if lang not in {"pt", "en"}:
        raise ValueError("GOLD_CORPUS_LANGUAGE_INVALID")
    if _text(row.get("language")) and _base_language(row["language"]) != lang:
        raise ValueError("GOLD_CORPUS_LANGUAGE_MISMATCH")
    inputs = gold_inputs(row, lang)
    if not validate_evidence(evidence, scope="gold", inputs=inputs):
        raise ValueError("AUTOMATIC_GOLD_EVIDENCE_MISMATCH")

    result = evidence.get("result") or {}
    decision = _text(result.get("decision")).casefold()
    if decision not in {"approved", "rejected", "deferred"}:
        raise ValueError("AUTOMATIC_GOLD_DECISION_INVALID")
    source = _text(row.get("source"))
    candidate = _text(row.get("current_translation"))
    reference = _text(result.get("reference"))
    confidence = result.get("confidence")
    if decision == "approved":
        if source and _normalize(source) == _normalize(candidate):
            raise ValueError("GOLD_ORIGINAL_SOURCE_REQUIRED")
        warnings = automatic_reference_warnings(row, reference, lang)
        if warnings:
            raise ValueError("DETERMINISTIC_VALIDATION_FAILED:AUTOMATIC_GOLD_REFERENCE_WARNINGS:" + ",".join(warnings[:12]))
        if (
            result.get("source_text_sufficient") is not True
            or isinstance(confidence, bool)
            or (confidence is not None and (
                not isinstance(confidence, (int, float))
                or not 0.98 <= float(confidence) <= 1.0
            ))
            or not reference
        ):
            raise ValueError("AUTOMATIC_GOLD_APPROVAL_EVIDENCE_INCOMPLETE")

    output = dict(row)
    output.update({
        "automatic_review": decision,
        "automatic_evidence": evidence,
        "automatic_review_reason": _text(result.get("reason")),
        "human_reviewed": False,
        "reviewer_confirmed": False,
        "reviewed_at_utc": _text(evidence.get("reviewed_at_utc")),
    })
    if decision == "approved":
        variants = [
            _text(value) for value in (row.get("accepted_variants") or [])
            if _text(value)
        ]
        if candidate and _normalize(candidate) != _normalize(reference) and candidate not in variants:
            variants.append(candidate)
        output.update({
            "approved_reference": reference,
            "accepted_variants": variants,
            "manual_review": "pending",
            "review_provenance": AUTOMATIC_REVIEW_PROVENANCE,
            "reviewer_role": AUTOMATIC_REVIEW_PROVENANCE,
            "reviewed_source_sha256": _content_sha256(source),
            "reviewed_candidate_sha256": _content_sha256(candidate),
            "reviewed_reference_sha256": _content_sha256(reference),
            "review_note": _text(result.get("reason")),
        })
    elif decision == "rejected":
        output["manual_review"] = "rejected"
    else:
        output["manual_review"] = "pending"
    return output


def load_translation_artifact(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    payload = json.loads(p.read_text(encoding="utf-8-sig"))
    rows = _segments_from_payload(payload)
    output: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        source = _first(row, ("source", "source_text", "original", "original_text", "text", "transcript"))
        target = _first(row, ("target", "target_text", "translation", "translated_text", "translated", "output"))
        if not source or not target:
            continue
        output.append({"index": i, "source": source, "target": target, "raw": row})
    return output


def select_candidate_rows(rows: list[dict[str, Any]], *, language: str, limit: int = policy_dynamic_value('dyn_26ad03713ca55cbe927715df', DEFAULT_LIMIT_PER_LANGUAGE)) -> list[dict[str, Any]]:
    limit = policy_dynamic_value('dyn_2a68b08151b472e0f809936a', max(10, min(int(limit), 50)))
    buckets: dict[str, list[dict[str, Any]]] = {}
    for item in rows:
        source = _text(item.get("source"))
        target = _text(item.get("target"))
        cat = _category(source, target)
        buckets.setdefault(cat, []).append(item)
    preferred = ("han_source", "proper_name", "cultivation_term", "number_or_acronym", "short_phrase", "identical_candidate", "general")
    selected: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    while len(selected) < limit:
        progressed = False
        for cat in preferred:
            bucket = buckets.get(cat) or []
            while bucket:
                item = bucket.pop(0)
                key = (_text(item.get("source")), _text(item.get("target")))
                if key in seen:
                    continue
                seen.add(key)
                selected.append({**item, "category": cat})
                progressed = True
                break
            if len(selected) >= limit:
                break
        if not progressed:
            break
    return selected


def build_review_corpus(*, pt_artifact: str | Path, en_artifact: str | Path, output: str | Path, limit_per_language: int = policy_dynamic_value('dyn_49dc4112cefb563ab882bdee', DEFAULT_LIMIT_PER_LANGUAGE)) -> dict[str, Any]:
    languages: dict[str, list[dict[str, Any]]] = {}
    for language, artifact in (("pt", pt_artifact), ("en", en_artifact)):
        rows = load_translation_artifact(artifact)
        picked = select_candidate_rows(rows, language=language, limit=limit_per_language)
        languages[language] = []
        for pos, item in enumerate(picked):
            source = _text(item["source"])
            target = _text(item["target"])
            languages[language].append({
                "id": _stable_id(language, source, target, pos),
                "language": language,
                "source": source,
                "current_translation": target,
                "category": item.get("category", "general"),
                "approved_reference": "",
                "accepted_variants": [],
                "manual_review": "pending",
                "review_provenance": "",
                "reviewer_confirmed": False,
                "reviewer_role": "",
                "reviewed_at_utc": "",
                "reviewed_source_sha256": "",
                "reviewed_candidate_sha256": "",
                "reviewed_reference_sha256": "",
                "review_note": "",
            })
    payload = {
        "version": GOLD_CORPUS_VERSION,
        "created_at_utc": _utc_now(),
        "status": "draft_unreviewed",
        "policy": {
            "real_project_segments_required": True,
            "manual_reference_required": True,
            "network_calls": 0,
            "automatic_stable_promotion": False,
        },
        "languages": languages,
    }
    _atomic_json(Path(output), payload)
    return payload


def _normalize(value: str) -> str:
    value = _text(value).casefold()
    value = re.sub(r"\s+", " ", value)
    value = re.sub(r"\s+([,.!?;:])", r"\1", value)
    return value.strip()


def _automatic_source_origin_valid(
    row: dict[str, Any],
    evidence: dict[str, Any],
    language: str,
    cache: dict[tuple[str, int, int, str], tuple[str, set[tuple[str, str]]]] | None = None,
) -> bool:
    origin = evidence.get("source_origin") or {}
    raw_path = _text(origin.get("origin_path"))
    expected_sha = _text(origin.get("origin_sha256")).casefold()
    if not raw_path or len(expected_sha) != 64 or origin.get("state") != "identified":
        return False
    try:
        path = Path(raw_path).resolve(strict=True)
        project = Path(__file__).resolve().parents[2]
        allowed = (project / "data" / "analyses", project / "data" / "youtube_archives")
        if path.is_symlink() or not path.is_file() or not any(
            path.is_relative_to(base.resolve()) for base in allowed
        ):
            return False
        stat = path.stat()
        if stat.st_size <= 0 or stat.st_size > 20_000_000:
            return False
        # Same-language exclusions depend on the target even for a shared artifact.
        target_language = _base_language(language)
        cache_key = (str(path), stat.st_size, stat.st_mtime_ns, target_language)
        cached = cache.get(cache_key) if cache is not None else None
        if cached is not None:
            cached_sha, pairs = cached
            if cached_sha != expected_sha:
                return False
        else:
            raw = path.read_bytes()
            actual_sha = hashlib.sha256(raw).hexdigest()
            if actual_sha != expected_sha:
                return False
            payload = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(payload, dict):
                return False
            source_language = _base_language(payload.get("source_language"))
            if source_language and source_language == target_language:
                return False
            pairs = set()
            for item in _segments_from_payload(payload):
                source = _first(item, ("text", "source", "source_text", "original", "original_text"))
                target = _first(item, ("translated_text", "target", "target_text", "translation", "translated"))
                if source and target:
                    pairs.add((source, target))
            if cache is not None:
                cache[cache_key] = (actual_sha, pairs)
        return (
            _text(row.get("source")),
            _text(row.get("current_translation")),
        ) in pairs
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return False


def _independent_review_valid(
    row: dict[str, Any],
    reference: str,
    source_origin_cache: dict[tuple[str, int, int, str], tuple[str, set[tuple[str, str]]]] | None = None,
) -> bool:
    provenance = _text(row.get("review_provenance")).casefold()
    if provenance in INDEPENDENT_REVIEW_PROVENANCE:
        if row.get("reviewer_confirmed") is not True:
            return False
    elif provenance == AUTOMATIC_REVIEW_PROVENANCE:
        from .independent_review_evidence import gold_inputs, validate_evidence

        lang = _base_language(row.get("language"))
        if lang not in {"pt", "en"} or row.get("automatic_review") != "approved":
            return False
        evidence = row.get("automatic_evidence")
        inputs = gold_inputs(row, lang)
        if (
            not validate_evidence(evidence, scope="gold", inputs=inputs)
            or not _automatic_source_origin_valid(
                row, evidence, lang, cache=source_origin_cache
            )
        ):
            return False
        result = evidence.get("result") or {}
        confidence = result.get("confidence")
        if (
            result.get("decision") != "approved"
            or result.get("source_text_sufficient") is not True
            or _text(result.get("reference")) != _text(reference)
            or isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0.98 <= float(confidence) <= 1.0
            or row.get("human_reviewed") is not False
            or automatic_reference_warnings(row, reference, lang)
        ):
            return False
    else:
        return False

    expected = {
        "reviewed_source_sha256": _content_sha256(_text(row.get("source"))),
        "reviewed_candidate_sha256": _content_sha256(
            _text(row.get("current_translation"))
        ),
        "reviewed_reference_sha256": _content_sha256(reference),
    }
    return all(_text(row.get(key)).casefold() == value for key, value in expected.items())


def certify_language(
    entries: list[dict[str, Any]],
    *,
    language: str = "",
    min_cases: int = 20,
    source_origin_cache: dict[tuple[str, int, int, str], tuple[str, set[tuple[str, str]]]] | None = None,
) -> dict[str, Any]:
    source_origin_cache = source_origin_cache if source_origin_cache is not None else {}
    batch_language = _base_language(language)
    total = len(entries)
    reviewed = 0
    passed = 0
    failures: list[dict[str, str]] = []
    for row in entries:
        rid = _text(row.get("id")) or "unknown"
        # Legacy human reviews can lack a language. Never count an explicit mismatch.
        if batch_language and _text(row.get("language")) and _base_language(row["language"]) != batch_language:
            failures.append({"id": rid, "reason": "gold_language_mismatch"})
            continue
        review = _text(row.get("manual_review")).casefold()
        automatic_review = _text(row.get("automatic_review")).casefold()
        reference = _text(row.get("approved_reference"))
        independently_reviewed = (
            review == "approved"
            or (
                automatic_review == "approved"
                and _text(row.get("review_provenance")).casefold()
                == AUTOMATIC_REVIEW_PROVENANCE
            )
        )
        if not independently_reviewed or not reference:
            failures.append({"id": rid, "reason": "independent_reference_pending"})
            continue
        try:
            evidence_valid = _independent_review_valid(
                row, reference, source_origin_cache=source_origin_cache
            )
        except Exception:
            evidence_valid = False
        if not evidence_valid:
            failures.append({"id": rid, "reason": "independent_review_evidence_missing"})
            continue
        reviewed += 1
        current = _normalize(_text(row.get("current_translation")))
        if batch_language in {"pt", "en"} and _has_han(current):
            failures.append({"id": rid, "reason": "han_leak_in_target"})
            continue
        accepted = {_normalize(reference)}
        for variant in row.get("accepted_variants") or []:
            if _text(variant):
                accepted.add(_normalize(_text(variant)))
        if current in accepted:
            passed += 1
        else:
            failures.append({"id": rid, "reason": "translation_differs_from_approved_reference"})
    readiness = "functional" if total >= min_cases and reviewed == total and passed == total else "not_tested"
    return {
        "readiness": readiness,
        "total": total,
        "reviewed": reviewed,
        "passed": passed,
        "failed": total - passed,
        "minimum_required": min_cases,
        "failures": failures[:50],
    }


def certify_corpus(path: str | Path, *, min_cases_per_language: int = 20) -> dict[str, Any]:
    p = Path(path)
    payload = json.loads(p.read_text(encoding="utf-8-sig"))
    languages = payload.get("languages") if isinstance(payload, dict) else None
    if not isinstance(languages, dict):
        raise ValueError("Corpus inválido: languages ausente")
    pt = certify_language(
        list(languages.get("pt") or []), language="pt", min_cases=min_cases_per_language
    )
    en = certify_language(
        list(languages.get("en") or []), language="en", min_cases=min_cases_per_language
    )
    overall = "functional" if pt["readiness"] == "functional" and en["readiness"] == "functional" else "not_tested"
    report = {
        "version": GOLD_CORPUS_VERSION,
        "timestamp_utc": _utc_now(),
        "readiness": overall,
        "portuguese_gold_corpus": pt,
        "english_gold_corpus": en,
        "stable_evidence_allowed": overall == "functional",
        "independent_review_required": True,
        "accepted_review_provenance": sorted(
            INDEPENDENT_REVIEW_PROVENANCE | {AUTOMATIC_REVIEW_PROVENANCE}
        ),
        "source": str(p),
    }
    report_path = p.with_name(p.stem + "_certification.json")
    _atomic_json(report_path, report)
    return report


def record_stable_evidence(root: str | Path, report: dict[str, Any]) -> dict[str, Any]:
    root_path = Path(root).resolve()
    try:
        from novelfinder.services.stability_certification import record_runtime_evidence
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("Foundation 5 Stability Certification não está disponível") from exc
    for key in ("portuguese_gold_corpus", "english_gold_corpus"):
        item = report.get(key) or {}
        readiness = "functional" if report.get("stable_evidence_allowed") and item.get("readiness") == "functional" else "not_tested"
        record_runtime_evidence(root_path, key, readiness,
            total=item.get("total", 0), reviewed=item.get("reviewed", 0), passed=item.get("passed", 0),
            source=report.get("source", ""), corpus_version=GOLD_CORPUS_VERSION)
    return report


def reference_review_approved(row: dict[str, Any]) -> bool:
    """True only for a row whose reference review is already approved.

    Conservative on purpose: an approved reference text plus an explicit
    approval marker. Pending/deferred/rejected rows are not preserved as
    approved and may receive recovered context.
    """
    if not isinstance(row, dict):
        return False
    if not _text(row.get("approved_reference")):
        return False
    if row.get("reviewer_confirmed") is True:
        return True
    if _text(row.get("manual_review")).casefold() in {"approved", "confirmed"}:
        return True
    return _text(row.get("automatic_review")).casefold() == "approved" and bool(
        row.get("automatic_evidence")
    )
