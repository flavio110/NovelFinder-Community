"""Generate isolated local Ollama candidate drafts for source-bound repair queue."""
from __future__ import annotations
import argparse
import hashlib
import json
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services.subtitle_quality import has_blocking_quality_issue
from novelfinder.services.translation_review_signals import review_signals
from novelfinder.services.translation_auto_judge import (
    SEMANTIC_JUDGE_POLICY_VERSION,
    is_semantic_review_temporarily_unavailable,
    judge_candidates,
)
from novelfinder.services.translation_semantic_constraints import source_semantic_constraints


def _semantic_review_is_accepted(review):
    if (
        not isinstance(review, dict)
        or review.get("decision") != "accepted"
        or review.get("semantic_policy_version") != SEMANTIC_JUDGE_POLICY_VERSION
    ):
        return False
    source_facts = review.get("source_facts")
    candidate_facts = review.get("candidate_facts")
    if not isinstance(source_facts, list) or not any(isinstance(x, str) and x.strip() for x in source_facts):
        return False
    if not isinstance(candidate_facts, list) or not any(isinstance(x, str) and x.strip() for x in candidate_facts):
        return False
    if not str(review.get("reason") or "").strip():
        return False
    return all(
        isinstance(review.get(key), list) and not review[key]
        for key in ("omissions", "additions", "uncertainties")
    )


def _draft_candidate_sha256(source, candidate):
    return hashlib.sha256(
        (str(source or "") + "\0" + str(candidate or "").strip() + "\0pt-BR").encode("utf-8")
    ).hexdigest()


