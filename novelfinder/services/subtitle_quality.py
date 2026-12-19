from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any

HAN_RE = re.compile(r"[\u3400-\u9fff]")
WORD_RE = re.compile(r"[\wÀ-ÿ]+", re.UNICODE)
STRONG_PUNCTUATION = set("。！？!?；;\n")
SOFT_PUNCTUATION = set("，,、：:。！？!?；;")
INTERNAL_TRANSLATION_MARKUP_RE = re.compile(
    r"</?(?:SEG|TEXT|ANTERIOR|FONTE|POSTERIOR|RASCUNHO_DEFEITUOSO)"
    r"(?:\s+[^>]*)?>",
    flags=re.IGNORECASE,
)
LEAKED_TRANSLATION_DRAFT_RE = re.compile(
    r"<RASCUNHO_DEFEITUOSO(?:\s+[^>]*)?>(.*?)"
    r"</RASCUNHO_DEFEITUOSO\s*>",
    flags=re.IGNORECASE | re.DOTALL,
)
REPETITION_STOPWORDS = {
    "a", "as", "o", "os", "e", "é", "de", "do", "da", "dos", "das",
    "que", "um", "uma", "para", "por", "com", "em", "no", "na", "não",
    "the", "a", "an", "and", "of", "to", "in", "is", "that", "it",
}

TRANSLATION_QUALITY_VERSION = "1.0.10-quantity-cny-sibling-fidelity"
TRANSLATION_IDENTITY_VERSION = 2

UNCHANGED_NAME_CONNECTORS = {
    "a", "an", "and", "da", "das", "de", "do", "dos", "e", "of", "the",
}

ENGLISH_IDENTITY_WORDS = {
    "a", "about", "after", "again", "all", "am", "an", "and", "are",
    "as", "at", "back", "be", "because", "before", "but", "can",
    "come", "could", "did", "do", "does", "done", "don't", "down",
    "for", "from", "go", "good", "had", "has", "have", "he", "hello",
    "her", "here", "him", "his", "how", "i", "if", "impossible", "in",
    "is", "it", "know", "late", "let's", "me", "more", "my", "no",
    "not", "now", "of", "on", "one", "open", "our", "out", "please",
    "return", "right", "said", "she", "should", "so", "some", "stop",
    "take", "thank", "that", "the", "their", "them", "then", "there",
    "they", "this", "time", "to", "tomorrow", "too", "up", "us",
    "want", "was", "we", "welcome", "were", "what", "when", "where",
    "which", "who", "why", "will", "with", "would", "yes", "you",
    "your",
}
ENGLISH_SHORT_UTTERANCES = {
    "come", "go", "hello", "help", "no", "please", "run", "sorry",
    "stop", "thanks", "wait", "welcome", "yes",
}
PORTUGUESE_IDENTITY_WORDS = {
    "a", "agora", "ainda", "ao", "aqui", "as", "com", "como", "da",
    "de", "do", "e", "ela", "ele", "em", "está", "estao", "estão",
    "eu", "foi", "mais", "mas", "me", "meu", "na", "não", "nao",
    "no", "nós", "nos", "o", "os", "para", "por", "que", "quem",
    "se", "sim", "sou", "sua", "também", "tambem", "um", "uma",
    "vamos", "vem", "venha", "você", "voce", "voltou",
}
PORTUGUESE_SHORT_UTTERANCES = {
    "espere", "não", "nao", "obrigado", "obrigada", "olá", "ola",
    "pare", "sim", "vamos", "venha",
}

# These short English/Portuguese cognates have the same spelling and are safe
# as standalone subtitle fragments. Keep the list explicit: it is a quality
# exception, not a generic permission for untranslated English.
PT_EN_IDENTICAL_COGNATES = {"ancestral"}


def _ascii_words(text: str) -> list[str]:
    folded = "".join(
        character
        for character in unicodedata.normalize("NFKD", str(text or "").casefold())
        if not unicodedata.combining(character)
    )
    return re.findall(r"[a-z]+(?:'[a-z]+)?", folded)


def text_likely_english(text: str) -> bool:
    """Conservatively recognize source text that is already valid English.

    This is intentionally narrower than generic language detection. It exists
    only to prevent legitimate English identity translations from becoming
    thousands of false blockers. Romanized Chinese without English markers is
    still sent to review.
    """

    value = _compact_text(text)
    if not value or HAN_RE.search(value):
        return False
    words = _ascii_words(value)
    if not words:
        return False
    english_hits = sum(word in ENGLISH_IDENTITY_WORDS for word in words)
    portuguese_hits = sum(word in PORTUGUESE_IDENTITY_WORDS for word in words)
    if len(words) == 1:
        return words[0] in ENGLISH_SHORT_UTTERANCES
    if len(words) <= 4:
        return english_hits >= 1 and english_hits > portuguese_hits
    return (
        english_hits >= 2
        and english_hits > portuguese_hits
        and english_hits / len(words) >= 0.18
    )


def text_likely_portuguese(text: str) -> bool:
    """Conservatively recognize source text that is already Portuguese."""

    value = _compact_text(text)
    if not value or HAN_RE.search(value):
        return False
    words = _ascii_words(value)
    if not words:
        return False
    portuguese_hits = sum(word in PORTUGUESE_IDENTITY_WORDS for word in words)
    english_hits = sum(word in ENGLISH_IDENTITY_WORDS for word in words)
    if len(words) == 1:
        return words[0] in PORTUGUESE_SHORT_UTTERANCES
    if len(words) <= 4:
        return portuguese_hits >= 1 and portuguese_hits > english_hits
    accent_hint = bool(re.search(r"[áàâãéêíóôõúç]", value.casefold()))
    return (
        portuguese_hits >= 2
        and portuguese_hits > english_hits
        and (portuguese_hits / len(words) >= 0.18 or accent_hint)
    )


