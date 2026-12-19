"""On-demand, local-only Portuguese study draft with verified Chinese context.

A draft is *never* a review decision, Gold example, training sample, dubbing
authorization, or reason to mutate source/production translation artifacts.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from novelfinder.services.language_study_human_review import _source
from novelfinder.services.study_context_window import study_context_window
from novelfinder.services.translation_review_signals import review_signals


def _ensure_local_ollama():
    endpoint = str(os.getenv("NOVELFINDER_OLLAMA_URL") or "http://127.0.0.1:11434/api").strip()
    parsed = urlsplit(endpoint)
    if (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 11434)):
        raise ValueError("STUDY_SUGGESTION_REQUIRES_LOCAL_OLLAMA")
    return str(os.getenv("NOVELFINDER_OLLAMA_TRANSLATION_MODEL") or "qwen3.5:4b")


def suggest_study_portuguese(
    root: str | Path, *, source_path: str | Path, source_sha256: str,
    row_index: int, translator=None,
) -> dict:
    """Return an ephemeral, human-review-only suggestion for exactly one row.

    Neighbor translations are never sent. Adjacent Mandarin is included solely
    to help interpret omitted pronouns/fragmented dialogue, with a strict time
    limit and no claim that the speaker/scene is shared.
    """
    model = _ensure_local_ollama()
    path, digest, rows = _source(root, source_path)
    if digest != source_sha256:
        raise ValueError("STUDY_SUGGESTION_SOURCE_CHANGED")
    if type(row_index) is not int or not 0 <= row_index < len(rows):
        raise ValueError("INVALID_STUDY_SUGGESTION_INDEX")
    original = rows[row_index]
    if not isinstance(original, dict):
        raise ValueError("INVALID_STUDY_SUGGESTION_ROW")
    chinese = str(original.get("zh") or "").strip()
    previous_pt = str(original.get("pt-BR") or "").strip()
    if not chinese or len(chinese) > 1200:
        raise ValueError("INVALID_STUDY_SUGGESTION_SOURCE")
    context = study_context_window(
        root, source_path=path, source_sha256=digest, row_index=row_index
    )
    # Give the model ONLY surrounding source-language text. The neighboring
    # pt/en subtitles are unverified and must not leak into the expected answer.
    before = str((context.get("previous") or {}).get("zh") or "")
    after = str((context.get("next") or {}).get("zh") or "")
    from novelfinder.services.translation_terminology_memory import approved_study_prompt_examples
    glossary = approved_study_prompt_examples(
        root, source_language="zh-CN", target_language="pt-BR",
        source_text=chinese, limit=3,
    )
    if translator is None:
        from novelfinder.services.translation import _translate_ollama_contextual_segments
        translator = _translate_ollama_contextual_segments
    diagnostics = {}
    answer = translator(
        [SimpleNamespace(id=1, text=chinese)],
        source_language="zh-CN", target_language="pt-BR", diagnostics=diagnostics,
        context_by_id={1: {"before": before, "after": after}},
        glossary=glossary,
    )
    # An LLM call may take seconds. Revalidate the *same bytes* after it returns
    # so an edited source file can never receive an apparently valid old draft.
    _p, latest, _rows = _source(root, source_path)
    if latest != digest:
        raise ValueError("STUDY_SUGGESTION_SOURCE_CHANGED_DURING_INFERENCE")
    suggestion = str(answer.get(1) or "").strip() if isinstance(answer, dict) else ""
    if not suggestion or len(suggestion) > 2400:
        raise ValueError("OLLAMA_STUDY_SUGGESTION_UNAVAILABLE")
    previous_flags = review_signals(chinese, previous_pt, target_language="pt-BR")
    suggested_flags = review_signals(chinese, suggestion, target_language="pt-BR")
    return {
        "status": "draft_only", "source_sha256": digest,
        "row_index": row_index, "timestamp": str(original.get("timestamp") or ""),
        "original_chinese": chinese, "original_portuguese": previous_pt,
        "suggested_portuguese": suggestion,
        "original_review_warnings": previous_flags,
        "suggestion_review_warnings": suggested_flags,
        "context_before_sent": bool(before), "context_after_sent": bool(after),
        "neighbor_translations_sent": False,
        "confirmed_same_speaker": False,
        "confirmed_same_scene": False,
        "local_only": True, "ollama_model": model,
        "human_approval": False, "training_performed": False,
        "gold_corpus_modified": False, "production_modified": False,
        "authorizes_dubbing": False, "authorizes_publication": False,
        "suggestion_sha256": hashlib.sha256(suggestion.encode("utf-8")).hexdigest(),
    }


if __name__ == "__main__":
    import argparse
    import json
    from novelfinder.services.language_study_human_review import list_study_cases
    parser = argparse.ArgumentParser(description="Local-only draft; never approves translations")
    parser.add_argument("--row-index", type=int, default=4)
    options = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    candidates = list_study_cases(root, limit=200)
    matches = [item for item in candidates if item["row_index"] == options.row_index]
    if len(matches) != 1:
        raise SystemExit("Study row not available or ambiguous")
    item = matches[0]
    print(json.dumps(suggest_study_portuguese(
        root, source_path=item["source_path"], source_sha256=item["source_sha256"],
        row_index=item["row_index"],
    ), ensure_ascii=False))
