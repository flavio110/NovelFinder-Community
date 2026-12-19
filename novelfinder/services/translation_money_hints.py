"""Grounded per-segment monetary hints for local translation prompts."""
from __future__ import annotations
from novelfinder.services.subtitle_quality import _source_financial_anchors

def monetary_hints(source: str) -> list[dict]:
    return [{"currency": currency, "amount": format(amount, "f")} for currency, amount in
            _source_financial_anchors(source)]


def approximate_monetary_hints(source: str) -> list[dict]:
    """Describe approximate amounts without assigning invented precision."""
    text = str(source or "")
    hints: list[dict] = []
    if "\u51e0\u4e07\u5757" in text or "\u51e0\u4e07\u5143" in text:
        hints.append({
            "currency": "CNY",
            "quantity": "several_ten_thousands",
            "required_meaning_pt": "dezenas de milhares de yuans",
            "exact_amount": False,
        })
    if "\u4e09\u767e\u591a\u4e07" in text:
        hints.append({
            "currency": "CNY",
            "quantity": "more_than_three_million",
            "required_meaning_pt": "mais de 3 milhoes de yuans",
            "exact_amount": False,
        })
    return hints