def classify_unchanged_translation(
    source: str,
    translated: str,
    *,
    target_language: str,
) -> dict[str, Any]:
    """Classify identity output without treating every unchanged line as a defect.

    The classifier is intentionally deterministic and conservative. It allows
    language-neutral tokens, short proper names, and text already written in the
    requested language. Han source copies and ambiguous romanization remain
    blockers for Portuguese and English targets.
    """

    source_text = _compact_text(source)
    target_text = _compact_text(translated)
    target = str(target_language or "").casefold().split("-", 1)[0]
    if not source_text or source_text != target_text:
        return {"valid": False, "kind": "changed_or_empty"}
    if target in {"en", "pt"} and HAN_RE.search(source_text):
        return {"valid": False, "kind": "han_source_copy"}
    if not any(character.isalpha() for character in source_text):
        return {"valid": True, "kind": "neutral_symbol_or_number"}
    if re.fullmatch(r"(?:https?://|www\.)\S+|\S+@\S+\.\S+", source_text, re.I):
        return {"valid": True, "kind": "url_or_email"}
    if re.fullmatch(r"[A-Z0-9][A-Z0-9._/+:-]{1,31}", source_text):
        return {"valid": True, "kind": "code_or_acronym"}
    # A one-token English article can be identical to the Portuguese article
    # after a subtitle split (for example, a 0.25 s segment containing "A").
    # Keep this exception directional: "A" is not accepted unchanged for EN.
    if target == "pt" and source_text.casefold() in {"a", "e"}:
        return {
            "valid": True,
            "kind": "pt_article_identity" if source_text.casefold() == "a" else "pt_conjunction_identity",
        }
    if target == "pt" and source_text.casefold() in PT_EN_IDENTICAL_COGNATES:
        return {"valid": True, "kind": "pt_en_identical_cognate"}
    if target == "en":
        if text_likely_english(source_text):
            return {"valid": True, "kind": "english_identity"}
        if text_likely_portuguese(source_text):
            return {"valid": False, "kind": "wrong_language_identity"}
    if target == "pt":
        if text_likely_portuguese(source_text):
            return {"valid": True, "kind": "portuguese_identity"}
        if text_likely_english(source_text):
            return {"valid": False, "kind": "wrong_language_identity"}
    if target == "zh" and HAN_RE.search(source_text):
        return {"valid": True, "kind": "same_language_han"}
    if legitimately_unchanged_translation(
        source_text,
        target_text,
        target_language=target_language,
    ):
        return {"valid": True, "kind": "proper_name_or_title"}
    return {"valid": False, "kind": "wrong_language_or_romanized_identity"}


def unchanged_translation_is_valid_for_target(
    source: str,
    translated: str,
    *,
    target_language: str,
) -> bool:
    return bool(
        classify_unchanged_translation(
            source,
            translated,
            target_language=target_language,
        )["valid"]
    )

BLOCKING_QUALITY_PREFIXES = (
    "caption_display_timing_invalid",
    "repetição degenerada",
    "nome_proprio_nao_preservado",
    "toponimo_sem_evidencia",
    "saída excessivamente expandida",
    "velocidade de leitura alta",
    "tradução local degenerada",
    "segmento ainda não traduzido",
    "texto de destino idêntico ao original",
    "provável trecho não traduzido",
    "marcação interna da ia vazou",
    "saida corrompida por substituicao de caracteres",
    "saida sem conteudo lexical",
    "moeda_nao_preservada",
    "valor_monetario_alterado",
    "valor_monetario_nao_verificavel",
    "aproximacao_monetaria_",
    "fidelidade_semantica_",
    "number_mismatch_review",
    "possible_negation_omission_review",
    "han_text_remaining_review",
    "possible_truncation_review",
    "translation_semantic_judge_rejected",
    "quantity magnitude mismatch",
    "quantity unit mismatch",
)


def _compact_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def contains_internal_translation_markup(text: str) -> bool:
    """Detect prompt-only tags that must never reach a subtitle."""
    return bool(INTERNAL_TRANSLATION_MARKUP_RE.search(str(text or "")))


def recover_leaked_translation_draft(text: str) -> str:
    """Recover only the prior draft embedded in an echoed reviewer prompt.

    Returning an empty string means that the contaminated checkpoint must be
    translated again. The caller still applies the normal semantic/QC gates.
    """
    match = LEAKED_TRANSLATION_DRAFT_RE.search(str(text or ""))
    if not match:
        return ""
    recovered = _compact_text(match.group(1))
    if not recovered or contains_internal_translation_markup(recovered):
        return ""
    return recovered


def legitimately_unchanged_translation(
    source: str,
    translated: str,
    *,
    target_language: str,
) -> bool:
    """Allow only text that legitimately stays identical after translation.

    Numbers, punctuation, URLs, catalog codes, acronyms and short proper names
    are language-neutral.  Han text is never accepted unchanged for PT/EN.
    """
    source_text = _compact_text(source)
    target_text = _compact_text(translated)
    if not source_text or source_text != target_text:
        return False
    if target_language in {"pt-BR", "en-US"} and HAN_RE.search(source_text):
        return False
    if not any(character.isalpha() for character in source_text):
        return True
    if re.fullmatch(r"(?:https?://|www\.)\S+|\S+@\S+\.\S+", source_text, re.I):
        return True
    tokens = WORD_RE.findall(source_text)
    if not tokens or len(tokens) > 8:
        return False

    significant = 0
    for token in tokens:
        folded = token.casefold()
        if folded in UNCHANGED_NAME_CONNECTORS:
            continue
        if token.isdigit():
            significant += 1
            continue
        if token.isupper() and len(token) <= 12:
            significant += 1
            continue
        if any(character.isdigit() for character in token):
            significant += 1
            continue
        if token[:1].isupper() and token[1:].islower():
            significant += 1
            continue
        if any(character.isupper() for character in token[1:]):
            significant += 1
            continue
        return False
    return significant > 0


def repetition_metrics(text: str) -> dict[str, Any]:
    """Return robust repetition diagnostics for translated natural-language text.

    The detector is deliberately language-agnostic for Portuguese/Chinese output.
    It catches the common neural-decoder failure where one word or n-gram is emitted
    hundreds of times (for example: ``bem bem bem ...``).
    """
    normalized = _compact_text(text).casefold()
    tokens = WORD_RE.findall(normalized)
    token_count = len(tokens)
    if token_count == 0:
        return {
            "token_count": 0,
            "dominant_word": "",
            "dominant_word_ratio": 0.0,
            "dominant_bigram": "",
            "dominant_bigram_ratio": 0.0,
            "dominant_trigram": "",
            "dominant_trigram_ratio": 0.0,
            "longest_token_run": 0,
            "longest_token_run_ratio": 0.0,
        }

    word, word_count = Counter(tokens).most_common(1)[0]

    def dominant_ngram(size: int) -> tuple[str, int, float]:
        if token_count < size:
            return "", 0, 0.0
        grams = [" ".join(tokens[index : index + size]) for index in range(token_count - size + 1)]
        gram, count = Counter(grams).most_common(1)[0]
        return gram, count, count / max(1, len(grams))

    bigram, bigram_count, bigram_ratio = dominant_ngram(2)
    trigram, trigram_count, trigram_ratio = dominant_ngram(3)

    longest = 1
    current = 1
    for previous, current_token in zip(tokens, tokens[1:]):
        if previous == current_token:
            current += 1
            longest = max(longest, current)
        else:
            current = 1

    return {
        "token_count": token_count,
        "dominant_word": word,
        "dominant_word_count": word_count,
        "dominant_word_ratio": word_count / token_count,
        "dominant_bigram": bigram,
        "dominant_bigram_count": bigram_count,
        "dominant_bigram_ratio": bigram_ratio,
        "dominant_trigram": trigram,
        "dominant_trigram_count": trigram_count,
        "dominant_trigram_ratio": trigram_ratio,
        "longest_token_run": longest,
        "longest_token_run_ratio": longest / token_count,
    }