def run(root, *, limit=19, translator=None, semantic_judge=None, max_attempts_per_segment=2):
    root = Path(root)
    queue_path = root / "data/learning/translation_repair_queue_E522fT8qqkM.json"
    queue = json.loads(queue_path.read_text(encoding="utf-8"))
    source_path = Path(queue["source_translation"])
    fingerprint = queue["source_sha256"]
    source_bytes = source_path.read_bytes()
    if hashlib.sha256(source_bytes).hexdigest() != fingerprint:
        raise ValueError("SOURCE_TRANSLATION_CHANGED")
    source_rows = json.loads(source_bytes.decode("utf-8-sig"))["segments"]
    source_by_id = {row["id"]: row for row in source_rows}
    if len(source_by_id) != len(source_rows):
        raise ValueError("DUPLICATE_SOURCE_IDS")
    if translator is None:
        from novelfinder.services.translation import _translate_ollama_contextual_segments
        translator = _translate_ollama_contextual_segments
    if semantic_judge is None:
        semantic_judge = judge_candidates
    eligible = [row for row in queue["queue"] if row["category"] == "translate_targeted"]
    if len(eligible) != 19 or queue["blocker_count"] != 27:
        raise ValueError("REPAIR_SCOPE_CHANGED")
    if limit < 1 or limit > 19:
        raise ValueError("BAD_LIMIT")
    if max_attempts_per_segment < 1 or max_attempts_per_segment > 8:
        raise ValueError("BAD_ATTEMPTS_PER_SEGMENT")

    result_path = root / "data/learning/translation_repair_suggestions_E522fT8qqkM.json"
    if result_path.exists():
        previous = json.loads(result_path.read_text(encoding="utf-8"))
        if previous.get("source_sha256") != fingerprint:
            raise ValueError("EXISTING_DRAFT_DIFFERENT_SOURCE")
        attempts = previous.get("attempts", {})
        if not isinstance(attempts, dict):
            attempts = {}
        if any(int(identifier) not in {row["segment_id"] for row in eligible} for identifier in attempts):
            raise ValueError("UNEXPECTED_PROPOSAL_ID")
        legacy_unjudged_attempts = previous.get("legacy_unjudged_attempts", {})
        if not isinstance(legacy_unjudged_attempts, dict):
            legacy_unjudged_attempts = {}
        attempt_history = previous.get("attempt_history", {})
        if not isinstance(attempt_history, dict):
            attempt_history = {}
        for history_id, rows in list(attempt_history.items()):
            if not isinstance(rows, list):
                continue
            normalized_rows = []
            for row in rows:
                if isinstance(row, dict) and (
                    is_semantic_review_temporarily_unavailable(row)
                    or is_semantic_review_temporarily_unavailable(row.get("semantic_judge"))
                ):
                    row = {**row, "decision": "unavailable"}
                normalized_rows.append(row)
            attempt_history[history_id] = normalized_rows
        duplicate_candidate_skips = previous.get("duplicate_candidate_skips_by_id", {})
        if not isinstance(duplicate_candidate_skips, dict):
            duplicate_candidate_skips = {}
        for key, attempt in list(attempts.items()):
            if not isinstance(attempt, dict):
                attempts.pop(key)
                continue
            if attempt.get("decision") == "accepted" and not _semantic_review_is_accepted(
                attempt.get("semantic_judge")
            ):
                legacy_unjudged_attempts.setdefault(key, attempt)
                attempts.pop(key)
                continue
            if is_semantic_review_temporarily_unavailable(attempt.get("semantic_judge")):
                continue
            decision = str(attempt.get("decision") or "")
            if decision not in {"rejected", "accepted"}:
                continue
            candidate = str(attempt.get("suggestion") or "").strip()
            if not candidate:
                continue
            candidate_sha256 = str(attempt.get("candidate_sha256") or "")
            if not candidate_sha256:
                candidate_sha256 = _draft_candidate_sha256(attempt.get("source"), candidate)
            bucket = attempt_history.setdefault(key, [])
            if not isinstance(bucket, list):
                bucket = []
                attempt_history[key] = bucket
            existing_history = next(
                (
                    row for row in bucket
                    if isinstance(row, dict)
                    and row.get("candidate_sha256") == candidate_sha256
                    and row.get("decision") == decision
                ),
                None,
            )
            semantic_review = attempt.get("semantic_judge")
            history_row = {
                "candidate_sha256": candidate_sha256,
                "candidate": candidate,
                "decision": decision,
                "reason": str(
                    (semantic_review or {}).get("reason")
                    or "previous_candidate_rejected"
                )[:300],
                "attempt_number": attempt.get("attempt_number"),
            }
            if isinstance(semantic_review, dict):
                history_row["semantic_judge"] = dict(semantic_review)
            prior_signals = attempt.get("review_signals")
            if isinstance(prior_signals, list):
                history_row["review_signals"] = list(prior_signals[:8])
            if existing_history is None:
                bucket.append(history_row)
            else:
                existing_history.update(history_row)
    else:
        attempts = {}
        attempt_history = {}
        legacy_unjudged_attempts = {}
        duplicate_candidate_skips = {}

    for record in eligible[:limit]:
        sid = record["segment_id"]
        key = str(sid)
        current_attempt = attempts.get(key)
        if (
            isinstance(current_attempt, dict)
            and current_attempt.get("decision") == "accepted"
            and _semantic_review_is_accepted(current_attempt.get("semantic_judge"))
        ):
            continue
        source = record["source"]
        before = " ".join(row["source"] for row in record["context_before"])
        after = " ".join(row["source"] for row in record["context_after"])
        original_row = source_by_id.get(sid)
        if not original_row or original_row.get("text") != source:
            raise ValueError("QUEUE_SOURCE_SEGMENT_CHANGED")
        item = SimpleNamespace(
            id=sid,
            text=source,
            start=float(original_row["start"]),
            end=float(original_row["end"]),
        )
        history = attempt_history.setdefault(key, [])
        if not isinstance(history, list):
            history = []
            attempt_history[key] = history
        rejected_candidates = [
            {
                "candidate": str(entry.get("candidate") or "")[:240],
                "reason": str(entry.get("reason") or "")[:300],
                "review": dict(entry.get("semantic_judge"))
                if isinstance(entry.get("semantic_judge"), dict) else {},
            }
            for entry in history
            if isinstance(entry, dict)
            and entry.get("decision") == "rejected"
            and str(entry.get("candidate") or "").strip()
        ]
        rejected_hashes = {
            str(entry.get("candidate_sha256") or "")
            for entry in history
            if isinstance(entry, dict) and entry.get("decision") == "rejected"
        }
        attempted_candidate_hashes = set()

        for attempt_number in range(1, max_attempts_per_segment + 1):
            diagnostics = {}
            try:
                translated = translator(
                    [item],
                    source_language="zh-CN",
                    target_language="pt-BR",
                    diagnostics=diagnostics,
                    context_by_id={sid: {"before": before, "after": after}},
                    rejected_history_by_id={sid: list(rejected_candidates)},
                    ollama_model="qwen3.5:4b",
                )
            except Exception as exc:
                translated = {}
                diagnostics["translation_error"] = f"{type(exc).__name__}: {exc}"[:300]
            candidate = ""
            if isinstance(translated, dict):
                candidate = str(translated.get(sid, translated.get(str(sid), "")) or "").strip()
            issues = review_signals(source, candidate, target_language="pt-BR")
            candidate_sha256 = _draft_candidate_sha256(source, candidate) if candidate else ""
            if candidate and (
                candidate_sha256 in rejected_hashes
                or candidate_sha256 in attempted_candidate_hashes
            ):
                duplicate_candidate_skips[key] = int(duplicate_candidate_skips.get(key) or 0) + 1
                break
            if candidate:
                attempted_candidate_hashes.add(candidate_sha256)

            deterministic_accepted = bool(candidate) and not has_blocking_quality_issue(issues)
            semantic_review = None
            semantic_stats = {}
            if deterministic_accepted:
                from novelfinder.services.translation_auto_judge import rejection_evidence_context
                previous_rejection_context = []
                for prior in rejected_candidates[-8:]:
                    evidence = rejection_evidence_context(prior.get("review"))
                    history_row = {
                        "candidate": str(prior.get("candidate") or "")[:240],
                        "reason": str(prior.get("reason") or evidence.pop("reason", "") or "")[:240],
                    }
                    history_row.update({
                        key: value for key, value in evidence.items()
                        if key in {"omissions", "additions", "uncertainties"}
                    })
                    previous_rejection_context.append(history_row)
                judge_row = {
                    "id": sid,
                    "source": source,
                    "candidate": candidate,
                    "target_language": "pt-BR",
                    "semantic_constraints": source_semantic_constraints(
                        source, target_language="pt-BR"
                    )[:16],
                    "context_before": before[:500],
                    "context_after": after[:500],
                    "previous_rejections": previous_rejection_context,
                }
                try:
                    judged, semantic_stats = semantic_judge([judge_row])
                    semantic_review = judged.get(sid) if isinstance(judged, dict) else None
                except Exception as exc:
                    semantic_review = {
                        "decision": "rejected",
                        "reason": f"semantic_judge_unavailable:{type(exc).__name__}",
                        "source_facts": [],
                        "candidate_facts": [],
                        "omissions": [],
                        "additions": [],
                        "uncertainties": ["avaliacao_local_indisponivel"],
                    }
                    semantic_stats = {"status": "unavailable", "error_count": 1}
            if semantic_review is None:
                if not candidate:
                    reason = "candidate_unavailable"
                elif not deterministic_accepted:
                    reason = "deterministic_quality_gate_rejected: " + "; ".join(issues[:5])
                else:
                    reason = "semantic_judge_missing_candidate_review"
                semantic_review = {
                    "decision": "rejected",
                    "reason": reason,
                    "source_facts": [],
                    "candidate_facts": [],
                    "omissions": [],
                    "additions": [],
                    "uncertainties": (
                        ["deterministic_gate_failed"] if candidate else ["candidate_empty"]
                    ),
                }

            temporarily_unavailable = is_semantic_review_temporarily_unavailable(semantic_review)
            accepted = deterministic_accepted and _semantic_review_is_accepted(semantic_review)
            reason = str(semantic_review.get("reason") or "automatic_candidate_rejected")[:300]
            attempt = {
                "segment_id": sid,
                "attempt_number": attempt_number,
                "decision": "accepted" if accepted else "rejected",
                "status": (
                    "accepted_isolated_candidate"
                    if accepted else (
                        "semantic_review_unavailable_retryable"
                        if temporarily_unavailable else "rejected_automatic_repair_required"
                    )
                ),
                "suggestion": candidate or None,
                "candidate_sha256": candidate_sha256 or None,
                "review_signals": issues,
                "semantic_judge": semantic_review,
                "semantic_judge_stats": semantic_stats,
                "source": source,
                "original_translation": record["current_translation"],
                "model": "qwen3.5:4b",
                "local_only": True,
                "applied": False,
                "actual_duration_seconds": round(max(0.0, item.end - item.start), 3),
                "rejection_details": diagnostics.get("ollama_rejection_details", [])[:6],
                "rejection_counts": {
                    name: value
                    for name, value in diagnostics.items()
                    if name in (
                        "ollama_rejected_quality",
                        "ollama_single_retry_rejected",
                        "ollama_invalid_id_contract",
                        "ollama_errors",
                        "ollama_batch_json_errors",
                        "ollama_single_retry_errors",
                    )
                    and isinstance(value, int)
                },
                "translation_error": str(diagnostics.get("translation_error") or "")[:300],
            }
            attempts[key] = attempt
            history.append({
                "candidate_sha256": candidate_sha256 or None,
                "candidate": candidate or None,
                "decision": "unavailable" if temporarily_unavailable else attempt["decision"],
                "reason": reason,
                "attempt_number": attempt_number,
                "semantic_judge": dict(semantic_review),
                "review_signals": list(issues[:8]),
            })
            source_after = hashlib.sha256(source_path.read_bytes()).hexdigest()
            if source_after != fingerprint:
                raise RuntimeError("SOURCE_CHANGED_DURING_INFERENCE")
            saved = {
                "protocol": "novelfinder_selective_translation_drafts_v2",
                "created_or_updated_at_utc": datetime.now(timezone.utc).isoformat(),
                "source_sha256": fingerprint,
                "model": "qwen3.5:4b",
                "target_ids": [row["segment_id"] for row in eligible],
                "attempted_count": len(attempts),
                "candidate_attempt_count": sum(
                    len([entry for entry in rows if isinstance(entry, dict) and entry.get("candidate_sha256")])
                    for rows in attempt_history.values()
                    if isinstance(rows, list)
                ),
                "draft_available_count": sum(
                    row.get("decision") == "accepted"
                    and _semantic_review_is_accepted(row.get("semantic_judge"))
                    for row in attempts.values()
                    if isinstance(row, dict)
                ),
                "rejected_count": sum(
                    row.get("decision") != "accepted"
                    for row in attempts.values()
                    if isinstance(row, dict)
                ),
                "duplicate_candidate_skips_by_id": duplicate_candidate_skips,
                "human_approval": False,
                "production_modified": False,
                "dubbing_authorized": False,
                "publication_authorized": False,
                "attempts": attempts,
                "attempt_history": attempt_history,
                "legacy_unjudged_attempts": legacy_unjudged_attempts,
            }
            atomic_write_json(result_path, saved, indent=2)
            if accepted or not candidate:
                break
            if not temporarily_unavailable:
                rejected_candidates.append({
                    "candidate": candidate[:240],
                    "reason": reason,
                    "review": dict(semantic_review),
                })
                rejected_hashes.add(candidate_sha256)
    if result_path.exists():
        source_after = hashlib.sha256(source_path.read_bytes()).hexdigest()
        if source_after != fingerprint:
            raise RuntimeError("SOURCE_CHANGED_DURING_INFERENCE")
        saved = json.loads(result_path.read_text(encoding="utf-8"))
        saved["duplicate_candidate_skips_by_id"] = duplicate_candidate_skips
        saved["created_or_updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        atomic_write_json(result_path, saved, indent=2)
    return result_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=19)
    parser.add_argument("--attempts-per-segment", type=int, default=2)
    args = parser.parse_args()
    print(
        "OUTPUT",
        run(
            Path(__file__).resolve().parents[2],
            limit=args.limit,
            max_attempts_per_segment=args.attempts_per_segment,
        ),
        flush=True,
    )


