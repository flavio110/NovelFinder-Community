from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from novelfinder.services.subtitle_quality import (
    classify_unchanged_translation,
    contains_internal_translation_markup,
    has_blocking_quality_issue,
    is_acceptable_translation,
    text_likely_english,
    text_likely_portuguese,
    translation_quality_issues,
)


TRANSLATION_STABILITY_SUITE_VERSION = "1.0.1-rc1-foundation-2"


@dataclass(frozen=True, slots=True)
class TranslationGateCase:
    identifier: str
    category: str
    source: str
    translated: str
    target_language: str
    expected_acceptable: bool


CASES: tuple[TranslationGateCase, ...] = (
    TranslationGateCase("name_01", "proper_name", "Lin Fan", "Lin Fan", "en-US", True),
    TranslationGateCase("name_02", "proper_name", "Ji Wushuang", "Ji Wushuang", "en-US", True),
    TranslationGateCase("name_03", "proper_name", "Qianjin Tower", "Qianjin Tower", "en-US", True),
    TranslationGateCase("name_04", "cultivation_term", "Golden Core", "Golden Core", "en-US", True),
    TranslationGateCase("name_05", "cultivation_term", "Nascent Soul", "Nascent Soul", "en-US", True),
    TranslationGateCase("name_06", "proper_name", "Zhou Buning", "Zhou Buning", "en-US", True),
    TranslationGateCase("code_01", "neutral_code", "MIAB-147", "MIAB-147", "en-US", True),
    TranslationGateCase("code_02", "neutral_code", "VIP", "VIP", "pt-BR", True),
    TranslationGateCase("code_03", "neutral_code", "2026", "2026", "en-US", True),
    TranslationGateCase("code_04", "neutral_code", "https://example.com", "https://example.com", "en-US", True),
    TranslationGateCase("code_05", "neutral_code", "4090 Ti", "4090 Ti", "en-US", True),
    TranslationGateCase("code_06", "neutral_code", "GPU", "GPU", "pt-BR", True),
    TranslationGateCase("code_07", "neutral_code", "...", "...", "en-US", True),
    TranslationGateCase("en_identity_01", "english_identity", "Hello.", "Hello.", "en-US", True),
    TranslationGateCase("en_identity_02", "english_identity", "I am here.", "I am here.", "en-US", True),
    TranslationGateCase("en_identity_03", "english_identity", "You are late.", "You are late.", "en-US", True),
    TranslationGateCase("en_identity_04", "english_identity", "The gate is open.", "The gate is open.", "en-US", True),
    TranslationGateCase("en_identity_05", "english_identity", "No.", "No.", "en-US", True),
    TranslationGateCase("en_identity_06", "english_identity", "Stop!", "Stop!", "en-US", True),
    TranslationGateCase("en_identity_07", "english_identity", "Thank you.", "Thank you.", "en-US", True),
    TranslationGateCase("en_identity_08", "english_identity", "Where are we?", "Where are we?", "en-US", True),
    TranslationGateCase("en_identity_09", "english_identity", "This is impossible.", "This is impossible.", "en-US", True),
    TranslationGateCase("en_identity_10", "english_identity", "We will return tomorrow.", "We will return tomorrow.", "en-US", True),
    TranslationGateCase("en_identity_11", "english_identity", "Come here.", "Come here.", "en-US", True),
    TranslationGateCase("en_identity_12", "english_identity", "Are you willing?", "Are you willing?", "en-US", True),
    TranslationGateCase("pt_identity_01", "portuguese_identity", "Olá.", "Olá.", "pt-BR", True),
    TranslationGateCase("pt_identity_02", "portuguese_identity", "Não.", "Não.", "pt-BR", True),
    TranslationGateCase("pt_identity_03", "portuguese_identity", "Você voltou.", "Você voltou.", "pt-BR", True),
    TranslationGateCase("pt_identity_04", "portuguese_identity", "Vamos agora.", "Vamos agora.", "pt-BR", True),
    TranslationGateCase("zh_block_01", "han_untranslated", "你好", "你好", "en-US", False),
    TranslationGateCase("zh_block_02", "han_untranslated", "林凡", "林凡", "en-US", False),
    TranslationGateCase("zh_block_03", "han_untranslated", "天道", "天道", "pt-BR", False),
    TranslationGateCase("zh_block_04", "han_untranslated", "他终于回来了", "他终于回来了", "en-US", False),
    TranslationGateCase("zh_block_05", "han_untranslated", "修仙", "修仙", "pt-BR", False),
    TranslationGateCase("wrong_identity_01", "wrong_language_identity", "Você está atrasado.", "Você está atrasado.", "en-US", False),
    TranslationGateCase("wrong_identity_02", "wrong_language_identity", "Não é nada.", "Não é nada.", "en-US", False),
    TranslationGateCase("wrong_identity_03", "wrong_language_identity", "Vamos agora.", "Vamos agora.", "en-US", False),
    TranslationGateCase("wrong_identity_04", "wrong_language_identity", "Open the gate.", "Open the gate.", "pt-BR", False),
    TranslationGateCase("empty_01", "missing", "你好", "", "en-US", False),
    TranslationGateCase("empty_02", "missing", "Hello", "", "pt-BR", False),
    TranslationGateCase(
        "leak_01",
        "prompt_leak",
        "Heaven makes a chessboard",
        "<FONTE>Heaven makes a chessboard</FONTE>",
        "pt-BR",
        False,
    ),
    TranslationGateCase(
        "loop_01",
        "degenerate_repetition",
        "他不停地说话",
        "fala fala fala fala fala fala fala fala fala fala fala fala",
        "pt-BR",
        False,
    ),
    TranslationGateCase(
        "loop_02",
        "degenerate_repetition",
        "He kept calling her name.",
        "name name name name name name name name name name name name",
        "en-US",
        False,
    ),
    TranslationGateCase("good_pt_01", "valid_translation", "你好", "Olá.", "pt-BR", True),
    TranslationGateCase("good_pt_02", "valid_translation", "他回来了", "Ele voltou.", "pt-BR", True),
    TranslationGateCase("good_pt_03", "valid_translation", "你是谁", "Quem é você?", "pt-BR", True),
    TranslationGateCase("good_en_01", "valid_translation", "你好", "Hello.", "en-US", True),
    TranslationGateCase("good_en_02", "valid_translation", "他回来了", "He returned.", "en-US", True),
    TranslationGateCase("good_en_03", "valid_translation", "你是谁", "Who are you?", "en-US", True),
    TranslationGateCase("romanized_01", "ambiguous_romanization", "xiao di huo", "xiao di huo", "en-US", False),
)