_ZH_FINANCIAL_NUMBER = r"[零〇○一二两三四五六七八九十百千万亿点\d.,]+"
_ZH_FINANCIAL_SUFFIX_RE = re.compile(
    rf"(?P<number>{_ZH_FINANCIAL_NUMBER})\s*(?P<currency>美元|美金|美刀|人民币|块钱|元|块)"
    r"(?:(?<=[元块])(?P<fraction>\d)(?!\d))?"
)
_ZH_FINANCIAL_PREFIX_RE = re.compile(
    rf"(?P<currency>美元|美金|美刀|人民币)\s*(?P<number>{_ZH_FINANCIAL_NUMBER})"
)
# These explicit financial nouns express monetary amounts without a currency suffix.
_ZH_FINANCIAL_NOUN_RE = re.compile(
    rf"(?P<number>{_ZH_FINANCIAL_NUMBER}(?:个|個)?(?:万|萬|亿|億)?)\s*(?:闲钱|現金|现金|资金|存款)"
)
# Some Chinese financial phrases omit an explicit currency marker.  Keep this
# list deliberately narrow: the nearby noun/verb must itself establish that
# the large-unit number is money (for example, 五亿借条 or 投资5亿).
_ZH_CONTEXTUAL_FINANCIAL_AFTER_RE = re.compile(
    rf"(?P<number>{_ZH_FINANCIAL_NUMBER})\s*"
    r"(?=(?:借条|欠条|债务|债款|欠款|贷款|融资额|投资额|估值|售价|价格|成本))"
)
_ZH_CONTEXTUAL_FINANCIAL_BEFORE_RE = re.compile(
    r"(?:投资|融资|借款|贷款|欠款|偿还|赔偿|估值|售价|价格|成本|花费|价值)\s*"
    rf"(?P<number>{_ZH_FINANCIAL_NUMBER})"
)
# A classifier such as "one piece of jade" (一块假玉佩) is not one yuan.
_ZH_PIECE_CLASSIFIER_RE = re.compile(
    r"(?:两三|兩三|二三|一两|一兩|一|二|两|三|四|五|六|七|八|九|十|百|千|\d+)块"
    r"(?!(?:钱|錢))(?=[\u3400-\u9fff])(?![零〇○一二两三四五六七八九十百千万亿\d])"
)
_TARGET_CURRENCY_RE = re.compile(
    r"\b(?P<currency>yuan(?:s)?|renminbi|rmb|usd|dolar(?:es)?|brl|real|reais)\b|(?P<brl>r\$)",
    re.IGNORECASE,
)
_TARGET_LITERAL_AMOUNT_RE = re.compile(
    r"(?P<number>\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)"
    r"\s*(?P<scale>mil|milhao|milhoes|bilhao|bilhoes|trilhao|trilhoes|thousand|million|billion|trillion)?"
    r"\s*(?:de\s*)?$",
    re.IGNORECASE,
)
_ZH_DIGITS = {
    "零": 0,
    "〇": 0,
    "○": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_ZH_SMALL_UNITS = {"十": 10, "百": 100, "千": 1000}
_ZH_LARGE_UNITS = {"万": 10000, "亿": 100000000}
_PT_NUMBER_WORDS = {
    "zero": 0,
    "um": 1,
    "uma": 1,
    "dois": 2,
    "duas": 2,
    "tres": 3,
    "quatro": 4,
    "cinco": 5,
    "seis": 6,
    "sete": 7,
    "oito": 8,
    "nove": 9,
    "dez": 10,
    "onze": 11,
    "doze": 12,
    "treze": 13,
    "catorze": 14,
    "quatorze": 14,
    "quinze": 15,
    "dezesseis": 16,
    "dezessete": 17,
    "dezoito": 18,
    "dezenove": 19,
    "vinte": 20,
    "trinta": 30,
    "quarenta": 40,
    "cinquenta": 50,
    "sessenta": 60,
    "setenta": 70,
    "oitenta": 80,
    "noventa": 90,
    "cem": 100,
    "cento": 100,
    "duzentos": 200,
    "duzentas": 200,
    "trezentos": 300,
    "trezentas": 300,
    "quatrocentos": 400,
    "quatrocentas": 400,
    "quinhentos": 500,
    "quinhentas": 500,
    "seiscentos": 600,
    "seiscentas": 600,
    "setecentos": 700,
    "setecentas": 700,
    "oitocentos": 800,
    "oitocentas": 800,
    "novecentos": 900,
    "novecentas": 900,
}
_EN_NUMBER_WORDS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}


def _ascii_fold(text: str) -> str:
    return "".join(
        character
        for character in unicodedata.normalize("NFKD", str(text or "").casefold())
        if not unicodedata.combining(character)
    )


def _parse_zh_financial_number(raw: str) -> Decimal | None:
    from novelfinder.services.translation_quantity_guard import _expand_chinese_short_amount

    value = _expand_chinese_short_amount(re.sub(r"\s+", "", str(raw or "")))
    value = re.sub(r"([0-9零〇○一二两三四五六七八九十百千]+)(?:个|個)(?=[万萬亿億])", r"\1", value)
    if not value:
        return None
    arabic = re.fullmatch(r"(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>[万亿])?", value.replace(",", ""))
    if arabic:
        try:
            number = Decimal(arabic.group("number"))
        except InvalidOperation:
            return None
        return number * Decimal(_ZH_LARGE_UNITS.get(arabic.group("unit"), 1))
    decimal_match = re.fullmatch(r"(?P<whole>[零〇○一二两三四五六七八九十百千]*)点(?P<fraction>[零〇○一二两三四五六七八九]+)(?P<unit>[万亿])?", value)
    if decimal_match:
        whole = _parse_zh_financial_number(decimal_match.group("whole") or "零")
        digits = "".join(str(_ZH_DIGITS[item]) for item in decimal_match.group("fraction"))
        if whole is None or not digits:
            return None
        number = whole + (Decimal(digits) / (Decimal(10) ** len(digits)))
        return number * Decimal(_ZH_LARGE_UNITS.get(decimal_match.group("unit"), 1))
    total = 0
    section = 0
    number = 0
    seen = False
    for character in value:
        if character in _ZH_DIGITS:
            number = _ZH_DIGITS[character]
            seen = True
        elif character in _ZH_SMALL_UNITS:
            section += (number or 1) * _ZH_SMALL_UNITS[character]
            number = 0
            seen = True
        elif character == "万":
            subtotal = section + number
            total += (subtotal or 1) * _ZH_LARGE_UNITS[character]
            section = 0
            number = 0
            seen = True
        elif character == "亿":
            subtotal = section + number
            total = max(1, total + subtotal) * _ZH_LARGE_UNITS[character]
            section = 0
            number = 0
            seen = True
        else:
            return None
    return Decimal(total + section + number) if seen else None


