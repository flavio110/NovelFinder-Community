"""Fail-closed selection of local translation candidates.

Planning only: this module does not call models, modify source, or set approval flags.
The caller must validate every candidate against current source and quality gates.
"""
from __future__ import annotations
from dataclasses import dataclass

_SIMPLE_ZH = frozenset({
    "你好", "谢谢", "对不起", "为什么", "明天见", "我不知道",
})
_HIGH_RISK_MARKERS = (
    "侯府", "养女", "嫡女", "亲生", "姨娘", "姑娘", "皇帝",
    "妹妹", "姐姐", "金", "斤", "万", "亿", "两", "元",
    "毒", "死", "嫁", "休书", "银", "侯", "债",
)
_SENSITIVITY_CASES = frozenset({"快走", "我知道了", "走吧"})


@dataclass(frozen=True)
class TranslationRoute:
    state: str
    engines: tuple[str, ...]
    reason: str
    requires_full_validation: bool = True
    approves_translation: bool = False
    permits_dubbing: bool = False


def choose_local_translation_route(
    source: str, target_language: str, *,
    source_proof_verified: bool = False, worker_healthy: bool = False,
    qwen_9b_benchmarked: bool = False,
) -> TranslationRoute:
    """Return safe ordered candidates, never acceptance or operational permission.

    No model is selected if the source evidence is unverified.
    Worker is currently disabled by runtime probes; a mere HTTP 200 is insufficient.
    """
    original = str(source or "").strip()
    target = str(target_language or "").strip()
    if not source_proof_verified:
        return TranslationRoute("blocked", (), "source_proof_required")
    if not original or target not in {"pt-BR", "en-US"}:
        return TranslationRoute("blocked", (), "unsupported_or_missing_language")
    simple = original.strip(" ，。？！,.!?") in _SIMPLE_ZH
    high_risk = any(marker in original for marker in _HIGH_RISK_MARKERS)
    uncertain = original.strip(" ，。？！,.!?") in _SENSITIVITY_CASES
    if simple and not high_risk and not uncertain:
        return TranslationRoute(
            "candidate_only", ("argos_local", "qwen3.5:4b_local"),
            "short_vetted_phrase_argos_first",
        )
    engines = ("qwen3.5:4b_local",)
    if qwen_9b_benchmarked:
        engines += ("qwen3.5:9b_local",)
    # worker_healthy intentionally does not add worker models before their
    # independent quality benchmark meets the same source and quality gate.
    return TranslationRoute(
        "candidate_only", engines,
        "contextual_or_semantically_sensitive_translation",
    )


def benchmark_yield(accepted_count: int, seconds: float) -> float:
    """Measure accepted outputs per second, not model-only tokens per second."""
    if type(accepted_count) is not int or accepted_count < 0:
        raise ValueError("accepted_count_invalid")
    if not isinstance(seconds, (float, int)) or seconds <= 0:
        raise ValueError("seconds_invalid")
    return accepted_count / float(seconds)