def run_translation_gate_suite() -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    failures: list[str] = []
    for case in CASES:
        issues = translation_quality_issues(
            case.source,
            case.translated,
            target_language=case.target_language,
        )
        acceptable = is_acceptable_translation(
            case.source,
            case.translated,
            target_language=case.target_language,
        )
        passed = acceptable is case.expected_acceptable
        if not passed:
            failures.append(case.identifier)
        identity = classify_unchanged_translation(
            case.source,
            case.translated,
            target_language=case.target_language,
        )
        rows.append(
            {
                **asdict(case),
                "actual_acceptable": acceptable,
                "blocking": has_blocking_quality_issue(issues),
                "issues": issues,
                "identity": identity,
                "english_likelihood": text_likely_english(case.source),
                "portuguese_likelihood": text_likely_portuguese(case.source),
                "markup_leak": contains_internal_translation_markup(case.translated),
                "passed": passed,
            }
        )
    categories: dict[str, dict[str, int]] = {}
    for row in rows:
        category = str(row["category"])
        bucket = categories.setdefault(
            category,
            {"total": 0, "passed": 0, "failed": 0},
        )
        bucket["total"] += 1
        bucket["passed" if row["passed"] else "failed"] += 1
    return {
        "version": TRANSLATION_STABILITY_SUITE_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "total": len(rows),
        "passed": len(rows) - len(failures),
        "failed": len(failures),
        "ok": not failures,
        "failure_ids": failures,
        "categories": categories,
        "cases": rows,
        "expensive_translation_executed": False,
        "network_calls": 0,
    }