def _source_financial_anchors(text: str) -> list[tuple[str, Decimal]]:
    anchors: list[tuple[str, Decimal]] = []
    seen: set[tuple[str, Decimal]] = set()
    source = str(text or "")
    for pattern in (
        _ZH_FINANCIAL_SUFFIX_RE,
        _ZH_FINANCIAL_PREFIX_RE,
        _ZH_FINANCIAL_NOUN_RE,
        _ZH_CONTEXTUAL_FINANCIAL_AFTER_RE,
        _ZH_CONTEXTUAL_FINANCIAL_BEFORE_RE,
    ):
        for match in pattern.finditer(source):
            nearby = source[max(0, match.start() - 2):match.end() + 4]
            # Approximate Chinese money phrases (几万块/几千块钱) must be
            # checked by the approximation validator; interpreting them as an
            # exact 10,000 or 1,000 yuan creates a false precision blocker.
            if re.search(r"(?:几|幾)(?:百|千|万|萬)(?:多)?(?:块|塊|元|钱|錢)", nearby):
                continue
            if pattern is _ZH_FINANCIAL_SUFFIX_RE and match.group("currency") == "块":
                # 搭在一块/走在一块 is the "together" idiom, never one yuan.
                if re.search(r"(?:走在|搭在)一块(?:儿)?", source):
                    continue
                if re.search(r"(?:排一块|下来一块)(?:儿)?", source):
                    continue
                if _ZH_PIECE_CLASSIFIER_RE.match(source, match.start()):
                    continue
                # A unit-counting phrase after wan is not part of a price.
                # E.g. 三百多万一块 means >3 million per piece, NOT 10001.
                # Do not invent an exact amount for approximate "多万" either.
                matched_number = match.group("number")
                if matched_number.endswith("万一"):
                    continue
                if matched_number.startswith("万") and source[max(0, match.start()-1):match.start()] in ("多", "几", "幾"):
                    continue
            amount = _parse_zh_financial_number(match.group("number"))
            if amount is None:
                continue
            if amount == 0 and "零成本" in nearby:
                # 成本 is zero, but the source does not name a currency.
                continue
            if pattern is _ZH_CONTEXTUAL_FINANCIAL_BEFORE_RE and match.group("number") == "一":
                if source[match.end():].startswith(("平", "平方")):
                    # 价格一平 means "price per square metre"; 一 is the
                    # dimension, not a one-yuan monetary amount.
                    continue
            marker = match.groupdict().get("currency")
            fractional_digit = match.groupdict().get("fraction")
            if fractional_digit and marker in {"块", "元"}:
                # In colloquial Chinese, 4块5 means 4.5 yuan. Keep this narrow
                # to one trailing Arabic digit so incomplete forms stay blocked.
                amount += Decimal(fractional_digit) / Decimal(10)
            currency = "USD" if marker in {"美元", "美金", "美刀"} else "CNY"
            item = (currency, amount)
            if item not in seen:
                seen.add(item)
                anchors.append(item)
    return anchors


def _currency_code(alias: str) -> str:
    value = str(alias or "").casefold()
    if value in {"yuan", "yuans", "renminbi", "rmb"}:
        return "CNY"
    if value in {"usd", "dolar", "dolares"}:
        return "USD"
    return "BRL"


def _parse_localized_decimal(raw: str, target_language: str = "") -> Decimal | None:
    value = str(raw or "").strip()
    language = str(target_language or "").casefold()
    if value.count(".") > 1:
        value = value.replace(".", "")
    elif "." in value and "," in value:
        if value.rfind(",") > value.rfind("."):
            value = value.replace(".", "").replace(",", ".")
        else:
            value = value.replace(",", "")
    elif language.startswith("pt") and re.fullmatch(r"\d{1,3}(?:\.\d{3})+", value):
        value = value.replace(".", "")
    elif language.startswith("en") and re.fullmatch(r"\d{1,3}(?:,\d{3})+", value):
        value = value.replace(",", "")
    else:
        value = value.replace(",", ".")
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _parse_target_number_words(tokens: list[str], target_language: str) -> Decimal | None:
    if not tokens:
        return None
    language = str(target_language or "").casefold()
    words = _PT_NUMBER_WORDS if language.startswith("pt") else _EN_NUMBER_WORDS
    conjunctions = {"e"} if language.startswith("pt") else {"and"}
    small_scale = {"mil": 1000} if language.startswith("pt") else {"thousand": 1000}
    large_scale = (
        {"milhao": 1000000, "milhoes": 1000000, "bilhao": 1000000000, "bilhoes": 1000000000, "trilhao": 1000000000000, "trilhoes": 1000000000000}
        if language.startswith("pt")
        else {"million": 1000000, "billion": 1000000000, "trillion": 1000000000000}
    )
    current = 0
    total = 0
    seen = False
    for token in tokens:
        if token in conjunctions:
            continue
        if token in words:
            current += words[token]
            seen = True
            continue
        if not language.startswith("pt") and token == "hundred":
            current = max(1, current) * 100
            seen = True
            continue
        if token in small_scale:
            total += max(1, current) * small_scale[token]
            current = 0
            seen = True
            continue
        if token in large_scale:
            total += max(1, current) * large_scale[token]
            current = 0
            seen = True
            continue
        return None
    return Decimal(total + current) if seen else None


def _target_financial_mentions(text: str, target_language: str) -> list[tuple[str, Decimal | None]]:
    folded = _ascii_fold(text)
    mentions: list[tuple[str, Decimal | None]] = []
    language = str(target_language or "").casefold()
    scale_values = (
        {"mil": 1000, "milhao": 1000000, "milhoes": 1000000, "bilhao": 1000000000, "bilhoes": 1000000000, "trilhao": 1000000000000, "trilhoes": 1000000000000}
        if language.startswith("pt")
        else {"thousand": 1000, "million": 1000000, "billion": 1000000000, "trillion": 1000000000000}
    )
    number_tokens = set(_PT_NUMBER_WORDS if language.startswith("pt") else _EN_NUMBER_WORDS)
    number_tokens.update({"e", "mil", "milhao", "milhoes", "bilhao", "bilhoes", "trilhao", "trilhoes"} if language.startswith("pt") else {"and", "hundred", "thousand", "million", "billion", "trillion"})
    for match in _TARGET_CURRENCY_RE.finditer(folded):
        alias = match.group("currency") or match.group("brl") or ""
        currency = _currency_code(alias)
        prefix = folded[max(0, match.start() - 120):match.start()]
        literal = _TARGET_LITERAL_AMOUNT_RE.search(prefix)
        amount: Decimal | None = None
        if literal:
            amount = _parse_localized_decimal(literal.group("number"), target_language)
            if amount is not None:
                amount *= Decimal(scale_values.get(str(literal.group("scale") or "").casefold(), 1))
        if amount is None:
            tokens = re.findall(r"[a-z]+", prefix)
            if tokens and tokens[-1] == "de":
                tokens.pop()
            selected: list[str] = []
            while tokens and tokens[-1] in number_tokens and len(selected) < 18:
                selected.append(tokens.pop())
            amount = _parse_target_number_words(list(reversed(selected)), target_language)
        if amount is None:
            suffix = folded[match.end():match.end() + 60]
            following = re.match(r"\s*(?P<number>\d+(?:[.,]\d+)?)\s*(?P<scale>mil|milhao|milhoes|bilhao|bilhoes|trilhao|trilhoes|thousand|million|billion|trillion)?", suffix)
            if following:
                amount = _parse_localized_decimal(following.group("number"), target_language)
                if amount is not None:
                    amount *= Decimal(scale_values.get(str(following.group("scale") or "").casefold(), 1))
        mentions.append((currency, amount))
    return mentions


