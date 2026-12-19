"""Conservative semantic checks for Chinese approximate monetary amounts.

These rules only reject clear omissions or invented precision; they never
write translations, change durations, or approve candidates.
"""
from __future__ import annotations

import re
import unicodedata

# T05: a source's uncertain monetary ceiling must not become an asserted floor.
_T05_SOURCE_MODAL_OVER_RE = re.compile(
    r"(?:价格|價格|价钱|價錢|成本|费用|費用|售价|售價|报价|報價)"
    r"[^。！？；;，,]{0,20}(?:不一定|未必)(?:会|會)?(?:超过|超過)\s*"
    r"(?:三百|300)(?:万|萬)?(?:元|块|塊)"
)
_T05_TARGET_MODAL_OVER_RE = re.compile(
    r"(?P<cue>\b(?:mais\s+de|acima\s+de|ultrapass\w*|super\w*|pass\w*\s+de)\b)\s+"
    r"(?:3|tres)\s+milh(?:ao|oes)\s+(?:de\s+)?yuan(?:s|es)?\b"
)
_T05_TARGET_UNCERTAINTY_RE = re.compile(
    r"\b(?:nao\s+necessariamente|"
    r"nao\s+(?:e\s+certo|ha\s+certeza)(?:\s+de)?\s+que|"
    r"nao\s+se\s+sabe\s+se|e\s+incerto\s+se|"
    r"talvez|possivelmente|maybe|possibly)\b"
)


def _target_local_claim_start(text: str, end: int) -> int:
    """Keep a standalone modal before an em/en dash local to its next claim."""
    separators = list(re.finditer(r"[,;.!?—–]", text[:end]))
    if not separators:
        return 0
    last = separators[-1]
    local_start = last.end()
    if last.group() in {"—", "–"}:
        prior_start = separators[-2].end() if len(separators) > 1 else 0
        standalone_modal = text[prior_start:last.start()].strip()
        if re.fullmatch(r"(?:talvez|possivelmente|maybe|possibly)", standalone_modal):
            return prior_start
    return local_start


def _fold(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", str(text or "").casefold())
        if not unicodedata.combining(ch)
    )


def approximate_monetary_issues(source: str, translated: str, *,
                                 target_language: str = "pt-BR") -> list[str]:
    if not str(target_language).casefold().startswith("pt"):
        return []
    src = str(source or "")
    dst = _fold(translated)
    issues: list[str] = []

    # Keep the T05 modality guard narrow: it handles a Chinese uncertain
    # monetary ceiling expressed as 300 wan yuan and checks the matching
    # asserted Portuguese lower-bound claim within its local punctuation span.
    if _T05_SOURCE_MODAL_OVER_RE.search(src):
        for match in _T05_TARGET_MODAL_OVER_RE.finditer(dst):
            local_start = _target_local_claim_start(dst, match.start("cue"))
            local_claim = dst[local_start:match.start("cue")]
            if not _T05_TARGET_UNCERTAINTY_RE.search(local_claim):
                issues.append("aproximacao_monetaria_modalidade_nao_preservada")
                break

    # 几万块: an unspecified number of ten-thousands of yuan, never 10,000
    # exactly. Short subtitles must not drop the amount to pass timing.
    if re.search("\u51e0\u4e07(?:\u5757|\u5143)", src):
        quantity = bool(re.search(r"\bdezenas? de mil(?:hares)?\b", dst))
        currency = bool(re.search(r"\byuans?\b|\brenminbi\b|\brmb\b", dst))
        if not (quantity and currency):
            issues.append("aproximacao_monetaria_quantidade_ou_moeda_omitida")
        if re.search(r"\b(?:10|20|30|40|50|60|70|80|90)\s*mil\b|\b(?:10|20|30|40|50|60|70|80|90)[.]000\b|\b(?:10000|20000|30000|40000|50000|60000|70000|80000|90000)\b", dst):
            issues.append("aproximacao_monetaria_precisao_inventada")

    # 几千块钱 is an unspecified several-thousand-yuan amount; 几百块钱 is an
    # approximate several-hundred-yuan amount. Do not convert either to an
    # exact figure, and require the target to retain both the scale class and
    # the currency when the source names it.
    if re.search(r"几千(?:块|塊|元|钱|錢)", src):
        quantity = bool(re.search(r"\bmilhares\b", dst))
        currency = bool(re.search(r"\byuans?\b|\brenminbi\b|\brmb\b", dst))
        if not (quantity and currency):
            issues.append("aproximacao_monetaria_quantidade_ou_moeda_omitida")
        if re.search(r"\b[1-9]\s*mil\b|\b[1-9][.]000\b|\b[1-9]000\b", dst):
            issues.append("aproximacao_monetaria_precisao_inventada")

    if re.search(r"几百(?:块|塊|元|钱|錢)", src):
        quantity = bool(re.search(r"\bcentenas\b", dst))
        currency = bool(re.search(r"\byuans?\b|\brenminbi\b|\brmb\b", dst))
        if not (quantity and currency):
            issues.append("aproximacao_monetaria_quantidade_ou_moeda_omitida")
        if re.search(r"\b[1-9]\d{2}\b", dst):
            issues.append("aproximacao_monetaria_precisao_inventada")

    # 三百多万: more than three million, with an unknown excess. An exact
    # three and a half million is unsupported by the source. 一块 is "each
    # piece" in this expression, not an extra one yuan.
    if "\u4e09\u767e\u591a\u4e07" in src:
        lower_bound = bool(re.search(
            r"\b(?:mais de|acima de|ultrapassa|supera|passa de)\s+"
            r"(?:3|tres)\s+milh(?:ao|oes)\b", dst
        ))
        if not lower_bound:
            issues.append("aproximacao_monetaria_limite_inferior_omitido")
        if re.search(
            r"\b(?:3[.,]5\s+milh(?:ao|oes)|"
            r"(?:3|tres)\s+milh(?:ao|oes)\s+e\s+meio)\b", dst
        ):
            issues.append("aproximacao_monetaria_precisao_inventada")
        if re.search(r"\bdolares?\b|\breais?\b|\busd\b|\beuros?\b|r\$", dst):
            issues.append("aproximacao_monetaria_moeda_alterada")
    return list(dict.fromkeys(issues))