def financial_fidelity_issues(source: str, translated: str, *, target_language: str = "pt-BR") -> list[str]:
    """Block only exact, confidently parsed monetary changes."""

    anchors = _source_financial_anchors(source)
    if not anchors:
        return []
    mentions = _target_financial_mentions(translated, target_language)
    target_currencies = {currency for currency, _amount in mentions}
    issues: list[str] = []
    for currency, expected in anchors:
        if currency not in target_currencies:
            rendered = ",".join(sorted(target_currencies)) or "ausente"
            issues.append(f"moeda_nao_preservada ({currency} -> {rendered})")
            continue
        comparable = [amount for found_currency, amount in mentions if found_currency == currency and amount is not None]
        if not comparable:
            issues.append(f"valor_monetario_nao_verificavel ({currency})")
        elif expected not in comparable:
            issues.append(f"valor_monetario_alterado ({currency}: esperado {expected})")
    return list(dict.fromkeys(issues))


def source_contexts_by_id(segments: list[Any], *, radius: int = 5) -> dict[int, dict[str, str]]:
    """Build bounded, source-only neighboring context for every segment ID."""
    ordered_rows: list[tuple[float, int, str]] = []
    for index, item in enumerate(segments):
        if isinstance(item, dict):
            raw_id = item.get("id", index + 1)
            raw_start = item.get("start", index)
            source = item.get("text") or item.get("source_text") or ""
        else:
            raw_id = getattr(item, "id", index + 1)
            raw_start = getattr(item, "start", index)
            source = getattr(item, "text", "") or getattr(item, "source_text", "")
        try:
            identifier = int(raw_id)
        except (TypeError, ValueError):
            identifier = index + 1
        try:
            start = float(raw_start)
        except (TypeError, ValueError):
            start = float(index)
        ordered_rows.append((start, identifier, str(source or "").strip()))

    ordered_rows.sort(key=lambda row: (row[0], row[1]))
    safe_radius = max(0, min(20, int(radius)))
    contexts: dict[int, dict[str, str]] = {}
    for index, (_start, identifier, _source) in enumerate(ordered_rows):
        before = [
            row[2] for row in ordered_rows[max(0, index - safe_radius):index]
            if row[2]
        ]
        after = [
            row[2] for row in ordered_rows[index + 1:index + 1 + safe_radius]
            if row[2]
        ]
        contexts[identifier] = {
            "before": "\n".join(before),
            "after": "\n".join(after),
        }
    return contexts


def is_original_chinese_track(source: str, translated: str, source_language: str, target_language: str) -> bool:
    """The original track still requires a current, evidence-bearing semantic verdict."""
    return (
        source_language == target_language == "zh-CN"
        and source == translated and HAN_RE.search(source) is not None
    )

def translation_quality_issues(
    source: str,
    translated: str,
    *,
    target_language: str = "pt-BR",
    source_language: str = "",
    duration: float | None = None,
    context_before: str = "",
    context_after: str = "",
) -> list[str]:
    source_text = _compact_text(source)
    target_text = _compact_text(translated)
    issues: list[str] = []
    target_code = str(target_language or "").casefold()
    same_language_han_copy = bool(
        source_text == target_text
        and re.match(r"zh(?:$|[-_])", target_code)
        and HAN_RE.search(source_text)
    )
    if not target_text:
        return ["segmento ainda não traduzido"]
    from novelfinder.services.translation_auction_numbers import (
        auction_call_issues, auction_numeric_target, contextual_numeric_source,
    )
    numeric_source, auction_call = contextual_numeric_source(
        source_text, target_language=target_language,
        context_before=context_before, context_after=context_after,
    )
    issues.extend(auction_call_issues(auction_call, target_text))
    if contains_internal_translation_markup(target_text):
        issues.append("marcação interna da IA vazou para a legenda")

    # Decoder/tokenizer corruption must never reach subtitles or TTS.
    if re.search(r"\?{4,}", target_text) or target_text.count("\ufffd") >= 2:
        issues.append("saida corrompida por substituicao de caracteres")

    source_lexical = sum(1 for ch in source_text if ch.isalnum())
    target_lexical = sum(1 for ch in target_text if ch.isalnum())
    if source_lexical >= 3 and target_lexical == 0:
        issues.append("saida sem conteudo lexical")
    if not same_language_han_copy:
        issues.extend(financial_fidelity_issues(source_text, target_text, target_language=target_language))
    if not same_language_han_copy:
        from novelfinder.services.translation_approx_money_quality import approximate_monetary_issues
        issues.extend(approximate_monetary_issues(source_text, target_text, target_language=target_language))
    from novelfinder.services.translation_semantic_constraints import semantic_fidelity_issues
    issues.extend(semantic_fidelity_issues(source_text, target_text, target_language=target_language))
    if not same_language_han_copy:
        from novelfinder.services.translation_quantity_guard import quantity_fidelity_issues
        issues.extend(
            quantity_fidelity_issues(
                numeric_source,
                auction_numeric_target(auction_call, target_text),
                context_before=context_before,
                context_after=context_after,
            )
        )
    from novelfinder.services.translation_review_signals import contextual_source_review_signals
    issues.extend(contextual_source_review_signals(
        source_text,
        context_before=context_before,
        context_after=context_after,
    ))
    original_zh = is_original_chinese_track(source, translated, source_language, target_language)
    if target_text == source_text and not original_zh and not unchanged_translation_is_valid_for_target(
        source_text,
        target_text,
        target_language=target_language,
    ):
        issues.append("texto de destino idêntico ao original")

    metrics = repetition_metrics(target_text)
    token_count = int(metrics.get("token_count") or 0)
    word_ratio = float(metrics.get("dominant_word_ratio") or 0.0)
    bigram_ratio = policy_dynamic_value('dyn_eda86c7952cce684dadffb11', float(metrics.get("dominant_bigram_ratio") or 0.0))
    trigram_ratio = policy_dynamic_value('dyn_afbf4f4ea88e097d315ff55d', float(metrics.get("dominant_trigram_ratio") or 0.0))
    run = int(metrics.get("longest_token_run") or 0)
    run_ratio = float(metrics.get("longest_token_run_ratio") or 0.0)
    dominant_word_count = int(metrics.get("dominant_word_count") or 0)
    source_has_expressive_repetition = bool(
        re.search(r"([\u3400-\u9fff])\1{2,}", source_text)
        or re.search(
            r"\b([\wÀ-ÿ]+)\b(?:\W+\1\b){2,}",
            source_text,
            flags=re.IGNORECASE,
        )
    )
    # Bid/auction dialogue often repeats an amount verbatim. Treat that as
    # expressive repetition only when every source quantity is preserved in
    # the same order; this does not excuse an added or altered number.
    from novelfinder.services.translation_quantity_guard import _extract_quantities
    source_numeric_sequence = [
        (item.value, item.unit) for item in _extract_quantities(source_text)
    ]
    target_numeric_sequence = [
        (item.value, item.unit) for item in _extract_quantities(target_text)
    ]
    if (
        len(source_numeric_sequence) >= 2
        and len(set(source_numeric_sequence)) < len(source_numeric_sequence)
        and source_numeric_sequence == target_numeric_sequence
    ):
        source_has_expressive_repetition = True
    adjacent_loop_match = re.search(
        r"\b([\wÀ-ÿ]+)\b(?:\s*[,;]?\s*(?:e\s+|and\s+)?\1\b){3,}",
        target_text,
        flags=re.IGNORECASE,
    )

    degenerative = bool(
        token_count >= 12
        and (
            word_ratio >= 0.34
            or bigram_ratio >= policy_site_value('legacy.novelfinder.services.subtitle_quality.bigram_ratio.L382', 'site_28cb4199fc2fb73d03371913')
            or trigram_ratio >= policy_site_value('legacy.novelfinder.services.subtitle_quality.trigram_ratio.L383', 'site_0c2830c1c51a3e40d023a923')
            or run >= 8
            or (run >= 5 and run_ratio >= 0.20)
        )
    )
    if degenerative:
        dominant = str(metrics.get("dominant_word") or "").strip()
        suffix = f" ({dominant})" if dominant else ""
        issues.append(f"repetição degenerada detectada{suffix}")
    elif (
        not source_has_expressive_repetition
        and token_count >= 5
        and token_count <= 40
        and (
            run >= 4
            or (
                dominant_word_count >= 4
                and word_ratio >= 0.28
                and str(metrics.get("dominant_word") or "") not in REPETITION_STOPWORDS
            )
            or (
                int(metrics.get("dominant_bigram_count") or 0) >= 3
                and bigram_ratio >= policy_site_value('legacy.novelfinder.services.subtitle_quality.bigram_ratio.L405', 'site_7511aaae7544a534583bb35b')
            )
        )
    ):
        dominant = str(metrics.get("dominant_word") or "").strip()
        suffix = f" ({dominant})" if dominant else ""
        issues.append(f"repetição degenerada curta detectada{suffix}")
    elif not source_has_expressive_repetition and adjacent_loop_match:
        issues.append(
            f"repetição degenerada curta detectada ({adjacent_loop_match.group(1).casefold()})"
        )

    # Chinese -> Portuguese normally expands in characters, but decoder loops in
    # M2M100 can inflate the text many times. Keep the threshold permissive unless
    # the output is also repetitive.
    source_length = max(1, len(re.sub(r"\s+", "", source_text)))
    target_length = len(re.sub(r"\s+", "", target_text))
    expansion = target_length / source_length
    short_han_expansion = bool(
        target_language.casefold().startswith(("pt", "en"))
        and HAN_RE.search(source_text)
        and source_length <= 8
        and target_length >= 36
        and expansion >= 12.0
    )
    long_source_expansion = source_length >= 24 and (
        expansion >= 6.0
        or (expansion >= 4.5 and (word_ratio >= 0.16 or bigram_ratio >= policy_site_value('legacy.novelfinder.services.subtitle_quality.bigram_ratio.L425', 'site_9876206a5f6d0e1f4034d586')))
    )
    if short_han_expansion or long_source_expansion:
        issues.append(f"saída excessivamente expandida ({expansion:.1f}x)")

    if duration is not None and duration > 0:
        cps = target_length / max(0.25, float(duration))
        reading_limit = policy_dynamic_value('dyn_eb60282a29aa0cd02ff5ecf0', 11.0 if target_language.startswith("zh") else 20.0)
        if cps > reading_limit * 1.35:
            issues.append(f"velocidade de leitura alta ({cps:.1f} caracteres/s)")

    if target_language in {"pt-BR", "en-US"} and target_text:
        han_count = len(HAN_RE.findall(target_text))
        if han_count >= max(6, int(len(target_text) * 0.45)):
            issues.append("provável trecho não traduzido")

    return issues


def has_blocking_quality_issue(issues: list[str] | tuple[str, ...] | None) -> bool:
    for issue in issues or []:
        folded = str(issue or "").casefold()
        if any(folded.startswith(prefix.casefold()) for prefix in BLOCKING_QUALITY_PREFIXES):
            return True
    return False


def _segment_value(segment: Any, name: str, default: Any = "") -> Any:
    if isinstance(segment, dict):
        return segment.get(name, default)
    return getattr(segment, name, default)


def _translation_content_payload(
    segments: list[Any],
    *,
    target_language: str,
    quality_version: str | None = None,
) -> dict[str, Any]:
    legacy = quality_version is not None
    segment_rows: list[list[Any]] = []
    for index, item in enumerate(segments):
        row: list[Any] = [
            int(_segment_value(item, "id", index + 1) or index + 1),
            round(float(_segment_value(item, "start", 0) or 0), 4),
            round(float(_segment_value(item, "end", 0) or 0), 4),
            str(_segment_value(item, "text", "") or ""),
            str(_segment_value(item, "translated_text", "") or ""),
        ]
        caption_start = _segment_value(item, "caption_start", None)
        caption_end = _segment_value(item, "caption_end", None)
        if caption_start is not None or caption_end is not None:
            row.extend([
                "caption-display-v1",
                None if caption_start is None else round(float(caption_start), 4),
                None if caption_end is None else round(float(caption_end), 4),
            ])
        if legacy:
            # A impressão antiga misturava conteúdo e resultado da auditoria.
            # Ela permanece somente para reconhecer artefatos R7 existentes.
            row.extend(
                [
                    str(_segment_value(item, "translation_status", "") or ""),
                    sorted(
                        str(value or "")
                        for value in (
                            _segment_value(item, "quality_issues", []) or []
                        )
                        if str(value or "").strip()
                    ),
                ]
            )
        segment_rows.append(row)
    payload: dict[str, Any] = {
        "target_language": str(target_language or ""),
        "segments": segment_rows,
    }
    if quality_version is None:
        payload["identity_version"] = TRANSLATION_IDENTITY_VERSION
    else:
        # Formato usado até a R7. Permite provar que um áudio antigo ainda
        # corresponde ao mesmo texto sem refazer a dublagem só pela atualização.
        payload["quality_version"] = str(quality_version or "")
    return payload


def translation_content_fingerprint(
    segments: list[Any],
    *,
    target_language: str,
) -> str:
    """Identidade estável do conteúdo; regras de auditoria ficam separadas."""
    payload = _translation_content_payload(
        segments,
        target_language=target_language,
    )
    return hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def legacy_translation_content_fingerprint(
    segments: list[Any],
    *,
    target_language: str,
    quality_version: str,
) -> str:
    """Reproduz a identidade R7 para uma migração comprovada e sem retrabalho."""
    payload = _translation_content_payload(
        segments,
        target_language=target_language,
        quality_version=quality_version,
    )
    return hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def is_acceptable_translation(source: str, translated: str, *, target_language: str = "pt-BR") -> bool:
    if not _compact_text(translated):
        return False
    return not has_blocking_quality_issue(
        translation_quality_issues(source, translated, target_language=target_language)
    )


def sanitize_tts_repetition(text: str, source: str = "") -> str:
    """Collapse decoder loops before TTS while preserving source stuttering."""
    value = _compact_text(text)
    source_value = _compact_text(source)
    source_repeats = bool(
        re.search(r"([\u3400-\u9fff])\1{2,}", source_value)
        or re.search(
            r"\b([\wÀ-ÿ]+)\b(?:\W+\1\b){2,}",
            source_value,
            flags=re.IGNORECASE,
        )
    )
    if not value or source_repeats:
        return value
    pattern = re.compile(
        r"\b([\wÀ-ÿ]+)\b(?:\s*[,;]?\s*(?:e\s+|and\s+)?\1\b){2,}",
        flags=re.IGNORECASE,
    )
    previous = ""
    while value != previous:
        previous = value
        value = pattern.sub(
            lambda match: (
                f"{match.group(1)}, "
                + (
                    match.group(1)[:1].lower() + match.group(1)[1:]
                    if match.group(1)[:1].isupper()
                    else match.group(1)
                )
            ),
            value,
        )
    return _compact_text(value)


def cross_segment_repetition_ids(segments: list[Any]) -> set[int]:
    """Find a decoder phrase copied over three neighbouring source lines."""
    blocked: set[int] = set()
    run: list[Any] = []
    previous = ""
    for segment in segments:
        translated = _compact_text(getattr(segment, "translated_text", "")).casefold()
        normalized = " ".join(WORD_RE.findall(translated))
        display_text = _compact_text(getattr(segment, "translated_text", ""))
        name_like = bool(
            display_text
            and len(WORD_RE.findall(display_text)) <= 4
            and all(
                token.casefold() in UNCHANGED_NAME_CONNECTORS
                or token.isupper()
                or token[:1].isupper()
                or any(character.isdigit() for character in token)
                for token in WORD_RE.findall(display_text)
            )
        )
        if len(normalized) >= 8 and normalized == previous and not name_like:
            run.append(segment)
        else:
            run = [segment]
            previous = normalized
        if len(run) == 2 and len(WORD_RE.findall(display_text)) >= 8:
            sources = {
                _compact_text(getattr(item, "text", "")).casefold()
                for item in run
            }
            if len(sources) == 2:
                blocked.update(int(getattr(item, "id", 0)) for item in run)
        if len(run) >= 3:
            sources = {
                _compact_text(getattr(item, "text", "")).casefold()
                for item in run[-3:]
            }
            if len(sources) >= 2:
                blocked.update(int(getattr(item, "id", 0)) for item in run[1:])
    return blocked


def _text_weight(text: str) -> int:
    compact = re.sub(r"\s+", "", str(text or ""))
    return max(1, len(compact))


def _split_plain_text(text: str, *, max_chars: int, language: str) -> list[str]:
    text = _compact_text(text)
    if not text:
        return []
    max_chars = max(8, int(max_chars))
    if len(text) <= max_chars:
        return [text]

    if language.startswith("zh") or HAN_RE.search(text):
        units = re.split(r"(?<=[。！？!?；;])|(?<=[，,、：:])", text)
        units = [item.strip() for item in units if item.strip()]
        if not units:
            units = [text]
        pieces: list[str] = []
        current = ""
        for unit in units:
            if len(unit) > max_chars:
                if current:
                    pieces.append(current)
                    current = ""
                for index in range(0, len(unit), max_chars):
                    pieces.append(unit[index : index + max_chars].strip())
                continue
            candidate = current + unit
            if current and len(candidate) > max_chars:
                pieces.append(current)
                current = unit
            else:
                current = candidate
        if current:
            pieces.append(current)
        return [item for item in pieces if item]

    # Portuguese and other whitespace-delimited languages: prefer punctuation,
    # then fall back to word wrapping without dropping text.
    units = re.split(r"(?<=[.!?;:])\s+|(?<=,)\s+", text)
    units = [item.strip() for item in units if item.strip()]
    pieces: list[str] = []
    current = ""
    for unit in units:
        words = unit.split()
        if len(unit) > max_chars:
            if current:
                pieces.append(current)
                current = ""
            line = ""
            for word in words:
                candidate = f"{line} {word}".strip()
                if line and len(candidate) > max_chars:
                    pieces.append(line)
                    line = word
                else:
                    line = candidate
            if line:
                pieces.append(line)
            continue
        candidate = f"{current} {unit}".strip()
        if current and len(candidate) > max_chars:
            pieces.append(current)
            current = unit
        else:
            current = candidate
    if current:
        pieces.append(current)
    return [item for item in pieces if item]


def split_subtitle_text(text: str, *, language: str, max_chars: int) -> list[str]:
    return _split_plain_text(text, max_chars=max_chars, language=language)


def _normalize_words(words: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for item in words or []:
        word = str(item.get("word") or "").strip()
        try:
            start = float(item.get("start"))
            end = float(item.get("end"))
        except (TypeError, ValueError):
            continue
        if not word or end <= start:
            continue
        output.append({"word": word, "start": start, "end": end})
    return output


def split_timed_source(
    *,
    start: float,
    end: float,
    text: str,
    words: list[dict[str, Any]] | None = None,
    language: str = "zh-CN",
    max_seconds: float = 8.0,
    soft_seconds: float = 5.5,
    min_seconds: float = 1.4,
    max_chars: int = 52,
    boundary_hints: list[float] | None = None,
) -> list[dict[str, Any]]:
    """Split a long ASR segment into subtitle/translation-sized timed pieces.

    Word timestamps are preferred because they preserve real speech boundaries.
    When unavailable, text is split on punctuation/size and the original interval
    is distributed proportionally. No source text is intentionally discarded.
    """
    start = float(start)
    end = max(start + 0.25, float(end))
    text = str(text or "").strip()
    normalized_words = _normalize_words(words)
    max_seconds = max(2.0, float(max_seconds))
    soft_seconds = max(min_seconds, min(max_seconds, float(soft_seconds)))
    max_chars = max(16, int(max_chars))
    normalized_scene_hints: set[float] = set()
    for value in boundary_hints or []:
        try:
            hint = float(value)
        except (TypeError, ValueError):
            continue
        if start + 0.35 < hint < end - 0.35:
            normalized_scene_hints.add(hint)
    scene_hints = sorted(normalized_scene_hints)

    def snap_to_scene_boundaries(
        items: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Place existing cue edges on nearby scene changes without losing text."""
        if len(items) < 2 or not scene_hints:
            return items
        used_edges: set[int] = set()
        for hint in scene_hints:
            candidates = [
                index
                for index in range(len(items) - 1)
                if index not in used_edges
                and float(items[index]["start"]) + 0.25 < hint
                and hint < float(items[index + 1]["end"]) - 0.25
            ]
            if not candidates:
                continue
            edge = min(
                candidates,
                key=lambda index: abs(float(items[index]["end"]) - hint),
            )
            # Do not move a word-derived edge across a large portion of speech.
            if normalized_words and abs(float(items[edge]["end"]) - hint) > 1.1:
                continue
            items[edge]["end"] = hint
            items[edge + 1]["start"] = hint
            used_edges.add(edge)
        return items

    if normalized_words:
        pieces: list[dict[str, Any]] = []
        current: list[dict[str, Any]] = []
        current_chars = 0

        def flush() -> None:
            nonlocal current, current_chars
            if not current:
                return
            content = policy_dynamic_value('dyn_2916094ad3a63e8f8b7552a9', "".join(item["word"] for item in current).strip())
            # faster-whisper words for Latin languages contain leading spaces;
            # joining and normalizing preserves them better there.
            if not (language.startswith("zh") or HAN_RE.search(content)):
                content = policy_dynamic_value('dyn_c93d82d14270ba0e14f8fefd', re.sub(r"\s+", " ", content).strip())
            piece_start = max(start, float(current[0]["start"]))
            piece_end = min(end, max(piece_start + 0.25, float(current[-1]["end"])))
            if content:
                pieces.append({"start": piece_start, "end": piece_end, "text": content})
            current = []
            current_chars = 0

        for item in normalized_words:
            if not current:
                current.append(item)
                current_chars = _text_weight(item["word"])
                continue
            prospective_end = float(item["end"])
            prospective_duration = prospective_end - float(current[0]["start"])
            prospective_chars = current_chars + _text_weight(item["word"])
            previous_word = str(current[-1]["word"] or "")
            previous_last = previous_word[-1:] if previous_word else ""
            strong_boundary = previous_last in STRONG_PUNCTUATION
            soft_boundary = previous_last in SOFT_PUNCTUATION
            current_duration = float(current[-1]["end"]) - float(current[0]["start"])
            crossed_scene_boundary = any(
                float(current[0]["start"]) + 0.35 < hint <= float(item["start"]) + 0.20
                for hint in scene_hints
            )
            should_flush_before = bool(
                prospective_duration > max_seconds
                or prospective_chars > max_chars
                or (current_duration >= 0.60 and crossed_scene_boundary)
                or (
                    current_duration >= min_seconds
                    and strong_boundary
                    and current_chars >= max(10, int(max_chars * 0.28))
                )
                or (
                    current_duration >= soft_seconds
                    and soft_boundary
                )
            )
            if should_flush_before:
                flush()
            current.append(item)
            current_chars += _text_weight(item["word"])
        flush()
        if pieces:
            # Avoid tiny gaps generated by ASR timestamp granularity. Preserve
            # speech silence only when it is meaningful (> 0.45 s).
            for index in range(len(pieces) - 1):
                gap = pieces[index + 1]["start"] - pieces[index]["end"]
                if 0 < gap <= 0.45:
                    midpoint = (pieces[index]["end"] + pieces[index + 1]["start"]) / 2
                    pieces[index]["end"] = midpoint
                    pieces[index + 1]["start"] = midpoint
            return snap_to_scene_boundaries(pieces)

    # Fallback for cached transcripts without word timestamps.
    duration = end - start
    time_parts = max(1, int(math.ceil(duration / max_seconds)))
    char_parts = max(1, int(math.ceil(_text_weight(text) / max_chars)))
    desired_parts = max(time_parts, char_parts, len(scene_hints) + 1)
    char_budget = policy_dynamic_value('dyn_ed42bf713732554db1d366a2', max(12, int(math.ceil(_text_weight(text) / desired_parts))))
    raw_pieces = _split_plain_text(text, max_chars=min(max_chars, char_budget), language=language)
    # If punctuation produced too few pieces for a very long interval, split again.
    while len(raw_pieces) < time_parts:
        candidate_index = max(range(len(raw_pieces)), key=lambda idx: _text_weight(raw_pieces[idx]))
        candidate = raw_pieces[candidate_index]
        if _text_weight(candidate) <= 12:
            break
        half = max(8, _text_weight(candidate) // 2)
        sub = _split_plain_text(candidate, max_chars=half, language=language)
        if len(sub) <= 1:
            midpoint = max(1, len(candidate) // 2)
            sub = [candidate[:midpoint].strip(), candidate[midpoint:].strip()]
        raw_pieces[candidate_index:candidate_index + 1] = [item for item in sub if item]

    # Ensure proportional timing cannot leave one oversized piece because it
    # contains much more text than its neighbors.
    for _ in range(64):
        total_weight = sum(_text_weight(item) for item in raw_pieces) or 1
        oversized = [
            (duration * _text_weight(item) / total_weight, index)
            for index, item in enumerate(raw_pieces)
            if duration * _text_weight(item) / total_weight > max_seconds * 1.02
        ]
        if not oversized:
            break
        _, candidate_index = max(oversized)
        candidate = raw_pieces[candidate_index]
        half = max(8, _text_weight(candidate) // 2)
        sub = _split_plain_text(candidate, max_chars=half, language=language)
        if len(sub) <= 1:
            midpoint = max(1, len(candidate) // 2)
            sub = [candidate[:midpoint].strip(), candidate[midpoint:].strip()]
        raw_pieces[candidate_index:candidate_index + 1] = [item for item in sub if item]

    total_weight = sum(_text_weight(item) for item in raw_pieces) or 1
    cursor = start
    pieces = []
    for index, piece in enumerate(raw_pieces):
        if index == len(raw_pieces) - 1:
            piece_end = end
        else:
            fraction = _text_weight(piece) / total_weight
            piece_duration = max(0.65, duration * fraction)
            remaining_minimum = max(0.0, (len(raw_pieces) - index - 1) * 0.65)
            piece_end = min(end - remaining_minimum, cursor + piece_duration)
        piece_end = max(cursor + 0.25, piece_end)
        pieces.append({"start": cursor, "end": min(end, piece_end), "text": piece})
        cursor = min(end, piece_end)
    if pieces:
        pieces[-1]["end"] = end
    return snap_to_scene_boundaries(pieces)
